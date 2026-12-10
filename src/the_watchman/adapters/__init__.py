"""适配器：外部依赖的隔离层。"""

from __future__ import annotations

from the_watchman.adapters.fakes import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
)
from the_watchman.adapters.imagehost import (
    HttpPutImageHost,
    ImageHost,
    ImageHostError,
    ImageNotifier,
)
from the_watchman.adapters.model import ModelError, OpenAICompatModelClient
from the_watchman.adapters.oss import AliyunOssImageHost, OssError
from the_watchman.adapters.protocols import (
    Detector,
    ModelClient,
    Notifier,
    Storage,
    TextModelClient,
    VideoSource,
)
from the_watchman.adapters.serverchan import NotifyError, ServerChanNotifier
from the_watchman.adapters.storage import FileStorage

__all__ = [
    "AliyunOssImageHost",
    "Detector",
    "FakeDetector",
    "FakeModelClient",
    "FakeNotifier",
    "FakeStorage",
    "FakeVideoSource",
    "FileStorage",
    "HttpPutImageHost",
    "ImageHost",
    "ImageHostError",
    "ImageNotifier",
    "ModelError",
    "ModelClient",
    "NotifyError",
    "Notifier",
    "OpenAICompatModelClient",
    "OssError",
    "ServerChanNotifier",
    "Storage",
    "TextModelClient",
    "VideoSource",
]
