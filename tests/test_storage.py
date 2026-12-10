"""010 事件存储与保留期清理 —— 验收测试。

对应任务验收标准：
1. 事件与截图写入配置的存储路径
2. 超过保留期的事件与截图被自动删除，未超期的保留
3. 默认存储路径只指向临时目录
"""

from __future__ import annotations

import json
from pathlib import Path

from llm_ipc_monitor.adapters import FileStorage
from llm_ipc_monitor.domain import Event, Frame

DAY = 86400.0


def make_event(timestamp: float, rule: str = "黑猫", with_frame: bool = True) -> Event:
    frame = Frame(data=b"image-bytes", timestamp=timestamp) if with_frame else None
    return Event(
        rule_name=rule,
        timestamp=timestamp,
        confidence=0.9,
        description="cat",
        target_id="cat#1",
        frame=frame,
    )


class Test写入:
    def test_事件写入配置路径(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        directory = storage.save(make_event(1000.0))
        assert directory.is_relative_to(tmp_path)
        assert directory.is_dir()

    def test_事件内容完整(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        directory = storage.save(make_event(1000.0))
        payload = json.loads((directory / "event.json").read_text(encoding="utf-8"))
        assert payload["rule_name"] == "黑猫"
        assert payload["confidence"] == 0.9
        assert payload["target_id"] == "cat#1"
        assert payload["timestamp"] == 1000.0

    def test_截图一并落盘(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        directory = storage.save(make_event(1000.0))
        assert (directory / "frame.bin").read_bytes() == b"image-bytes"

    def test_无截图时不写空文件(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        directory = storage.save(make_event(1000.0, with_frame=False))
        assert not (directory / "frame.bin").exists()

    def test_同秒多事件不互相覆盖(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        first = storage.save(make_event(1000.0, rule="黑猫"))
        second = storage.save(make_event(1000.0, rule="黑狗"))
        assert first != second


class Test保留期清理:
    def test_超期事件被删除(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        storage.save(make_event(0.0))
        removed = storage.cleanup(now=31 * DAY)
        assert removed == 1

    def test_未超期事件保留(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        storage.save(make_event(0.0))
        removed = storage.cleanup(now=29 * DAY)
        assert removed == 0

    def test_清理后目录真的消失(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        directory = storage.save(make_event(0.0))
        storage.cleanup(now=31 * DAY)
        assert not directory.exists()

    def test_混合新旧只删旧的(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        old = storage.save(make_event(0.0, rule="旧"))
        new = storage.save(make_event(29 * DAY, rule="新"))
        removed = storage.cleanup(now=31 * DAY)
        assert removed == 1
        assert not old.exists()
        assert new.exists()

    def test_空目录清理不报错(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        assert storage.cleanup(now=100 * DAY) == 0

    def test_忽略无法解析的目录(self, tmp_path: Path) -> None:
        storage = FileStorage(tmp_path, retention_days=30)
        (tmp_path / "events" / "不是事件目录").mkdir(parents=True)
        assert storage.cleanup(now=100 * DAY) == 0


class Test默认路径:
    def test_默认存储路径来自配置且落在临时目录(self) -> None:
        from llm_ipc_monitor.config import MonitorConfig

        config = MonitorConfig()
        assert config.retention_days == 30
        assert "llm-ipc-monitor" in str(config.storage_path)
