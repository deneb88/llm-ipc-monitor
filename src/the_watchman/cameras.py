"""摄像头清单：一次添加多台，启动时或运行中选一台用。

地址里带凭据，所以清单文件必须被 gitignore；对外接口一律脱敏。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse, urlunparse

__all__ = ["Camera", "CameraStore", "mask_url"]


@dataclass(frozen=True, slots=True)
class Camera:
    name: str
    url: str


def mask_url(url: str) -> str:
    """把地址里的用户名密码换成星号，用于展示与日志。"""
    parsed = urlparse(url)
    if not parsed.username and not parsed.password:
        return url
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    return urlunparse(
        (parsed.scheme, f"***:***@{host}", parsed.path, parsed.params, parsed.query, parsed.fragment)
    )


class CameraStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def all(self) -> list[Camera]:
        if not self._path.exists():
            return []
        try:
            raw = tomllib.loads(self._path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError:
            return []
        entries = raw.get("cameras", [])
        if not isinstance(entries, list):
            return []
        cameras: list[Camera] = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            url = item.get("url")
            if isinstance(name, str) and isinstance(url, str) and name and url:
                cameras.append(Camera(name=name, url=url))
        return cameras

    def get(self, name: str) -> Camera | None:
        for camera in self.all():
            if camera.name == name:
                return camera
        return None

    def add(self, camera: Camera) -> None:
        cameras = [item for item in self.all() if item.name != camera.name]
        cameras.append(camera)
        self._write(cameras)

    def add_many(self, cameras: list[Camera]) -> None:
        existing = {item.name: item for item in self.all()}
        for camera in cameras:
            existing[camera.name] = camera
        self._write(list(existing.values()))

    def remove(self, name: str) -> bool:
        cameras = self.all()
        remaining = [item for item in cameras if item.name != name]
        if len(remaining) == len(cameras):
            return False
        self._write(remaining)
        return True

    def _write(self, cameras: list[Camera]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# 摄像头清单（含凭据，已被 .gitignore 忽略，切勿提交）", ""]
        for camera in cameras:
            lines.append("[[cameras]]")
            lines.append(f'name = "{_escape(camera.name)}"')
            lines.append(f'url = "{_escape(camera.url)}"')
            lines.append("")
        self._path.write_text("\n".join(lines), encoding="utf-8")


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')
