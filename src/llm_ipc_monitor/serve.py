"""``python -m llm_ipc_monitor.serve``：把配置接成可运行的 Web 服务。"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from llm_ipc_monitor.adapters import (
    AliyunOssImageHost,
    FileStorage,
    HttpPutImageHost,
    ImageHost,
    ImageNotifier,
    ModelClient,
    Notifier,
    OpenAICompatModelClient,
    ServerChanNotifier,
    VideoSource,
)
from llm_ipc_monitor.adapters.detector import YoloWorldDetector
from llm_ipc_monitor.adapters.rtsp import RtspVideoSource
from llm_ipc_monitor.cameras import Camera, CameraStore
from llm_ipc_monitor.config import ConfigError, MonitorConfig
from llm_ipc_monitor.config_store import load_effective
from llm_ipc_monitor.domain import Detection
from llm_ipc_monitor.hub import FrameHub, NullVideoSource
from llm_ipc_monitor.nl import RuleDrafter
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.session import MonitorSession
from llm_ipc_monitor.tasks import TaskStore
from llm_ipc_monitor.web import Runtime, create_app

__all__ = ["build_runtime", "main"]

CONFIG_ENV = "LLM_IPC_MONITOR_CONFIG"
DEFAULT_CONFIG_NAME = "config.toml"


def _model_client(config: MonitorConfig) -> OpenAICompatModelClient:
    return OpenAICompatModelClient(
        base_url=config.require_text("model_base_url"),
        api_key=config.require_secret("model_api_key"),
        model=config.require_text("model_name"),
        reasoning_effort=config.model_reasoning_effort,
        max_tokens=config.model_max_tokens,
        draft_max_tokens=config.model_draft_max_tokens,
        timeout=config.model_timeout_seconds,
    )


def _image_host(config: MonitorConfig) -> ImageHost | None:
    if config.image_host_kind == "aliyun_oss":
        return AliyunOssImageHost(
            access_key_id=config.require_text("oss_access_key_id"),
            access_key_secret=config.require_secret("oss_access_key_secret"),
            region=config.require_text("oss_region"),
            bucket=config.require_text("oss_bucket"),
            prefix=config.oss_prefix,
            presign_expires=config.oss_presign_expires,
        )
    if config.image_host_url is None or config.image_host_token is None:
        return None
    return HttpPutImageHost(
        url=config.require_text("image_host_url"),
        token=config.require_secret("image_host_token"),
    )


def _notifier(config: MonitorConfig) -> Notifier:
    if config.notifier_kind != "serverchan":
        raise ConfigError(
            f"不支持的通知渠道 notifier_kind={config.notifier_kind!r}；"
            "一期只实现 serverchan，其他渠道请实现 Notifier 协议后注册"
        )
    inner: Notifier = ServerChanNotifier(
        sendkey=config.require_secret("notifier_sendkey"),
        endpoint=config.notifier_endpoint,
        templates=config.notify_templates(),
        timeout=config.notifier_timeout_seconds,
    )
    host = _image_host(config)
    if host is None:
        return inner
    return ImageNotifier(inner, host, crop=config.crop_before_send)


def _reviewer(config: MonitorConfig) -> ModelClient | None:
    if not config.review_enabled:
        return None
    return OpenAICompatModelClient(
        base_url=config.require_text("review_model_base_url"),
        api_key=config.require_secret("review_model_api_key"),
        model=config.require_text("review_model_name"),
        reasoning_effort=config.model_reasoning_effort,
        max_tokens=config.model_max_tokens,
        timeout=config.model_timeout_seconds,
    )


def build_runtime(config: MonitorConfig) -> Runtime:
    cameras = CameraStore(config.storage_path.parent / "cameras.toml")

    initial_url = config.camera_url
    if initial_url and not cameras.all():
        cameras.add(Camera(name=_name_from_url(initial_url), url=initial_url))

    current = cameras.all()[0].name if cameras.all() else None
    source: VideoSource = (
        RtspVideoSource(
            cameras.get(current).url,  # type: ignore[union-attr]
            target_fps=config.video_target_fps,
        )
        if current is not None
        else NullVideoSource()
    )
    hub = FrameHub(source)
    store = TaskStore(config.storage_path / "tasks.json")
    store.mark_restart()
    storage = FileStorage(config.storage_path, config.retention_days)

    def drafter(kind: str) -> RuleDrafter:
        return RuleDrafter(
            _model_client(config),
            kind=kind,  # type: ignore[arg-type]
            default_cooldown_seconds=config.cooldown_seconds,
        )

    def session_factory(
        rule: Rule,
        duration_seconds: float | None,
        box_sink: Callable[[Sequence[Detection]], None],
    ) -> MonitorSession:
        return MonitorSession(
            rule=rule,
            video=hub,
            detector=YoloWorldDetector.from_weights(
                config.require_text("detector_weights"),
                device=config.detector_device,
            ),
            model=_model_client(config),
            notifier=_notifier(config),
            storage=storage,
            duration_seconds=duration_seconds,
            started_at=time.time(),
            reappear_seconds=config.reappear_seconds,
            poll_interval_seconds=config.poll_interval_seconds,
            fault_notify_kinds=config.fault_notify_kinds,
            templates=config.notify_templates(),
            reviewer=_reviewer(config),
            review_min_confidence=config.review_min_confidence,
            review_on_failure=config.review_on_failure,
            box_sink=box_sink,
        )

    return Runtime(
        config=config,
        hub=hub,
        store=store,
        drafter=drafter,
        session_factory=session_factory,
        cameras=cameras,
        source_factory=lambda url: RtspVideoSource(
            url, target_fps=config.video_target_fps
        ),
        current_camera=current,
        storage=storage,
    )


def _name_from_url(url: str) -> str:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    return parsed.hostname or "摄像头"


def main() -> int:
    import uvicorn

    path = Path(os.environ.get(CONFIG_ENV, DEFAULT_CONFIG_NAME))
    try:
        config = load_effective(path)
        runtime = build_runtime(config)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 1
    runtime.config_path = path

    runtime.hub.start()
    host = os.environ.get("LLM_IPC_MONITOR_HOST", "127.0.0.1")
    port = int(os.environ.get("LLM_IPC_MONITOR_PORT", "8000"))
    print(f"llm-ipc-monitor 启动：http://{host}:{port}（无访问控制，监听地址由 LLM_IPC_MONITOR_HOST 决定）")
    uvicorn.run(create_app(runtime), host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
