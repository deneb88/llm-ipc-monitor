"""009 截图裁剪、私有图床与带图通知 —— 验收测试。

对应任务验收标准：
1. 通知中的图片只含目标区域，不含背景与其他人
2. 图床地址是配置项，代码与默认值中不出现任何特定图床
3. 上传失败时通知降级为纯文字并给出提示，不静默丢失
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from PIL import Image

from llm_ipc_monitor.adapters import FakeNotifier
from llm_ipc_monitor.adapters.imagehost import (
    HttpPutImageHost,
    ImageHostError,
    ImageNotifier,
)
from llm_ipc_monitor.crop import crop_to_box
from llm_ipc_monitor.domain import Event, Frame


def jpeg(width: int, height: int, color: tuple[int, int, int] = (10, 20, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="JPEG")
    return buffer.getvalue()


def event(*, box: tuple[float, float, float, float] | None, data: bytes | None) -> Event:
    frame = Frame(data=data, timestamp=1.0) if data is not None else None
    return Event(
        rule_name="黑猫",
        timestamp=1.0,
        confidence=0.9,
        description="cat",
        target_id="cat#1",
        frame=frame,
        box=box,
    )


class RecordingHost:
    def __init__(self, fail: bool = False) -> None:
        self.uploaded: list[tuple[bytes, str]] = []
        self._fail = fail

    def upload(self, data: bytes, key: str) -> str:
        if self._fail:
            raise ImageHostError("图床返回 HTTP 500")
        self.uploaded.append((data, key))
        return f"https://host.example.invalid/{key}"


class Test裁剪:
    def test_裁剪结果尺寸等于目标区域(self) -> None:
        data = jpeg(200, 100)
        cropped = crop_to_box(data, (0.25, 0.5, 0.75, 1.0))
        with Image.open(io.BytesIO(cropped)) as image:
            assert image.size == (100, 50)

    def test_裁剪结果仍为_jpeg(self) -> None:
        cropped = crop_to_box(jpeg(200, 100), (0.0, 0.0, 0.5, 0.5))
        assert cropped[:2] == b"\xff\xd8"

    def test_归一化坐标越界被收敛(self) -> None:
        cropped = crop_to_box(jpeg(200, 100), (-0.5, -0.5, 0.5, 0.5))
        with Image.open(io.BytesIO(cropped)) as image:
            assert image.size == (100, 50)

    def test_无效框抛出错误(self) -> None:
        try:
            crop_to_box(jpeg(200, 100), (0.5, 0.5, 0.5, 0.5))
        except ValueError:
            return
        raise AssertionError("应当抛出 ValueError")


class Test带图通知:
    def test_有目标框时上传裁剪小图(self) -> None:
        host = RecordingHost()
        inner = FakeNotifier()
        notifier = ImageNotifier(inner, host, crop=True)
        notifier.notify(event(box=(0.25, 0.5, 0.75, 1.0), data=jpeg(200, 100)))

        assert len(host.uploaded) == 1
        with Image.open(io.BytesIO(host.uploaded[0][0])) as image:
            assert image.size == (100, 50)

    def test_裁剪关闭时上传全画面(self) -> None:
        host = RecordingHost()
        notifier = ImageNotifier(FakeNotifier(), host, crop=False)
        notifier.notify(event(box=(0.25, 0.5, 0.75, 1.0), data=jpeg(200, 100)))

        with Image.open(io.BytesIO(host.uploaded[0][0])) as image:
            assert image.size == (200, 100)

    def test_无目标框时不裁剪(self) -> None:
        host = RecordingHost()
        notifier = ImageNotifier(FakeNotifier(), host, crop=True)
        notifier.notify(event(box=None, data=jpeg(200, 100)))

        with Image.open(io.BytesIO(host.uploaded[0][0])) as image:
            assert image.size == (200, 100)

    def test_图片地址传给通知渠道(self) -> None:
        host = RecordingHost()
        inner = FakeNotifier()
        ImageNotifier(inner, host, crop=True).notify(event(box=None, data=jpeg(10, 10)))
        assert inner.image_urls[0] == "https://host.example.invalid/" + host.uploaded[0][1]

    def test_无截图时不配图(self) -> None:
        host = RecordingHost()
        inner = FakeNotifier()
        ImageNotifier(inner, host, crop=True).notify(event(box=None, data=None))
        assert host.uploaded == []
        assert inner.image_urls[0] is None


class Test上传失败降级:
    def test_上传失败时降级为纯文字(self) -> None:
        host = RecordingHost(fail=True)
        inner = FakeNotifier()
        ImageNotifier(inner, host, crop=True).notify(event(box=None, data=jpeg(10, 10)))
        assert len(inner.calls) == 1
        assert inner.image_urls[0] is None

    def test_上传失败时通知不丢失(self) -> None:
        host = RecordingHost(fail=True)
        inner = FakeNotifier()
        ImageNotifier(inner, host, crop=True).notify(event(box=None, data=jpeg(10, 10)))
        assert inner.calls[0].rule_name == "黑猫"

    def test_裁剪失败时降级为不配图(self) -> None:
        host = RecordingHost()
        inner = FakeNotifier()
        ImageNotifier(inner, host, crop=True).notify(
            event(box=(0.9, 0.9, 0.1, 0.1), data=jpeg(200, 100))
        )
        assert inner.image_urls[0] is None


class Test图床适配器:
    def test_地址可配置(self) -> None:
        captured: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200)

        client = httpx.Client(transport=httpx.MockTransport(handle), trust_env=False)
        host = HttpPutImageHost("https://host.example.invalid/put", "tok", client=client)
        url = host.upload(b"data", "abc.jpg")

        assert captured[0].url.path.endswith("/put/abc.jpg")
        assert url == "https://host.example.invalid/put/abc.jpg"

    def test_公开地址与上传地址可分离(self) -> None:
        def handle(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200)

        client = httpx.Client(transport=httpx.MockTransport(handle), trust_env=False)
        host = HttpPutImageHost(
            "https://upload.example.invalid",
            "tok",
            public_base="https://cdn.example.invalid",
            client=client,
        )
        assert host.upload(b"d", "k.jpg") == "https://cdn.example.invalid/k.jpg"

    def test_上传失败抛出错误(self) -> None:
        def handle(_: httpx.Request) -> httpx.Response:
            return httpx.Response(500)

        client = httpx.Client(transport=httpx.MockTransport(handle), trust_env=False)
        host = HttpPutImageHost("https://host.example.invalid", "tok", client=client)
        try:
            host.upload(b"d", "k.jpg")
        except ImageHostError:
            return
        raise AssertionError("应当抛出 ImageHostError")

    def test_凭据不出现在_repr(self) -> None:
        host = HttpPutImageHost("https://host.example.invalid", "super-secret-token")
        assert "super-secret-token" not in repr(host)


class Test无特定图床:
    def test_源码中没有硬编码图床地址(self) -> None:
        source = Path("src/llm_ipc_monitor/adapters/imagehost.py").read_text(encoding="utf-8")
        assert re.search(r"https?://(?!host\.example|upload\.example|cdn\.example)", source) is None

    def test_默认配置中没有图床地址(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        assert MonitorConfig().image_host_url is None
