"""Web 层：实时画面、检测框、监测状态与配置界面。

一期不做访问控制（见 ADR-0003），监听地址由部署方自行决定。
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from llm_ipc_monitor.adapters import VideoSource
from llm_ipc_monitor.adapters.storage import FileStorage
from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.cameras import Camera, CameraStore, mask_url
from llm_ipc_monitor.config import ConfigError, MonitorConfig
from llm_ipc_monitor.config_store import (
    delete_overrides,
    load_effective,
    overlay_path_for,
    read_overrides,
    values_equal,
    write_overrides,
)
from llm_ipc_monitor.domain import Detection, Frame
from llm_ipc_monitor.hub import FrameHub, NullVideoSource
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.netaddr import classify_endpoint
from llm_ipc_monitor.nl import Draft, RuleDrafter
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.runner import SessionRunner
from llm_ipc_monitor.session import MonitorSession
from llm_ipc_monitor.settings_meta import (
    META,
    SECRET_FIELDS,
    field_specs,
    missing_fields,
)
from llm_ipc_monitor.tasks import Task, TaskState, TaskStore

__all__ = ["Runtime", "create_app"]

STATIC_DIR = Path(__file__).parent / "static"
BOUNDARY = "llm-ipc-monitor-frame"


@dataclass
class Runtime:
    config: MonitorConfig
    hub: FrameHub
    store: TaskStore
    config_path: Path | None = None
    drafter: Callable[[str], RuleDrafter] | None = None
    session_factory: Callable[[Rule, float | None, Callable[[Sequence[Detection]], None]],
                                   MonitorSession] | None = None
    cameras: CameraStore | None = None
    source_factory: Callable[[str], VideoSource] | None = None
    current_camera: str | None = None
    storage: FileStorage | None = None
    boxes: list[dict[str, Any]] = field(default_factory=list)
    boxes_version: int = 0
    runner: SessionRunner | None = None
    viewer_count: int = 0
    _stop_timer: threading.Timer | None = field(default=None, repr=False)
    _viewer_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def select_camera(self, name: str) -> bool:
        """切换摄像头。监测目标跟着画面变，所以正在跑的任务会被停掉。"""
        if self.cameras is None or self.source_factory is None:
            return False
        camera = self.cameras.get(name)
        if camera is None:
            return False
        stopped = self.stop_running_task()
        self.hub.set_source(self.source_factory(camera.url))
        self.current_camera = name
        LOG.emit(
            "video",
            f"已切换到摄像头：{name}" + ("（原任务已停止）" if stopped else ""),
            camera=name,
        )
        return True

    def set_boxes(self, detections: Sequence[Detection]) -> None:
        """用当前帧的检测结果整体替换，不保留历史——否则旧框会残留在画面上。"""
        self.boxes = [
            {
                "label": detection.label,
                "confidence": detection.confidence,
                "box": list(detection.box),
            }
            for detection in detections
        ]
        self.boxes_version += 1

    def viewer_joined(self) -> None:
        with self._viewer_lock:
            self.viewer_count += 1
            if self._stop_timer is not None:
                self._stop_timer.cancel()
                self._stop_timer = None
            LOG.emit("task", f"页面已打开（当前 {self.viewer_count} 个）")

    def viewer_left(self) -> None:
        with self._viewer_lock:
            self.viewer_count = max(0, self.viewer_count - 1)
            remaining = self.viewer_count
        LOG.emit("task", f"页面已关闭（剩余 {remaining} 个）")
        if remaining > 0:
            return
        if not self.config.stop_when_no_viewer:
            return
        with self._viewer_lock:
            if self._stop_timer is not None:
                self._stop_timer.cancel()
            self._stop_timer = threading.Timer(
                self.config.viewer_grace_seconds, self._stop_if_no_viewer
            )
            self._stop_timer.daemon = True
            self._stop_timer.start()
        LOG.emit(
            "task",
            f"没有页面在看了，{self.config.viewer_grace_seconds:.0f} 秒后自动停止监测",
            level="warn",
        )

    def _stop_if_no_viewer(self) -> None:
        with self._viewer_lock:
            self._stop_timer = None
            if self.viewer_count > 0:
                return
        stopped = self.stop_running_task()
        if stopped:
            LOG.emit("task", "已无页面观看，监测任务已自动停止", level="warn")
        else:
            LOG.emit("task", "已无页面观看，但当前没有运行中的任务")

    def stop_running_task(self) -> bool:
        stopped = False
        for task in self.store.load_all():
            if task.state is TaskState.RUNNING:
                self.store.upsert(
                    Task(
                        id=task.id,
                        rule=task.rule,
                        duration_seconds=task.duration_seconds,
                        started_at=task.started_at,
                        state=TaskState.STOPPED,
                    )
                )
                stopped = True
        self.stop_session()
        return stopped

    def start_session(self, rule: Rule, duration_seconds: float | None) -> bool:
        if self.session_factory is None:
            return False
        self.stop_session()
        session = self.session_factory(rule, duration_seconds, self.set_boxes)
        self.runner = SessionRunner(self.hub, session)
        self.runner.start()
        return True

    def stop_session(self) -> None:
        if self.runner is not None:
            self.runner.stop()
            self.runner = None
        self.set_boxes([])


class ConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_base_url: str | None = None
    model_api_key: str | None = None
    crop_before_send: bool | None = None


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, Any]


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str
    kind: str
    duration_seconds: float | None = None


class CameraRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str


class CameraBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cameras: list[CameraRequest]


class CameraSelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


def create_app(runtime: Runtime) -> FastAPI:
    app = FastAPI(title="llm-ipc-monitor")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/settings")
    def settings_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "settings.html")

    @app.get("/api/settings")
    def read_settings() -> dict[str, Any]:
        base = runtime.config_path
        if base is None:
            return _settings_view(runtime.config, None, {})
        try:
            effective = load_effective(base)
            overlay = read_overrides(base)
        except ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return _settings_view(effective, base, overlay)

    @app.post("/api/settings")
    def update_settings(update: SettingsUpdate) -> dict[str, Any]:
        """整表提交：页面把全部非密钥字段发回来，这里和磁盘上的生效配置合并。

        密钥字段留空表示不修改（接口从不回显），填了才替换。
        改动写入 config.overrides.toml，重启服务后生效。
        """
        base = runtime.config_path
        if base is None:
            raise HTTPException(
                status_code=409, detail="本次启动没有配置文件路径，无法写回设置"
            )
        try:
            current = load_effective(base)
        except ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        unknown = set(update.values) - set(MonitorConfig.model_fields)
        if unknown:
            raise HTTPException(
                status_code=400, detail=f"未知配置项：{sorted(unknown)}"
            )

        merged = current.model_dump()
        for name, value in update.values.items():
            if name in SECRET_FIELDS:
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                if not isinstance(value, str):
                    raise HTTPException(
                        status_code=400, detail=f"{name} 必须是字符串"
                    )
                merged[name] = value.strip()
            else:
                merged[name] = value

        try:
            candidate = MonitorConfig(**merged)
        except ValidationError as exc:
            raise HTTPException(
                status_code=400, detail=_validation_message(exc)
            ) from exc

        changed = [
            name
            for name in MonitorConfig.model_fields
            if not values_equal(getattr(candidate, name), getattr(current, name))
        ]
        if changed:
            try:
                write_overrides(base, candidate.model_dump())
            except (ConfigError, OSError) as exc:
                raise HTTPException(
                    status_code=500, detail=f"写入覆盖配置失败：{exc}"
                ) from exc

        view = _settings_view(candidate, base, read_overrides(base))
        view["changed"] = changed
        view["restart_required"] = bool(changed)
        return view

    @app.delete("/api/settings/overrides")
    def reset_settings() -> dict[str, Any]:
        base = runtime.config_path
        if base is None:
            raise HTTPException(
                status_code=409, detail="本次启动没有配置文件路径，无法重置设置"
            )
        try:
            deleted = delete_overrides(base)
            effective = load_effective(base)
        except (ConfigError, OSError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        view = _settings_view(effective, base, {})
        view["deleted"] = deleted
        view["changed"] = []
        view["restart_required"] = deleted
        return view

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        session = runtime.runner.session if runtime.runner is not None else None
        snapshot = session.stats(now=time.time()) if session is not None else None
        running = runtime.store.running()
        current = running[0] if running else None
        return {
            "video_online": runtime.hub.is_online,
            "can_start": runtime.store.can_start(),
            "unrecovered": len(runtime.store.unrecovered()),
            "default_duration_seconds": runtime.config.monitor_duration_seconds,
            "running": [task.id for task in running],
            "task": None
            if current is None
            else {
                "id": current.id,
                "name": current.rule.name,
                "kind": current.rule.kind,
                "kind_label": "具象监测" if current.rule.kind == "object" else "语义判断",
                "prompt": current.rule.prompt,
                "duration_seconds": current.duration_seconds,
            },
            "hits": None
            if snapshot is None
            else {
                "count": snapshot.count,
                "last_hit_at": snapshot.last_hit_at,
                "window_seconds": snapshot.window_seconds,
                "stale": snapshot.stale,
            },
        }

    @app.get("/api/config")
    def read_config() -> dict[str, Any]:
        return _config_view(runtime.config)

    @app.post("/api/config")
    def update_config(update: ConfigUpdate) -> dict[str, Any]:
        # 主页面上的模型服务快捷面板：同样写回覆盖层，避免"保存了但重启就丢"。
        base_config = runtime.config
        if runtime.config_path is not None:
            try:
                base_config = load_effective(runtime.config_path)
            except ConfigError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
        merged = base_config.model_dump()
        merged.update(update.model_dump(exclude_none=True))
        try:
            new_config = MonitorConfig(**merged)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if runtime.config_path is not None:
            try:
                write_overrides(runtime.config_path, new_config.model_dump())
            except (ConfigError, OSError) as exc:
                raise HTTPException(
                    status_code=500, detail=f"写入覆盖配置失败：{exc}"
                ) from exc
        runtime.config = new_config
        return _config_view(runtime.config)

    @app.post("/api/tasks")
    def create_task(request: TaskRequest) -> dict[str, Any]:
        if runtime.drafter is None:
            raise HTTPException(status_code=503, detail="尚未配置模型服务，无法解析需求")
        if not runtime.store.can_start():
            raise HTTPException(status_code=409, detail="已有监测任务在跑，请先停止")
        if request.kind not in {"object", "situation"}:
            raise HTTPException(status_code=400, detail="监测类型必须是 object 或 situation")

        try:
            draft: Draft = runtime.drafter(request.kind).draft(request.description)
        except ModelError as exc:
            LOG.emit("task", f"解析需求失败：{exc}", level="error")
            raise HTTPException(
                status_code=502, detail=f"模型没有给出可用的规则：{exc}"
            ) from exc
        if draft.rule is None:
            return {
                "created": False,
                "reason": draft.rejection_reason,
                "alternatives": draft.alternatives,
            }
        duration = (
            request.duration_seconds
            if request.duration_seconds is not None
            else runtime.config.monitor_duration_seconds
        )
        task = Task(
            id=uuid4().hex,
            rule=draft.rule,
            duration_seconds=duration,
            started_at=time.time(),
            state=TaskState.RUNNING,
        )
        runtime.store.upsert(task)
        runtime.start_session(draft.rule, duration)
        return {"created": True, "task_id": task.id, "name": draft.rule.name}

    @app.get("/api/tasks")
    def list_tasks() -> dict[str, Any]:
        return {"tasks": [_task_view(task) for task in runtime.store.load_all()]}

    @app.post("/api/tasks/{task_id}/stop")
    def stop_task(task_id: str) -> dict[str, Any]:
        for task in runtime.store.load_all():
            if task.id == task_id and task.state is TaskState.RUNNING:
                runtime.store.upsert(
                    Task(
                        id=task.id,
                        rule=task.rule,
                        duration_seconds=task.duration_seconds,
                        started_at=task.started_at,
                        state=TaskState.STOPPED,
                    )
                )
                runtime.stop_session()
                LOG.emit("task", f"已手动停止：{task.rule.name}", level="warn")
                return {"stopped": task_id}
        raise HTTPException(status_code=404, detail="没有找到运行中的任务")

    @app.post("/api/tasks/{task_id}/restore")
    def restore_task(task_id: str) -> dict[str, Any]:
        target = next(
            (task for task in runtime.store.load_all() if task.id == task_id), None
        )
        if target is None:
            raise HTTPException(status_code=404, detail="没有这个任务")
        if target.state is TaskState.RUNNING:
            raise HTTPException(status_code=409, detail="这个任务已经在跑了")
        if not runtime.store.can_start():
            raise HTTPException(status_code=409, detail="已有任务在跑，请先停止")
        if runtime.current_camera is None:
            raise HTTPException(status_code=409, detail="还没有选中摄像头")

        restored = Task(
            id=target.id,
            rule=target.rule,
            duration_seconds=target.duration_seconds,
            started_at=time.time(),
            state=TaskState.RUNNING,
        )
        runtime.store.upsert(restored)
        runtime.start_session(restored.rule, restored.duration_seconds)
        LOG.emit("task", f"已从历史恢复：{restored.rule.name}")
        return {"restored": task_id, "name": restored.rule.name}

    @app.delete("/api/tasks/{task_id}")
    def delete_task(task_id: str) -> dict[str, Any]:
        tasks = runtime.store.load_all()
        target = next((task for task in tasks if task.id == task_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="没有这个任务")
        if target.state is TaskState.RUNNING:
            runtime.stop_session()
            LOG.emit(
                "task",
                f"删除的是运行中的任务，已同时停止监测：{target.rule.name}",
                level="warn",
            )
        runtime.store.save_all([task for task in tasks if task.id != task_id])
        return {"deleted": task_id}

    @app.get("/api/cameras")
    def list_cameras() -> dict[str, Any]:
        if runtime.cameras is None:
            return {"cameras": [], "current": runtime.current_camera}
        return {
            "cameras": [
                {"name": camera.name, "url": mask_url(camera.url)}
                for camera in runtime.cameras.all()
            ],
            "current": runtime.current_camera,
        }

    @app.post("/api/cameras")
    def add_camera(request: CameraRequest) -> dict[str, Any]:
        if runtime.cameras is None:
            raise HTTPException(status_code=503, detail="未启用摄像头清单")
        name = request.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="摄像头名称不能为空")
        runtime.cameras.add(Camera(name=name, url=request.url.strip()))
        return list_cameras()

    @app.post("/api/cameras/batch")
    def add_cameras(request: CameraBatchRequest) -> dict[str, Any]:
        if runtime.cameras is None:
            raise HTTPException(status_code=503, detail="未启用摄像头清单")
        if not request.cameras:
            raise HTTPException(status_code=400, detail="没有可添加的摄像头")
        runtime.cameras.add_many(
            [
                Camera(name=item.name.strip(), url=item.url.strip())
                for item in request.cameras
                if item.name.strip() and item.url.strip()
            ]
        )
        return list_cameras()

    @app.delete("/api/cameras/{name}")
    def remove_camera(name: str) -> dict[str, Any]:
        if runtime.cameras is None:
            raise HTTPException(status_code=503, detail="未启用摄像头清单")
        if not runtime.cameras.remove(name):
            raise HTTPException(status_code=404, detail="没有这个摄像头")
        if runtime.current_camera == name:
            runtime.current_camera = None
            runtime.stop_running_task()
            runtime.hub.set_source(NullVideoSource())
        return list_cameras()

    @app.post("/api/cameras/select")
    def select_camera(request: CameraSelectRequest) -> dict[str, Any]:
        if not runtime.select_camera(request.name):
            raise HTTPException(status_code=404, detail="没有这个摄像头，或未启用切换")
        return list_cameras()

    @app.get("/api/logs")
    def read_logs(since: int = 0) -> dict[str, Any]:
        entries = LOG.entries(since=since)
        return {
            "last_seq": LOG.last_seq(),
            "entries": [
                {
                    "seq": entry.seq,
                    "timestamp": entry.timestamp,
                    "level": entry.level,
                    "source": entry.source,
                    "message": entry.message,
                }
                for entry in entries
            ],
        }

    @app.get("/api/events")
    def list_events(limit: int = 50) -> dict[str, Any]:
        if runtime.storage is None:
            return {"events": []}
        return {"events": runtime.storage.list_events(limit=max(1, min(limit, 200)))}

    @app.get("/api/events/{event_id}/thumb")
    def event_thumb(event_id: str) -> FileResponse:
        if runtime.storage is None:
            raise HTTPException(status_code=404, detail="未启用事件存储")
        path = runtime.storage.frame_file(event_id)
        if path is None:
            raise HTTPException(status_code=404, detail="没有这张截图")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/logs/download")
    def download_logs() -> PlainTextResponse:
        lines = [
            f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(entry.timestamp))} "
            f"[{entry.level}] [{entry.source}] {entry.message}"
            for entry in LOG.entries()
        ]
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return PlainTextResponse(
            "\n".join(lines) + ("\n" if lines else ""),
            headers={
                "Content-Disposition": f'attachment; filename="llm-ipc-monitor-log-{stamp}.txt"',
            },
        )

    @app.websocket("/ws/logs")
    async def logs_socket(socket: WebSocket) -> None:
        await socket.accept()
        seen = LOG.last_seq()
        try:
            while True:
                entries = LOG.entries(since=seen)
                if entries:
                    seen = entries[-1].seq
                    await socket.send_json(
                        [
                            {
                                "seq": entry.seq,
                                "timestamp": entry.timestamp,
                                "level": entry.level,
                                "source": entry.source,
                                "message": entry.message,
                            }
                            for entry in entries
                        ]
                    )
                await asyncio.sleep(0.3)
        except WebSocketDisconnect:
            return

    @app.websocket("/ws/presence")
    async def presence_socket(socket: WebSocket) -> None:
        """页面存在连接：最后一个页面关闭后，宽限期到了就自动停止监测。"""
        await socket.accept()
        runtime.viewer_joined()
        try:
            while True:
                await socket.receive_text()
        except WebSocketDisconnect:
            runtime.viewer_left()

    @app.get("/video.mjpg")
    async def video() -> StreamingResponse:
        return StreamingResponse(
            _mjpeg(runtime.hub),
            media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}",
        )

    @app.websocket("/ws/boxes")
    async def boxes_socket(socket: WebSocket) -> None:
        await socket.accept()
        seen = -1
        try:
            while True:
                if runtime.boxes_version != seen:
                    seen = runtime.boxes_version
                    await socket.send_json(runtime.boxes)
                await asyncio.sleep(0.1)
        except WebSocketDisconnect:
            return

    return app


STATE_LABELS = {
    TaskState.RUNNING: "运行中",
    TaskState.STOPPED: "已停止",
    TaskState.UNRECOVERED: "未恢复",
}


def _task_view(task: Task) -> dict[str, Any]:
    return {
        "id": task.id,
        "name": task.rule.name,
        "kind": task.rule.kind,
        "kind_label": "具象监测" if task.rule.kind == "object" else "语义判断",
        "prompt": task.rule.prompt,
        "state": task.state.value,
        "state_label": STATE_LABELS.get(task.state, task.state.value),
        "duration_seconds": task.duration_seconds,
        "started_at": task.started_at,
    }


def _config_view(config: MonitorConfig) -> dict[str, Any]:
    return {
        "model_base_url": config.model_base_url,
        "model_endpoint_class": classify_endpoint(config.model_base_url or ""),
        "has_model_api_key": config.model_api_key is not None,
        "crop_before_send": config.crop_before_send,
        "review_enabled": config.review_enabled,
        "review_model_base_url": config.review_model_base_url,
        "review_model_name": config.review_model_name,
        "has_review_api_key": config.review_model_api_key is not None,
        "review_min_confidence": config.review_min_confidence,
        "review_on_failure": config.review_on_failure,
    }


def _settings_view(
    config: MonitorConfig, base: Path | None, overlay: dict[str, Any]
) -> dict[str, Any]:
    uncovered = missing_fields()
    if uncovered:
        raise HTTPException(
            status_code=500, detail=f"设置页缺少字段元数据：{sorted(uncovered)}"
        )
    overridden = set(overlay)
    return {
        "config_path": str(base) if base is not None else None,
        "overlay_path": str(overlay_path_for(base)) if base is not None else None,
        "overlay_exists": bool(overlay),
        "overridden": sorted(overridden),
        "fields": field_specs(config, overridden),
    }


def _validation_message(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        loc = [item for item in error.get("loc", ()) if isinstance(item, str)]
        name = loc[0] if loc else "配置"
        meta = META.get(name)
        label = f"{meta.label}（{name}）" if meta is not None else name
        parts.append(f"{label}：{error.get('msg', '取值非法')}")
    return "；".join(parts)


async def _mjpeg(hub: FrameHub) -> AsyncIterator[bytes]:
    loop = asyncio.get_running_loop()
    channel: asyncio.Queue[Frame] = asyncio.Queue(maxsize=2)
    stop = threading.Event()

    def pump() -> None:
        try:
            for frame in hub.subscribe(stop):
                if stop.is_set():
                    return
                if channel.full():
                    try:
                        channel.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                loop.call_soon_threadsafe(channel.put_nowait, frame)
        except RuntimeError:
            # 浏览器断开后事件循环已关闭，属于正常退出路径
            return

    threading.Thread(target=pump, name="mjpeg-pump", daemon=True).start()
    try:
        while True:
            frame = await channel.get()
            yield (
                b"--" + BOUNDARY.encode() + b"\r\n"
                b"Content-Type: image/jpeg\r\n"
                b"Content-Length: " + str(len(frame.data)).encode() + b"\r\n\r\n"
                + frame.data
                + b"\r\n"
            )
    finally:
        # 浏览器断开时停掉泵线程并从订阅者列表移除，否则每开一次页面
        # 就漏一个线程和一个死订阅者。
        stop.set()
