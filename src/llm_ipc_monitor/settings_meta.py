"""高级设置页的元数据：分组、标签、提示与控件类型。

控件类型不在这里重复声明，直接从 ``MonitorConfig`` 的注解推导，
避免元数据与模型定义漂移。这里只补充界面需要的说明文字。
"""

from __future__ import annotations

import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Union, get_args, get_origin

from pydantic import SecretStr

from llm_ipc_monitor.config import MonitorConfig

__all__ = ["GROUPS", "SECRET_FIELDS", "FieldMeta", "field_specs", "value_kind"]

GROUPS: tuple[str, ...] = (
    "监测行为",
    "主模型",
    "二次复核",
    "通知",
    "通知文案",
    "图床",
    "检测器与视频",
    "存储与页面",
)

# 不回显的字段：SecretStr 凭据，以及内含摄像头口令的 URL。
SECRET_FIELDS: frozenset[str] = frozenset(
    {
        "model_api_key",
        "review_model_api_key",
        "notifier_sendkey",
        "oss_access_key_id",
        "oss_access_key_secret",
        "image_host_token",
        "camera_url",
    }
)


@dataclass(frozen=True, slots=True)
class FieldMeta:
    group: str
    label: str
    help: str = ""
    options: tuple[str, ...] = ()
    multiline: bool = False
    step: float | None = None
    min: float | None = None
    max: float | None = None


META: dict[str, FieldMeta] = {
    # ── 监测行为 ─────────────────────────────────────────────
    "poll_interval_seconds": FieldMeta(
        group="监测行为",
        label="语义判断轮询间隔（秒）",
        help="语义判断多久问一次模型。调低更跟手、更费模型；具象监测不受影响。",
        step=1,
        min=0.5,
    ),
    "cooldown_seconds": FieldMeta(
        group="监测行为",
        label="默认冷却（秒）",
        help="同一目标触发后多少秒内不重复通知。规则里自带冷却时以规则为准，此项兜底。",
        step=10,
        min=1,
    ),
    "reappear_seconds": FieldMeta(
        group="监测行为",
        label="目标重现间隔（秒）",
        help="目标消失多久后再出现才算新事件，防止画面抖动反复触发。",
        step=1,
        min=1,
    ),
    "monitor_duration_seconds": FieldMeta(
        group="监测行为",
        label="默认监测时长（秒）",
        help="新建任务时滑块的默认时长；页面会拨到最接近的一档。",
        step=60,
        min=1,
    ),
    "retention_days": FieldMeta(
        group="监测行为",
        label="事件保留天数",
        help="事件记录与截图的保留天数，过期自动清理。",
        step=1,
        min=1,
    ),
    # ── 主模型 ───────────────────────────────────────────────
    "model_base_url": FieldMeta(
        group="主模型",
        label="模型服务地址",
        help="OpenAI 兼容地址，通常以 /v1 结尾；本地与云端同一套接口。",
    ),
    "model_api_key": FieldMeta(
        group="主模型",
        label="模型 API Key",
        help="模型服务凭据；不会回显。",
    ),
    "model_name": FieldMeta(
        group="主模型",
        label="模型名",
        help="服务里实际加载的模型名。",
    ),
    "model_reasoning_effort": FieldMeta(
        group="主模型",
        label="推理强度",
        help="none 最省 token；复杂判断建议保留 low。",
        options=("", "none", "low", "medium", "high"),
    ),
    "model_max_tokens": FieldMeta(
        group="主模型",
        label="画面判定生成上限（token）",
        help="0 表示不限制。",
        step=1,
        min=0,
    ),
    "model_draft_max_tokens": FieldMeta(
        group="主模型",
        label="规则生成上限（token）",
        help="自然语言转规则的生成上限；规则 JSON 较长，不要调得太小。",
        step=1,
        min=0,
    ),
    "model_timeout_seconds": FieldMeta(
        group="主模型",
        label="模型调用超时（秒）",
        help="单次调用超时后会重试一次。",
        step=1,
        min=1,
    ),
    # ── 二次复核 ─────────────────────────────────────────────
    "review_enabled": FieldMeta(
        group="二次复核",
        label="启用二次复核",
        help="主模型判定成立后，再让复核模型独立看一次；两个都成立才通知。",
    ),
    "review_model_base_url": FieldMeta(
        group="二次复核",
        label="复核模型地址",
        help="复核模型的 OpenAI 兼容地址。",
    ),
    "review_model_api_key": FieldMeta(
        group="二次复核",
        label="复核模型 API Key",
        help="不会回显。",
    ),
    "review_model_name": FieldMeta(
        group="二次复核",
        label="复核模型名",
    ),
    "review_min_confidence": FieldMeta(
        group="二次复核",
        label="复核置信度门槛",
        help="复核模型自报置信度低于此值算否决。",
        step=0.05,
        min=0,
        max=1,
    ),
    "review_on_failure": FieldMeta(
        group="二次复核",
        label="复核模型故障时",
        help="reject 否决（宁缺毋滥）/ accept 放行。",
        options=("reject", "accept"),
    ),
    # ── 通知 ─────────────────────────────────────────────────
    "notifier_kind": FieldMeta(
        group="通知",
        label="通知渠道",
        help="一期只实现 serverchan。",
        options=("serverchan",),
    ),
    "notifier_endpoint": FieldMeta(
        group="通知",
        label="通知服务地址",
        help="Server酱³ 用户填 https://sctapi.ft07.com；普通版保持默认。",
    ),
    "notifier_sendkey": FieldMeta(
        group="通知",
        label="通知 SendKey",
        help="不会回显。",
    ),
    "notifier_timeout_seconds": FieldMeta(
        group="通知",
        label="通知超时（秒）",
        step=1,
        min=1,
    ),
    "fault_notify_kinds": FieldMeta(
        group="通知",
        label="哪些故障推微信",
        help="逗号分隔。可选：video_offline / frame_extraction / model_unavailable / notify_failed；留空表示都不推。",
    ),
    "crop_before_send": FieldMeta(
        group="通知",
        label="只发裁剪小图",
        help="勾选则推送裁剪图；不勾选则推送整幅画面并画检测框。",
    ),
    # ── 通知文案 ─────────────────────────────────────────────
    "notify_event_title": FieldMeta(
        group="通知文案",
        label="事件标题",
        help="占位符 {rule_name}；标题不能含换行。",
    ),
    "notify_event_body": FieldMeta(
        group="通知文案",
        label="事件正文",
        help="占位符：{time} {timestamp} {rule_name} {confidence} {description}。",
        multiline=True,
    ),
    "notify_image_label": FieldMeta(
        group="通知文案",
        label="图片说明文字",
    ),
    "notify_fault_title": FieldMeta(
        group="通知文案",
        label="故障标题",
        help="占位符 {kind}。",
    ),
    "notify_stop_title": FieldMeta(
        group="通知文案",
        label="停止标题",
        help="占位符 {rule_name}。",
    ),
    "notify_stop_body": FieldMeta(
        group="通知文案",
        label="停止正文",
        help="占位符 {duration}（秒）。",
        multiline=True,
    ),
    # ── 图床 ─────────────────────────────────────────────────
    "image_host_kind": FieldMeta(
        group="图床",
        label="图床类型",
        help="aliyun_oss 用签名上传 + 预签名链接；http_put 走自有上传地址。",
        options=("aliyun_oss", "http_put"),
    ),
    "oss_access_key_id": FieldMeta(
        group="图床",
        label="OSS AccessKey ID",
    ),
    "oss_access_key_secret": FieldMeta(
        group="图床",
        label="OSS AccessKey Secret",
        help="不会回显。",
    ),
    "oss_region": FieldMeta(
        group="图床",
        label="OSS Region",
        help="例：cn-shanghai。",
    ),
    "oss_bucket": FieldMeta(
        group="图床",
        label="OSS Bucket",
    ),
    "oss_prefix": FieldMeta(
        group="图床",
        label="OSS 对象前缀",
        help="例：watchman/。",
    ),
    "oss_presign_expires": FieldMeta(
        group="图床",
        label="预签名有效期（秒）",
        step=60,
        min=60,
    ),
    "image_host_url": FieldMeta(
        group="图床",
        label="私有图床上传地址",
        help="图床类型为 http_put 时使用；必须是你自己控制的存储。",
    ),
    "image_host_token": FieldMeta(
        group="图床",
        label="私有图床凭据",
        help="不会回显。",
    ),
    # ── 检测器与视频 ─────────────────────────────────────────
    "camera_url": FieldMeta(
        group="检测器与视频",
        label="初始摄像头地址",
        help="仅用于首次启动时初始化摄像头清单；之后以页面上保存的摄像头为准。含口令，不回显。",
    ),
    "detector_weights": FieldMeta(
        group="检测器与视频",
        label="检测器权重",
        help="YOLO-World 权重路径或文件名。",
    ),
    "detector_device": FieldMeta(
        group="检测器与视频",
        label="检测器设备",
        help="cpu 或 cuda:0。",
    ),
    "video_target_fps": FieldMeta(
        group="检测器与视频",
        label="画面帧率上限",
        help="取帧与画面帧率；调高更跟手，代价是 CPU。",
        step=1,
        min=1,
    ),
    # ── 存储与页面 ───────────────────────────────────────────
    "storage_path": FieldMeta(
        group="存储与页面",
        label="数据目录",
        help="事件、任务、日志的存放目录。",
    ),
    "stop_when_no_viewer": FieldMeta(
        group="存储与页面",
        label="关闭页面后自动停止",
        help="所有页面关闭后自动停止监测。",
    ),
    "viewer_grace_seconds": FieldMeta(
        group="存储与页面",
        label="自动停止宽限（秒）",
        help="页面全关后等多久再停；刷新页面不会误停。",
        step=1,
        min=1,
    ),
}


def _base_type(annotation: Any) -> Any:
    origin = get_origin(annotation)
    if origin in (types.UnionType, Union):
        args = [item for item in get_args(annotation) if item is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def value_kind(name: str) -> str:
    if name in SECRET_FIELDS:
        return "secret"
    annotation = _base_type(MonitorConfig.model_fields[name].annotation)
    if annotation is bool:
        return "bool"
    if annotation is int:
        return "int"
    if annotation is float:
        return "float"
    if annotation is Path:
        return "path"
    if get_origin(annotation) is list:
        return "list"
    return "text"


def _display_value(name: str, value: Any) -> Any:
    if isinstance(value, SecretStr):
        return None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, list):
        return [str(item) for item in value]
    return value


def field_specs(config: MonitorConfig, overridden: set[str]) -> list[dict[str, Any]]:
    """给前端用的字段清单；密钥类只报告"是否已设置"，绝不回显。"""
    specs: list[dict[str, Any]] = []
    for name, meta in META.items():
        kind = value_kind(name)
        value = getattr(config, name)
        is_set = value is not None
        if isinstance(value, SecretStr):
            is_set = bool(value.get_secret_value())
        elif isinstance(value, str):
            is_set = bool(value)
        specs.append(
            {
                "name": name,
                "group": meta.group,
                "label": meta.label,
                "help": meta.help,
                "kind": kind,
                "options": list(meta.options),
                "multiline": meta.multiline,
                "step": meta.step,
                "min": meta.min,
                "max": meta.max,
                "value": None if kind == "secret" else _display_value(name, value),
                "is_set": is_set,
                "overridden": name in overridden,
            }
        )
    return specs


def missing_fields() -> set[str]:
    """元数据必须覆盖配置模型里的每一个字段，否则页面上会悄悄少一项。"""
    return set(MonitorConfig.model_fields) - set(META)


def extra_fields() -> set[str]:
    return set(META) - set(MonitorConfig.model_fields)