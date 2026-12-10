"""Vercel Web Interface Guidelines 合规 —— 回归测试。

覆盖第二轮 UI 审查（按 Vercel 指南）修复的每一项。
"""

from __future__ import annotations

import re
from pathlib import Path

HTML = Path("src/llm_ipc_monitor/web/static/index.html")


def page() -> str:
    return HTML.read_text(encoding="utf-8")


class Test无障碍:
    def test_有_h1(self) -> None:
        assert "<h1>" in page()

    def test_有跳转链接(self) -> None:
        source = page()
        assert 'class="skip"' in source
        assert 'href="#main"' in source
        assert 'id="main"' in source

    def test_装饰性圆点对辅助技术隐藏(self) -> None:
        assert '<span class="dot" aria-hidden="true">' in page()

    def test_状态区有实时播报(self) -> None:
        assert 'id="status" class="muted" aria-live="polite"' in page()

    def test_拒答区有实时播报(self) -> None:
        assert 'id="rejectReason" aria-live="polite"' in page()

    def test_批量输入框有标签(self) -> None:
        assert '<label for="camBatch">' in page()


class Test表单:
    def test_占位符以省略号结尾(self) -> None:
        placeholders = re.findall(r'placeholder="([^"]*)"', page())
        assert placeholders, "页面没有占位符"
        for text in placeholders:
            assert text.endswith("…"), f"占位符未以 … 结尾：{text}"

    def test_输入控件都有_name(self) -> None:
        for element_id in ("desc", "kind", "duration", "cameraSelect", "camName", "camUrl", "camBatch", "baseurl", "apikey", "crop"):
            pattern = rf'id="{element_id}"[^>]*name="'
            assert re.search(pattern, page()) is not None, f"{element_id} 缺少 name"

    def test_非认证字段关闭自动填充(self) -> None:
        for element_id in ("desc", "camName", "camUrl", "camBatch", "baseurl"):
            pattern = rf'id="{element_id}"[^>]*autocomplete="off"'
            assert re.search(pattern, page()) is not None, f"{element_id} 缺少 autocomplete=off"

    def test_地址字段用_url_类型(self) -> None:
        assert 'type="url" id="camUrl"' in page()
        assert 'type="url" id="baseurl"' in page()

    def test_密钥与地址关闭拼写检查(self) -> None:
        source = page()
        assert re.search(r'id="apikey"[^>]*spellcheck="false"', source) is not None
        assert re.search(r'id="camUrl"[^>]*spellcheck="false"', source) is not None

    def test_提交失败后焦点移到错误处(self) -> None:
        source = page()
        assert "document.getElementById('desc').focus()" in source
        assert "document.getElementById('rejectReason').focus()" in source

    def test_有未保存内容提醒(self) -> None:
        source = page()
        assert "beforeunload" in source
        assert "formTouched" in source


class Test动效:
    def test_呼吸灯响应减弱动效偏好(self) -> None:
        source = page()
        assert "prefers-reduced-motion" in source
        assert "#taskBanner .dot { animation: none; }" in source

    def test_只动不透明度不触发重排(self) -> None:
        """蓝框光晕改用伪元素的 opacity 过渡，而非 border-color/box-shadow。"""
        source = page()
        assert ".stage::after" in source
        assert "transition: opacity .25s" in source

    def test_没有_transition_all(self) -> None:
        assert "transition: all" not in page()


class Test排版:
    def test_标题使用平衡换行(self) -> None:
        assert "text-wrap: balance" in page()

    def test_数字使用等宽数字(self) -> None:
        source = page()
        assert "font-variant-numeric: tabular-nums" in source

    def test_没有三个点的省略号(self) -> None:
        assert "..." not in page()


class Test内容容纳:
    def test_任务描述过长时截断(self) -> None:
        source = page()
        assert re.search(r"\.task \.meta \{[^}]*text-overflow: ellipsis", source) is not None


class Test图片:
    def test_画面有显式宽高(self) -> None:
        assert re.search(r'<img id="video"[^>]*width="\d+"', page()) is not None
        assert re.search(r'<img id="video"[^>]*height="\d+"', page()) is not None


class Test性能:
    def test_绘制时不再读布局(self) -> None:
        source = page()
        assert "function measureOverlay()" in source
        assert "overlay.clientWidth" not in source.split("function draw()")[1].split("function ")[0]

    def test_日志批量追加(self) -> None:
        assert "createDocumentFragment" in page()


class Test状态与导航:
    def test_摄像头选择写进地址栏(self) -> None:
        source = page()
        assert "url.searchParams.set('camera', name)" in source
        assert "history.replaceState" in source

    def test_刷新后按地址栏恢复选择(self) -> None:
        assert "searchParams.get('camera')" in page()


class Test触控:
    def test_有_touch_action(self) -> None:
        assert "touch-action: manipulation" in page()

    def test_有点击高亮色(self) -> None:
        assert "-webkit-tap-highlight-color" in page()

    def test_根元素抑制橡皮筋(self) -> None:
        assert "overscroll-behavior: none" in page()

    def test_侧栏可滚动不溢出(self) -> None:
        assert re.search(r"aside \{[^}]*overflow-y: auto", page()) is not None


class Test安全区:
    def test_布局考虑刘海屏(self) -> None:
        assert "env(safe-area-inset-top)" in page()

    def test_提示条考虑安全区(self) -> None:
        assert "env(safe-area-inset-right)" in page()


class Test深色模式:
    def test_声明深色配色方案(self) -> None:
        assert "color-scheme: dark" in page()

    def test_有主题色元标签(self) -> None:
        assert '<meta name="theme-color" content="#14161a">' in page()


class Test本地化:
    def test_时间用_Intl_格式化(self) -> None:
        source = page()
        assert "new Intl.DateTimeFormat(" in source
        assert "function pad(" not in source
        assert "function stamp(" not in source

    def test_数字用_Intl_格式化(self) -> None:
        assert "new Intl.NumberFormat()" in page()

    def test_代码标记不被自动翻译(self) -> None:
        assert 'translate="no"' in page()


class Test悬停与激活:
    def test_按钮有悬停态(self) -> None:
        assert "button:hover:not(:disabled)" in page()

    def test_按钮有按压态(self) -> None:
        assert "button:active:not(:disabled)" in page()

    def test_危险按钮有独立悬停色(self) -> None:
        assert "button.danger:hover:not(:disabled)" in page()


class Test文案:
    def test_保存按钮说明保存什么(self) -> None:
        assert "保存模型服务配置" in page()

    def test_删除了冗余的切换按钮(self) -> None:
        assert 'id="switchCamera"' not in page()

    def test_错误提示给出下一步(self) -> None:
        assert "例如「监测一只黑色的猫」" in page()


class Test结构合法性:
    def test_没有多余的闭合标签(self) -> None:
        source = page()
        opens = len(re.findall(r"<div\b", source))
        closes = len(re.findall(r"</div>", source))
        assert opens == closes, f"div 开合不匹配：{opens} 开 / {closes} 合"

    def test_所有按钮有_type(self) -> None:
        buttons = re.findall(r"<button[^>]*>", page())
        assert buttons
        for tag in buttons:
            assert 'type="button"' in tag, f"按钮缺少 type：{tag}"
