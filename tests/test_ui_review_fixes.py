"""UI 审查后的修复 —— 回归测试。

覆盖：
- C1 删除运行中任务要停会话（后端，已在 test_task_history 覆盖，这里测页面侧）
- C2 检测框按 object-fit: contain 的真实画面区域换算
- C3 默认监测时长必须是 1 小时
- M1 任务列表数据不变时不重建 DOM
- M2/M3 所有请求有错误处理与成功反馈
- M4 不用 alert
- M5 破坏性操作两步确认
- M6 摄像头选了即切换
- M7 空描述拦截
- M8 提交时按钮禁用
- m1 时间戳对比度
- m2 焦点可见
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.config import MonitorConfig
from llm_ipc_monitor.hub import FrameHub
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


class Test默认时长:
    def test_滑块默认值指向一小时(self) -> None:
        """DURATIONS[3] = 3600 = 1 小时；规格要求默认 1 小时。"""
        assert re.search(r'id="duration"[^>]*value="3"', page()) is not None

    def test_时长表第三项是一小时(self) -> None:
        durations = re.search(r"const DURATIONS = \[([^\]]+)\]", page())
        assert durations is not None
        values = [item.strip() for item in durations.group(1).split(",")]
        assert values[3] == "3600"


class Test检测框对齐:
    def test_按画面真实尺寸换算(self) -> None:
        source = page()
        assert "video.naturalWidth" in source
        assert "Math.min(cw / vw, ch / vh)" in source

    def test_计算了居中偏移(self) -> None:
        source = page()
        assert "ox = (cw - dw) / 2" in source
        assert "oy = (ch - dh) / 2" in source

    def test_画面加载后重绘(self) -> None:
        assert "video.addEventListener('load', draw)" in page()

    def test_不在每次绘制时重设画布尺寸(self) -> None:
        """每次重设会重新分配画布，尺寸只在 measureOverlay 里量一次。"""
        source = page()
        assert "function measureOverlay()" in source
        assert "overlay.width !== overlay.clientWidth" not in source


class Test任务列表不重建:
    def test_有数据签名比对(self) -> None:
        assert "taskSignature" in page()

    def test_签名相同则跳过重建(self) -> None:
        assert "if (signature === taskSignature) { return; }" in page()


class Test错误处理与反馈:
    def test_有统一的请求封装(self) -> None:
        assert "async function api(path, options)" in page()

    def test_请求封装检查响应状态(self) -> None:
        source = page()
        assert "if (!response.ok)" in source
        assert "throw new Error(detail)" in source

    def test_有提示条(self) -> None:
        source = page()
        assert "function toast(message, kind)" in source
        assert 'id="toasts"' in source

    def test_不再有裸_fetch_调用(self) -> None:
        """除 api() 自身外，不应再有直接 fetch。"""
        source = page()
        calls = re.findall(r"(?<![\w.])fetch\(", source)
        assert len(calls) == 1, f"发现 {len(calls)} 处 fetch，应只有 api() 里那一处"


class Test不再用_alert:
    def test_页面没有_alert(self) -> None:
        assert "alert(" not in page()


class Test破坏性操作确认:
    def test_有两步确认函数(self) -> None:
        assert "function armConfirm(" in page()

    def test_删除任务走确认(self) -> None:
        assert "armConfirm(remove, '删除'" in page()

    def test_删除摄像头走确认(self) -> None:
        assert "armConfirm(event.currentTarget, '删除所选摄像头'" in page()


class Test摄像头选了即切换:
    def test_下拉绑定_change_事件(self) -> None:
        assert "cameraSelect').addEventListener('change', switchCamera)" in page()

    def test_切换函数存在(self) -> None:
        assert "async function switchCamera()" in page()


class Test表单校验:
    def test_空描述被拦截(self) -> None:
        source = page()
        assert "if (!description)" in source
        assert "先写一句要监测什么" in source

    def test_提交时按钮禁用(self) -> None:
        source = page()
        assert "button.disabled = true" in source
        assert "button.textContent = '解析中…'" in source

    def test_提交结束后按钮恢复(self) -> None:
        assert "button.textContent = '开始监测'" in page()


class Test无障碍:
    def test_时间戳对比度已提高(self) -> None:
        """原 #5b6472 在深底上约 3.3:1，不达 AA；应改为 #8b93a1。"""
        source = page()
        assert ".ln .t { color: #8b93a1;" in source
        assert "#5b6472" not in source

    def test_有焦点可见样式(self) -> None:
        assert ":focus-visible" in page()

    def test_提示区有无障碍标记(self) -> None:
        assert 'aria-live="polite"' in page()

    def test_禁用按钮有样式(self) -> None:
        assert "button:disabled" in page()


class Test日志面板高度:
    def test_不再是固定高度(self) -> None:
        source = page()
        assert "minmax(150px, 28vh)" in source
        assert "240px" not in source


class Test页面仍可访问:
    def test_首页正常返回(self, tmp_path: Path) -> None:
        response = client(tmp_path).get("/")
        assert response.status_code == 200
        assert "llm-ipc-monitor" in response.text


@pytest.mark.parametrize(
    "marker",
    ["cameraSelect", "taskList", "termBody", "taskBanner", "toasts"],
)
def test_关键元素都在(marker: str, tmp_path: Path) -> None:
    assert marker in client(tmp_path).get("/").text
