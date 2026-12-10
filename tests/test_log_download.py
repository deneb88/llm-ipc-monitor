"""画面不遮挡日志区、日志可下载 —— 回归测试。"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.tasks import TaskStore
from llm_ipc_monitor.web import Runtime, create_app

HTML = Path("src/llm_ipc_monitor/web/static/index.html")


def page() -> str:
    return HTML.read_text(encoding="utf-8")


def client(tmp_path: Path) -> TestClient:
    runtime = Runtime(
        config=MonitorConfig(),
        hub=FrameHub(FakeVideoSource([])),
        store=TaskStore(tmp_path / "tasks.json"),
    )
    return TestClient(create_app(runtime))


class Test画面不溢出:
    def test_画面不再用宽高比推高度(self) -> None:
        """aspect-ratio 会让高度超出网格行，溢到下方日志区。"""
        stage = re.search(r"\.stage \{[^}]*\}", page())
        assert stage is not None
        assert "aspect-ratio" not in stage.group()

    def test_画面填满所在单元格(self) -> None:
        stage = re.search(r"\.stage \{[^}]*\}", page())
        assert stage is not None
        assert "height: 100%" in stage.group()
        assert "min-height: 0" in stage.group()

    def test_主区域裁掉溢出(self) -> None:
        main = re.search(r"main \{[^}]*\}", page())
        assert main is not None
        assert "overflow: hidden" in main.group()

    def test_日志区仍在画面下方(self) -> None:
        """布局是两行：上面主区域，下面日志区。"""
        layout = re.search(r"\.layout \{[^}]*\}", page())
        assert layout is not None
        assert "grid-template-rows" in layout.group()


class Test日志下载:
    def test_有下载按钮(self) -> None:
        source = page()
        assert 'id="termDownload"' in source
        assert "下载" in source

    def test_下载走浏览器原生下载(self) -> None:
        assert "link.href = '/api/logs/download'" in page()

    def test_下载接口返回文本(self, tmp_path: Path) -> None:
        LOG.clear()
        LOG.emit("video", "测试行一")
        response = client(tmp_path).get("/api/logs/download")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")

    def test_下载带附件文件名(self, tmp_path: Path) -> None:
        LOG.clear()
        LOG.emit("video", "测试行一")
        response = client(tmp_path).get("/api/logs/download")
        disposition = response.headers["content-disposition"]
        assert "attachment" in disposition
        assert "llm-ipc-monitor-log-" in disposition
        assert disposition.endswith('.txt"')

    def test_下载内容包含级别与来源(self, tmp_path: Path) -> None:
        LOG.clear()
        LOG.emit("detector", "检测到目标", level="warn")
        body = client(tmp_path).get("/api/logs/download").text
        assert "[warn]" in body
        assert "[detector]" in body
        assert "检测到目标" in body

    def test_下载内容带时间戳(self, tmp_path: Path) -> None:
        LOG.clear()
        LOG.emit("video", "一行")
        body = client(tmp_path).get("/api/logs/download").text
        assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", body) is not None

    def test_空日志也能下载(self, tmp_path: Path) -> None:
        LOG.clear()
        response = client(tmp_path).get("/api/logs/download")
        assert response.status_code == 200
        assert response.text == ""

    def test_下载不泄露凭据(self, tmp_path: Path) -> None:
        LOG.clear()
        LOG.emit("video", "普通日志")
        body = client(tmp_path).get("/api/logs/download").text
        assert "secret" not in body
