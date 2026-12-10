"""会话运行器：在后台线程里把帧喂给监测会话。"""

from __future__ import annotations

import threading

from llm_ipc_monitor.hub import FrameHub
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.session import MonitorSession

__all__ = ["SessionRunner"]


class SessionRunner:
    def __init__(self, hub: FrameHub, session: MonitorSession) -> None:
        self._hub = hub
        self._session = session
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def session(self) -> MonitorSession:
        return self._session

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._pump, name="session-runner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=5.0)

    def _pump(self) -> None:
        for frame in self._hub.subscribe():
            if self._stop.is_set():
                return
            try:
                self._session.tick(frame)
            except Exception as exc:  # noqa: BLE001
                # 单帧处理失败不能让线程退出——否则摄像头恢复后监测再也不会继续。
                LOG.emit("session", f"处理单帧时出错，已跳过：{exc}", level="error")
