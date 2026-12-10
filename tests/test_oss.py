"""阿里云 OSS 图床适配器 —— 验收测试。

对应 009 的实质缺口：OSS 走签名上传 + 预签名下载链接，不是简单 PUT + Bearer。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from llm_ipc_monitor.adapters.oss import AliyunOssImageHost, OssError

KEY_ID = "test-key-id"
KEY_SECRET = "test-key-secret"


def host_with(
    handler: object,
    *,
    prefix: str = "uploads",
    expires: int = 86400,
) -> tuple[AliyunOssImageHost, list[httpx.Request]]:
    captured: list[httpx.Request] = []

    def _handle(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return handler(request)  # type: ignore[operator]

    client = httpx.Client(transport=httpx.MockTransport(_handle), trust_env=False)
    return (
        AliyunOssImageHost(
            access_key_id=KEY_ID,
            access_key_secret=KEY_SECRET,
            region="cn-shanghai",
            bucket="example-bucket",
            prefix=prefix,
            presign_expires=expires,
            client=client,
        ),
        captured,
    )


def ok(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200)


def expected_signature(verb: str, date: str, resource: str, content_type: str = "") -> str:
    payload = f"{verb}\n\n{content_type}\n{date}\n{resource}"
    digest = hmac.new(
        KEY_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1
    ).digest()
    return base64.b64encode(digest).decode("ascii")


class Test上传签名:
    def test_走_oss_域名(self) -> None:
        host, captured = host_with(ok)
        host.upload(b"data", "abc.jpg")
        assert captured[0].url.host == "example-bucket.oss-cn-shanghai.aliyuncs.com"

    def test_对象路径带前缀(self) -> None:
        host, captured = host_with(ok)
        host.upload(b"data", "abc.jpg")
        assert captured[0].url.path == "/uploads/abc.jpg"

    def test_前缀为空时不出现双斜杠(self) -> None:
        host, captured = host_with(ok, prefix="")
        host.upload(b"data", "abc.jpg")
        assert captured[0].url.path == "/abc.jpg"

    def test_携带_oss_授权头(self) -> None:
        host, captured = host_with(ok)
        host.upload(b"data", "abc.jpg")
        assert captured[0].headers["authorization"].startswith(f"OSS {KEY_ID}:")

    def test_签名可复算且正确(self) -> None:
        host, captured = host_with(ok)
        host.upload(b"data", "abc.jpg")
        header = captured[0].headers["authorization"]
        signature = header.split(":", 1)[1]
        date = captured[0].headers["date"]
        assert signature == expected_signature(
            "PUT", date, "/example-bucket/uploads/abc.jpg", "image/jpeg"
        )

    def test_上传失败抛出错误(self) -> None:
        def bad(_: httpx.Request) -> httpx.Response:
            return httpx.Response(403)

        host, _ = host_with(bad)
        with pytest.raises(OssError):
            host.upload(b"data", "abc.jpg")


class Test预签名链接:
    def test_返回的链接指向同一对象(self) -> None:
        host, _ = host_with(ok)
        url = host.upload(b"data", "abc.jpg")
        assert urlparse(url).path == "/uploads/abc.jpg"

    def test_链接带签名三要素(self) -> None:
        host, _ = host_with(ok)
        url = host.upload(b"data", "abc.jpg")
        query = parse_qs(urlparse(url).query)
        assert query["OSSAccessKeyId"] == [KEY_ID]
        assert "Expires" in query
        assert "Signature" in query

    def test_过期时间符合配置(self) -> None:
        host, _ = host_with(ok, expires=3600)
        url = host.upload(b"data", "abc.jpg")
        expires = int(parse_qs(urlparse(url).query)["Expires"][0])
        import time

        assert 3500 <= expires - int(time.time()) <= 3600

    def test_签名可复算且正确(self) -> None:
        host, _ = host_with(ok)
        url = host.upload(b"data", "abc.jpg")
        query = parse_qs(urlparse(url).query)
        expires = query["Expires"][0]
        from urllib.parse import unquote

        signature = unquote(query["Signature"][0])
        assert signature == expected_signature(
            "GET", expires, "/example-bucket/uploads/abc.jpg"
        )


class Test凭据卫生:
    def test_密钥不出现在_repr(self) -> None:
        host, _ = host_with(ok)
        assert KEY_SECRET not in repr(host)

    def test_源码中没有硬编码密钥(self) -> None:
        from pathlib import Path

        source = Path("src/llm_ipc_monitor/adapters/oss.py").read_text(encoding="utf-8")
        assert "LTAI" not in source
        assert KEY_SECRET not in source
