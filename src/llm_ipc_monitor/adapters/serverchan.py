"""Server酱通知适配器。

接口事实依据 2026-07 官方文档：``POST {端点}/{SendKey}.send``，
参数 ``title``（必填、不能含换行）与 ``desp``（可选、支持 Markdown），
返回 JSON 的 ``code`` 为 0 即成功。SendKey 以 ``sctp`` 开头时端点不同。
"""

from __future__ import annotations

import re

import httpx

from llm_ipc_monitor.domain import Alert, Event
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.notify_text import NotifyTemplates, one_line

__all__ = ["DEFAULT_ENDPOINT", "NotifyError", "ServerChanNotifier"]

DEFAULT_ENDPOINT = "https://sctapi.ftqq.com"
_UID = re.compile(r"^sctp(\d+)t")


class NotifyError(RuntimeError):
    """通知投递失败。"""


def _mask(sendkey: str) -> str:
    return f"{sendkey[:6]}***" if len(sendkey) > 6 else "***"


def _title(event: Event, templates: NotifyTemplates) -> str:
    return templates.render_event_title(event)


def _body(event: Event, templates: NotifyTemplates) -> str:
    return templates.render_event_body(event)


class ServerChanNotifier:
    def __init__(
        self,
        sendkey: str,
        endpoint: str = DEFAULT_ENDPOINT,
        templates: NotifyTemplates | None = None,
        timeout: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._sendkey = sendkey
        self._endpoint = endpoint.rstrip("/")
        self._templates = templates or NotifyTemplates()
        self._client = client or httpx.Client(timeout=timeout, trust_env=False)

    def url(self) -> str:
        if not self._sendkey.startswith("sctp"):
            return f"{self._endpoint}/{self._sendkey}.send"
        match = _UID.match(self._sendkey)
        if match is None:
            raise NotifyError(f"SendKey 以 sctp 开头但无法解析 uid：{_mask(self._sendkey)}")
        return f"https://{match.group(1)}.push.ft07.com/send/{self._sendkey}.send"

    def notify(self, event: Event, image_url: str | None = None) -> None:
        body = _body(event, self._templates)
        if image_url is not None:
            body += f"- {self._templates.image_label}：![截图]({image_url})\n"
        self._send(_title(event, self._templates), body)

    def notify_alert(self, alert: Alert) -> None:
        self._send(one_line(alert.title), alert.body)

    def _send(self, title: str, desp: str) -> None:
        try:
            response = self._client.post(self.url(), data={"title": title, "desp": desp})
        except httpx.HTTPError as exc:
            LOG.emit("notifier", f"通知投递异常：{exc}", level="error")
            raise NotifyError(f"通知投递异常：{exc}") from exc
        if response.status_code >= 400:
            LOG.emit("notifier", f"通知投递失败 HTTP {response.status_code}", level="error")
            raise NotifyError(f"Server酱返回 HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            LOG.emit("notifier", "通知投递失败：响应不是 JSON", level="error")
            raise NotifyError("Server酱返回非 JSON 响应") from exc
        if payload.get("code") != 0:
            message = payload.get("message", "未知错误")
            LOG.emit("notifier", f"通知投递失败：{message}", level="error")
            raise NotifyError(f"Server酱投递失败：{message}")
        LOG.emit("notifier", f"通知已投递：{title}", level="warn")
