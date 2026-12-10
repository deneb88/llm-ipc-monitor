"""底部事件记录流与缩略图 —— 验收测试。

对应需求：
1. 日志区横向缩到一半并左对齐
2. 右半边是事件记录流，每条带检测到的缩略图
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.adapters.storage import FileStorage
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.domain import Event, Frame
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.tasks import TaskStore
from llm_ipc_monitor.web import Runtime, create_app

HTML = Path("src/llm_ipc_monitor/web/static/index.html")


def page() -> str:
    return HTML.read_text(encoding="utf-8")


def jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (320, 180), (40, 90, 160)).save(buffer, format="JPEG")
    return buffer.getvalue()


def make_event(timestamp: float, name: str = "盆栽监测", with_frame: bool = True) -> Event:
    return Event(
        rule_name=name,
        timestamp=timestamp,
        confidence=0.55,
        description="a potted plant",
        target_id="a potted plant#1",
        frame=Frame(data=jpeg(), timestamp=timestamp) if with_frame else None,
    )


def runtime(tmp_path: Path) -> tuple[Runtime, FileStorage]:
    storage = FileStorage(tmp_path, retention_days=30)
    rt = Runtime(
        config=MonitorConfig(),
        hub=FrameHub(FakeVideoSource([])),
        store=TaskStore(tmp_path / "tasks.json"),
        storage=storage,
    )
    return rt, storage


class Test存储读取:
    def test_空目录返回空列表(self, tmp_path: Path) -> None:
        assert FileStorage(tmp_path, retention_days=30).list_events() == []

    def test_落盘后能列出(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        storage.save(make_event(1000.0))
        assert len(storage.list_events()) == 1

    def test_记录含任务名与置信度(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        storage.save(make_event(1000.0))
        record = storage.list_events()[0]
        assert record["rule_name"] == "盆栽监测"
        assert record["confidence"] == pytest.approx(0.55)

    def test_按时间倒序(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        storage.save(make_event(1000.0, "旧"))
        storage.save(make_event(2000.0, "新"))
        assert storage.list_events()[0]["rule_name"] == "新"

    def test_限制条数(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        for index in range(5):
            storage.save(make_event(float(index), f"任务{index}"))
        assert len(storage.list_events(limit=2)) == 2

    def test_标明有无截图(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        storage.save(make_event(1000.0, "有图", with_frame=True))
        storage.save(make_event(1100.0, "无图", with_frame=False))
        records = {item["rule_name"]: item for item in storage.list_events()}
        assert records["有图"]["has_thumb"] is True
        assert records["无图"]["has_thumb"] is False

    def test_损坏的事件目录被跳过(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        broken = tmp_path / "events" / "0000001000.000000-坏-abc"
        broken.mkdir(parents=True)
        (broken / "event.json").write_text("不是 JSON", encoding="utf-8")
        assert storage.list_events() == []


class Test截图文件:
    def test_能取到截图路径(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        directory = storage.save(make_event(1000.0))
        path = storage.frame_file(directory.name)
        assert path is not None and path.is_file()

    def test_不存在的事件返回空(self, tmp_path: Path) -> None:
        assert FileStorage(tmp_path, retention_days=30).frame_file("nope") is None

    @pytest.mark.parametrize(
        "evil",
        ["../tasks.json", "..\\tasks.json", "a/b", "", "..", "events/../x"],
    )
    def test_路径穿越被拒绝(self, tmp_path: Path, evil: str) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        storage.save(make_event(1000.0))
        assert storage.frame_file(evil) is None


class Test接口:
    def test_列出事件(self, tmp_path: Path) -> None:
        rt, storage = runtime(tmp_path)
        storage.save(make_event(1000.0))
        data = TestClient(create_app(rt)).get("/api/events").json()
        assert len(data["events"]) == 1

    def test_缩略图返回图片(self, tmp_path: Path) -> None:
        rt, storage = runtime(tmp_path)
        directory = storage.save(make_event(1000.0))
        response = TestClient(create_app(rt)).get(f"/api/events/{directory.name}/thumb")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/jpeg")

    def test_缩略图不存在返回404(self, tmp_path: Path) -> None:
        rt, _ = runtime(tmp_path)
        assert TestClient(create_app(rt)).get("/api/events/nope/thumb").status_code == 404

    def test_路径穿越返回404(self, tmp_path: Path) -> None:
        rt, storage = runtime(tmp_path)
        storage.save(make_event(1000.0))
        client = TestClient(create_app(rt))
        assert client.get("/api/events/..%2F..%2Ftasks.json/thumb").status_code == 404

    def test_限制条数被收敛(self, tmp_path: Path) -> None:
        rt, storage = runtime(tmp_path)
        storage.save(make_event(1000.0))
        assert TestClient(create_app(rt)).get("/api/events?limit=9999").status_code == 200

    def test_未启用存储时返回空(self, tmp_path: Path) -> None:
        rt = Runtime(
            config=MonitorConfig(),
            hub=FrameHub(FakeVideoSource([])),
            store=TaskStore(tmp_path / "tasks.json"),
        )
        assert TestClient(create_app(rt)).get("/api/events").json()["events"] == []


class Test页面布局:
    def test_底部拆成两栏(self) -> None:
        assert re.search(r"#bottom \{[^}]*grid-template-columns: 1fr 1fr", page()) is not None

    def test_日志在左_事件在右(self) -> None:
        source = page()
        term = source.index('id="term"')
        events = source.index('id="events"')
        assert term < events

    def test_有事件面板(self) -> None:
        source = page()
        assert 'id="eventBody"' in source
        assert "事件记录" in source

    def test_事件行带缩略图(self) -> None:
        source = page()
        assert "/thumb" in source
        assert "img.loading = 'lazy'" in source

    def test_无截图时有占位(self) -> None:
        assert "无图" in page()

    def test_事件流定时刷新(self) -> None:
        assert "setInterval(loadEvents, 5000)" in page()
