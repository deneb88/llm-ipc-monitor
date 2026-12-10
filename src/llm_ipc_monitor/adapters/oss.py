"""阿里云 OSS 图床适配器。

上传走 OSS V1 签名 PUT，返回预签名下载链接（带过期时间），
因为微信取图必须能公网访问，而私有桶不能直接公开。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from email.utils import formatdate
from urllib.parse import quote

import httpx

from llm_ipc_monitor.adapters.imagehost import ImageHostError

__all__ = ["AliyunOssImageHost", "OssError"]

CONTENT_TYPE = "image/jpeg"


class OssError(ImageHostError):
    """OSS 上传失败。继承 ImageHostError，让上层统一降级处理。"""


class AliyunOssImageHost:
    def __init__(
        self,
        *,
        access_key_id: str,
        access_key_secret: str,
        region: str,
        bucket: str,
        prefix: str = "",
        presign_expires: int = 86400,
        client: httpx.Client | None = None,
    ) -> None:
        self._id = access_key_id
        self._secret = access_key_secret
        self._bucket = bucket
        self._prefix = prefix.strip("/")
        self._expires = presign_expires
        self._host = f"https://{bucket}.oss-{region}.aliyuncs.com"
        self._client = client or httpx.Client(timeout=30.0, trust_env=False)

    def _sign(self, verb: str, date: str, resource: str, content_type: str = "") -> str:
        payload = f"{verb}\n\n{content_type}\n{date}\n{resource}"
        digest = hmac.new(
            self._secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1
        ).digest()
        return base64.b64encode(digest).decode("ascii")

    def _object_key(self, key: str) -> str:
        return f"{self._prefix}/{key}" if self._prefix else key

    def upload(self, data: bytes, key: str) -> str:
        object_key = self._object_key(key)
        resource = f"/{self._bucket}/{object_key}"
        date = formatdate(usegmt=True)
        signature = self._sign("PUT", date, resource, CONTENT_TYPE)
        try:
            response = self._client.put(
                f"{self._host}/{quote(object_key)}",
                content=data,
                headers={
                    "Date": date,
                    "Content-Type": CONTENT_TYPE,
                    "Authorization": f"OSS {self._id}:{signature}",
                },
            )
        except httpx.HTTPError as exc:
            raise OssError(f"OSS 上传失败：{exc}") from exc
        if response.status_code >= 400:
            raise OssError(f"OSS 返回 HTTP {response.status_code}")
        return self.presigned_url(object_key)

    def presigned_url(self, object_key: str) -> str:
        expires = int(time.time()) + self._expires
        resource = f"/{self._bucket}/{object_key}"
        signature = self._sign("GET", str(expires), resource)
        return (
            f"{self._host}/{quote(object_key)}"
            f"?OSSAccessKeyId={self._id}"
            f"&Expires={expires}"
            f"&Signature={quote(signature, safe='')}"
        )
