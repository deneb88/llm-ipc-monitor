"""适配器：外部依赖的隔离层。"""

from __future__ import annotations

from llm_ipc_monitor.adapters.fakes import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
    FakeVideoSource,
)
from llm_ipc_monitor.adapters.imagehost import (
    HttpPutImageHost,
    ImageHost,
    ImageHostError,
    ImageNotifier,
)
from llm_ipc_monitor.adapters.model import ModelError, OpenAICompatModelClient
from llm_ipc_monitor.adapters.oss import AliyunOssImageHost, OssError
from llm_ipc_monitor.adapters.protocols import (
    Detector,
    ModelClient,
    Notifier,
    Storage,
    TextModelClient,
    VideoSource,
)
from llm_ipc_monitor.adapters.serverchan import NotifyError, ServerChanNotifier
from llm_ipc_monitor.adapters.storage import FileStorage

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
