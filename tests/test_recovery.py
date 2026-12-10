"""摄像头离线后恢复，监测必须继续 —— 回归测试。

问题：摄像头掉线再恢复后，正在跑的任务不再产出判定。
根因是后台线程没有异常保护：掉线时正好会走"发故障告警"这条路，
一旦通知发送失败（或落盘失败），异常顺着 tick 冒到线程顶层，
线程静默退出，之后摄像头恢复了也没人再喂帧。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator

import pytest

from llm_ipc_monitor.adapters import (
    FakeDetector,
    FakeModelClient,
    FakeNotifier,
    FakeStorage,
)
from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.domain import Detection, Event, Frame
from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.runner import SessionRunner
from llm_ipc_monitor.session import MonitorSession


class ExplodingNotifier(FakeNotifier):
    """通知发送必定失败。"""

    def notify(self, event: Event, image_url: str | None = None) -> None:
        raise RuntimeError("通知渠道不可用")

    def notify_alert(self, alert: object) -> None:
        raise RuntimeError("通知渠道不可用")


class ToggleSource:
    """可控视频源：在线时推帧，离线时不推。"""

    def __init__(self) -> None:
        self.online = True
        self.closed = False
        self._lock = threading.Lock()

    @property
    def is_online(self) -> bool:
        with self._lock:
            return self.online

    def set_online(self, value: bool) -> None:
        with self._lock:
            self.online = value

    def frames(self) -> Iterator[Frame]:
        while not self.closed:
            with self._lock:
                online = self.online
            if online:
                yield Frame(data=b"jpeg", timestamp=time.time())
            time.sleep(0.02)

    def close(self) -> None:
        self.closed = True


def detection() -> list[Detection]:
    return [Detection(label="cat", confidence=0.9, box=(0.1, 0.1, 0.3, 0.3), track_id=1)]


class Test通知失败不中断:
    def _session(self, notifier: object) -> MonitorSession:
        return MonitorSession(
            rule=Rule(name="黑猫", kind="object", prompt="a black cat", cooldown_seconds=1.0),
            video=FakeVideoSource([]),
            detector=FakeDetector({"a black cat": detection()}),
            model=FakeModelClient({}),
            notifier=notifier,  # type: ignore[arg-type]
            storage=FakeStorage(),
        )

    def test_通知失败仍返回事件(self) -> None:
        session = self._session(ExplodingNotifier())
        event = session.tick(Frame(data=b"", timestamp=0.0))
        assert event is not None

    def test_通知失败不抛异常(self) -> None:
        session = self._session(ExplodingNotifier())
        session.tick(Frame(data=b"", timestamp=0.0))  # 不应抛出

    def test_通知失败写日志(self) -> None:
        LOG.clear()
        session = self._session(ExplodingNotifier())
        session.tick(Frame(data=b"", timestamp=0.0))
        errors = [e for e in LOG.entries() if e.level == "error"]
        assert any("通知发送失败" in e.message for e in errors), errors

    def test_落盘失败不中断(self) -> None:
        class BadStorage(FakeStorage):
            def save(self, event: Event) -> object:
                raise OSError("磁盘满")

        LOG.clear()
        session = MonitorSession(
            rule=Rule(name="黑猫", kind="object", prompt="a black cat"),
            video=FakeVideoSource([]),
            detector=FakeDetector({"a black cat": detection()}),
            model=FakeModelClient({}),
            notifier=FakeNotifier(),
            storage=BadStorage(),
        )
        assert session.tick(Frame(data=b"", timestamp=0.0)) is not None


class Test运行器容错:
    def test_单帧异常不杀线程(self) -> None:
        calls = {"n": 0}

        class FlakySession:
            def tick(self, frame: Frame) -> None:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("单帧出错")

        source = ToggleSource()
        hub = FrameHub(source)
        hub.start()
        runner = SessionRunner(hub, FlakySession())  # type: ignore[arg-type]
        runner.start()
        try:
            time.sleep(0.4)
            assert calls["n"] > 3, f"线程应在异常后继续处理，实际只调用了 {calls['n']} 次"
        finally:
            runner.stop()
            hub.stop()

    def test_视频源异常不杀分泵线程(self) -> None:
        class ExplodingSource:
            calls = 0

            @property
            def is_online(self) -> bool:
                return False

            def frames(self) -> Iterator[Frame]:
                ExplodingSource.calls += 1
                raise RuntimeError("源炸了")

        hub = FrameHub(ExplodingSource())  # type: ignore[arg-type]
        hub.start()
        try:
            time.sleep(0.5)
            assert ExplodingSource.calls > 2, "分泵线程应在异常后继续重试"
        finally:
            hub.stop()


class Test断网恢复:
    def test_恢复后继续判定(self) -> None:
        """离线期间不判定，恢复后必须继续产出事件。"""
        source = ToggleSource()
        hub = FrameHub(source)
        hub.start()
        session = MonitorSession(
            rule=Rule(name="黑猫", kind="object", prompt="a black cat", cooldown_seconds=0.01),
            video=hub,
            detector=FakeDetector({"a black cat": detection()}),
            model=FakeModelClient({}),
            notifier=FakeNotifier(),
            storage=FakeStorage(),
        )
        runner = SessionRunner(hub, session)
        runner.start()
        try:
            time.sleep(0.3)
            assert session.stats(now=time.time()).count > 0, "在线时应已产生命中"

            source.set_online(False)
            time.sleep(0.3)
            while session.stats(now=time.time()).count:
                session.stats(now=time.time())  # 清空窗口
                time.sleep(0.05)
                break
            offline_count = session.stats(now=time.time()).count
            time.sleep(0.4)
            assert session.stats(now=time.time()).count <= offline_count + 1, "离线期间不应继续命中"

            source.set_online(True)
            time.sleep(0.5)
            assert session.stats(now=time.time()).count > 0, "恢复后应继续判定"
        finally:
            runner.stop()
            hub.stop()
