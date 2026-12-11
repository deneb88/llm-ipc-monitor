"""MJPEG 连接的订阅者与线程必须随客户端断开而释放。

实测泄漏：连 5 次 /video.mjpg 再断开，进程线程数 52 → 58 且不回落。
每个客户端断开后，泵线程仍挂在 hub.subscribe() 上收帧，
死订阅者队列也不会被移除。
"""

from __future__ import annotations

import threading
import time

from llm_ipc_monitor.adapters import FakeVideoSource
from llm_ipc_monitor.domain import Frame
from llm_ipc_monitor.hub import FrameHub


def frames(n: int = 50) -> list[Frame]:
    return [Frame(data=b"jpeg", timestamp=float(i)) for i in range(n)]


class Test订阅可主动结束:
    def test_stop_置位后订阅退出(self) -> None:
        hub = FrameHub(FakeVideoSource(frames()))
        hub.start()
        stop = threading.Event()
        received: list[Frame] = []
        try:
            for frame in hub.subscribe(stop):
                received.append(frame)
                if len(received) >= 2:
                    stop.set()
            assert len(received) >= 2
        finally:
            hub.stop()

    def test_停止后订阅者被移除(self) -> None:
        hub = FrameHub(FakeVideoSource(frames()))
        hub.start()
        stop = threading.Event()
        try:
            stream = hub.subscribe(stop)
            next(stream)
            stop.set()
            try:
                next(stream)
            except StopIteration:
                pass
            time.sleep(0.1)
            assert hub._subscribers == [], f"残留订阅者 {len(hub._subscribers)} 个"
        finally:
            hub.stop()

    def test_不传_stop_时行为不变(self) -> None:
        hub = FrameHub(FakeVideoSource(frames()))
        hub.start()
        try:
            stream = hub.subscribe()
            assert next(stream).data == b"jpeg"
        finally:
            hub.stop()


class Test泵线程可退出:
    def test_断开后泵线程自行结束(self) -> None:
        """模拟浏览器断开：置位 stop，泵线程应在一次超时周期内退出。"""
        hub = FrameHub(FakeVideoSource(frames()))
        hub.start()
        stop = threading.Event()
        finished = threading.Event()

        def pump() -> None:
            try:
                for _frame in hub.subscribe(stop):
                    if stop.is_set():
                        return
            finally:
                finished.set()

        thread = threading.Thread(target=pump, daemon=True)
        thread.start()
        try:
            time.sleep(0.2)
            stop.set()
            assert finished.wait(timeout=2.0), "泵线程没有在 stop 置位后退出"
            time.sleep(0.1)
            assert hub._subscribers == []
        finally:
            hub.stop()

    def test_多次连接不累积订阅者(self) -> None:
        hub = FrameHub(FakeVideoSource(frames()))
        hub.start()
        try:
            for _ in range(5):
                stop = threading.Event()
                stream = hub.subscribe(stop)
                next(stream)
                stop.set()
                try:
                    next(stream)
                except StopIteration:
                    pass
            time.sleep(0.1)
            assert hub._subscribers == []
        finally:
            hub.stop()