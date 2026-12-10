"""配置骨架。

所有内网特定信息都是配置项，代码与默认值中不出现任何指向特定内网环境的值。
通用项带默认值；内网特定项没有默认值，缺失时由 ``require`` 明确报错，不静默回落。
"""

from __future__ import annotations

import tempfile
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from llm_ipc_monitor.notify_text import NotifyTemplates

__all__ = ["ConfigError", "MonitorConfig", "load_config"]


class ConfigError(RuntimeError):
    """配置缺失或非法。"""


def _default_storage_path() -> Path:
    return Path(tempfile.gettempdir()) / "llm-ipc-monitor"


class MonitorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 通用项：有默认值
    poll_interval_seconds: float = Field(default=10.0, gt=0)
    cooldown_seconds: float = Field(default=300.0, gt=0)
    reappear_seconds: float = Field(default=10.0, gt=0)
    retention_days: int = Field(default=30, gt=0)
    monitor_duration_seconds: float = Field(default=3600.0, gt=0)
    storage_path: Path = Field(default_factory=_default_storage_path)
    crop_before_send: bool = False
    notifier_endpoint: str = "https://sctapi.ftqq.com"
    detector_device: str = "cpu"
    image_host_kind: str = "http_put"
    oss_prefix: str = ""
    oss_presign_expires: int = 86400
    stop_when_no_viewer: bool = True
    viewer_grace_seconds: float = Field(default=15.0, gt=0)
    model_reasoning_effort: str = "low"
    model_max_tokens: int = Field(default=2560, ge=0)
    model_draft_max_tokens: int = Field(default=10240, ge=0)
    fault_notify_kinds: list[str] = Field(default_factory=lambda: ["video_offline"])
    notifier_kind: str = "serverchan"
    notifier_timeout_seconds: float = Field(default=10.0, gt=0)
    notify_event_title: str = "监测触发：{rule_name}"
    notify_event_body: str = (
        "- 时间：{time}\n- 任务：{rule_name}\n- 置信度：{confidence}\n- 描述：{description}\n"
    )
    notify_image_label: str = "画面"
    notify_fault_title: str = "监测故障：{kind}"
    notify_stop_title: str = "监测已停止：{rule_name}"
    notify_stop_body: str = (
        "监测时长 {duration} 秒已用尽，任务已自动停止。需要继续请回 Web 把时长拉长。"
    )
    video_target_fps: float = Field(default=10.0, ge=0)
    model_timeout_seconds: float = Field(default=60.0, gt=0)

    # 二次复核：第一个模型判定成立后，再让第二个模型独立判断一次，
    # 两个都认为成立才真的产生事件。
    review_enabled: bool = False
    review_min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    review_on_failure: str = "reject"

    # 内网特定项：无默认值
    camera_url: str | None = None
    model_base_url: str | None = None
    model_api_key: SecretStr | None = None
    model_name: str | None = None
    detector_weights: str | None = None
    image_host_url: str | None = None
    image_host_token: SecretStr | None = None
    oss_access_key_id: str | None = None
    oss_access_key_secret: SecretStr | None = None
    oss_region: str | None = None
    oss_bucket: str | None = None
    notifier_sendkey: SecretStr | None = None
    review_model_base_url: str | None = None
    review_model_api_key: SecretStr | None = None
    review_model_name: str | None = None

    def require(self, field: str) -> str | SecretStr:
        value: str | SecretStr | None = getattr(self, field)
        if value is None:
            raise ConfigError(
                f"配置项 {field} 未设置：该能力需要它，且不存在默认值。"
                f"请在配置文件中填写 {field}。"
            )
        return value

    def require_text(self, field: str) -> str:
        value = self.require(field)
        if isinstance(value, SecretStr):
            raise ConfigError(f"配置项 {field} 是凭据类型，不能当普通文本使用")
        return value

    def require_secret(self, field: str) -> str:
        value = self.require(field)
        return value.get_secret_value() if isinstance(value, SecretStr) else value

    def notify_templates(self) -> NotifyTemplates:
        return NotifyTemplates(
            event_title=self.notify_event_title,
            event_body=self.notify_event_body,
            image_label=self.notify_image_label,
            fault_title=self.notify_fault_title,
            stop_title=self.notify_stop_title,
            stop_body=self.notify_stop_body,
        )


def load_config(path: Path) -> MonitorConfig:
    if not path.exists():
        raise ConfigError(f"配置文件不存在：{path}")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"配置文件 {path.name} 语法错误：{exc}") from exc
    try:
        return MonitorConfig(**raw)
    except ValidationError as exc:
        raise ConfigError(f"配置文件 {path.name} 内容非法：{exc}") from exc
