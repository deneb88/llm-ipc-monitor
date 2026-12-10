"""私有图床适配器：把裁剪后的截图传上去，换回一个微信够得着的地址。

图床地址与凭据都是配置项；这里不做任何"内网/外网"判断。
"""

from __future__ import annotations

from typing import Protocol
from uuid import uuid4

import httpx

from llm_ipc_monitor.adapters.protocols import Notifier
from llm_ipc_monitor.domain import Alert, Event
from llm_ipc_monitor.logbus import LOG

__all__ = ["HttpPutImageHost", "ImageHost", "ImageHostError", "ImageNotifier"]


class ImageHostError(RuntimeError):
    """图床上传失败。"""


class ImageHost(Protocol):
    def upload(self, data: bytes, key: str) -> str: ...


class HttpPutImageHost:
    """通用 PUT 型私有存储：PUT 到 ``{url}/{key}``，凭据走 Bearer。

    具体云厂商的签名方式不同，需要时另写适配器；这里只实现最通用的形态。
    """

    def __init__(
        self,
        url: str,
        token: str,
        public_base: str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._token = token
        self._public_base = (public_base or url).rstrip("/")
        self._client = client or httpx.Client(timeout=30.0, trust_env=False)

    def upload(self, data: bytes, key: str) -> str:
        try:
            response = self._client.put(
                f"{self._url}/{key}",
                content=data,
                headers={"Authorization": f"Bearer {self._token}"},
            )
        except httpx.HTTPError as exc:
            raise ImageHostError(f"图床上传失败：{exc}") from exc
        if response.status_code >= 400:
            raise ImageHostError(f"图床返回 HTTP {response.status_code}")
        return f"{self._public_base}/{key}"


class ImageNotifier:
    """给监测事件配图：整幅画面 + 检测框 → 上传 → 带图发送；上传失败时降级为纯文字。

    默认推送整幅画面并画出检测框——裁剪出的一小块看不出目标在画面里的位置。
    语义判断分支没有检测框，推送的就是原画面。
    """

    def __init__(self, inner: Notifier, host: ImageHost, crop: bool = False) -> None:
        self._inner = inner
        self._host = host
        self._crop = crop

    def notify(self, event: Event, image_url: str | None = None) -> None:
        self._inner.notify(event, image_url=image_url or self._prepare(event))

    def notify_alert(self, alert: Alert) -> None:
        self._inner.notify_alert(alert)

    def _prepare(self, event: Event) -> str | None:
        if event.frame is None:
            return None
        payload = event.frame.data
        mode = "原画面"
        try:
            if self._crop and event.box is not None:
                from llm_ipc_monitor.crop import crop_to_box

                payload = crop_to_box(payload, event.box)
                mode = "裁剪小图"
            elif event.boxes:
                from llm_ipc_monitor.crop import annotate_boxes

                payload = annotate_boxes(payload, event.boxes)
                mode = f"整幅画面 + {len(event.boxes)} 个检测框"
        except (ValueError, OSError) as exc:
            LOG.emit("notifier", f"截图处理失败，降级为纯文字：{exc}", level="warn")
            return None
        try:
            url = self._host.upload(payload, f"{uuid4().hex}.jpg")
        except ImageHostError as exc:
            LOG.emit("notifier", f"图床上传失败，降级为纯文字：{exc}", level="error")
            return None
        LOG.emit(
            "notifier",
            f"截图已上传（{mode}，{len(payload)} 字节）",
            mode=mode,
            bytes=len(payload),
        )
        return url
