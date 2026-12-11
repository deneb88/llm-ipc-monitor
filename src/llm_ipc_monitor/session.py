"""监测会话：把视频源、判定、事件、通知、存储串成一条链路。"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import replace

from llm_ipc_monitor.adapters import Detector, ModelClient, Notifier, Storage, VideoSource
from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.domain import Alert, AlertCategory, Detection, Event, Frame
from llm_ipc_monitor.events import EventGenerator
from llm_ipc_monitor.faults import FaultKind, FaultReporter
from llm_ipc_monitor.logbus import LOG
from llm_ipc_monitor.notify_text import NotifyTemplates
from llm_ipc_monitor.rules import DwellFilter, Rule, evaluate_object, evaluate_situation
from llm_ipc_monitor.stats import HitSnapshot, HitStats

__all__ = ["MonitorSession"]


class MonitorSession:
    def __init__(
        self,
        *,
        rule: Rule,
        video: VideoSource,
        detector: Detector,
        model: ModelClient,
        notifier: Notifier,
        storage: Storage,
        duration_seconds: float | None = None,
        started_at: float = 0.0,
        reappear_seconds: float = 10.0,
        poll_interval_seconds: float = 0.0,
        fault_notify_kinds: Sequence[str] | None = None,
        templates: NotifyTemplates | None = None,
        reviewer: ModelClient | None = None,
        review_min_confidence: float = 0.0,
        review_on_failure: str = "reject",
        box_sink: Callable[[Sequence[Detection]], None] | None = None,
    ) -> None:
        self._rule = rule
        self._video = video
        self._detector = detector
        self._model = model
        self._notifier = notifier
        self._storage = storage
        self._duration = duration_seconds
        self._started_at = started_at
        self._box_sink = box_sink
        self._dwell = DwellFilter(rule.dwell_seconds)
        self._events = EventGenerator(
            rule.name,
            cooldown_seconds=rule.cooldown_seconds,
            reappear_seconds=reappear_seconds,
        )
        self._stats = HitStats(started_at)
        self._templates = templates or NotifyTemplates()
        self._faults = FaultReporter(
            notifier, notify_kinds=fault_notify_kinds, templates=self._templates
        )
        self._reviewer = reviewer
        self._review_min_confidence = review_min_confidence
        self._review_on_failure = review_on_failure
        self._poll_interval = poll_interval_seconds
        self._last_judge_at: float | None = None
        self._expired = False
        self._last_miss_log = float("-inf")

    def run(self) -> list[Event]:
        produced: list[Event] = []
        for frame in self._video.frames():
            if self.is_expired(frame.timestamp):
                self._expire(frame.timestamp)
                break
            event = self.tick(frame)
            if event is not None:
                produced.append(event)
        return produced

    def is_expired(self, now: float) -> bool:
        if self._duration is None:
            return False
        return now - self._started_at >= self._duration

    def stats(self, now: float) -> HitSnapshot:
        return self._stats.snapshot(now)

    def tick(self, frame: Frame) -> Event | None:
        if self.is_expired(frame.timestamp):
            self._expire(frame.timestamp)
            return None

        if not self._video.is_online:
            self._faults.report(FaultKind.VIDEO_OFFLINE, "摄像头不可达", frame.timestamp)
            return None
        self._faults.clear(FaultKind.VIDEO_OFFLINE)

        started = time.perf_counter()
        try:
            if self._rule.kind == "object":
                detections = self._detector.detect(frame, self._rule.prompt)
                if self._box_sink is not None:
                    self._box_sink(detections)
                verdict = evaluate_object(self._rule, detections)
            else:
                # 语义判断要调用视觉模型，代价远高于本地检测；按配置的轮询间隔
                # 节流，而不是"模型多快回就问多快"。
                if (
                    self._poll_interval > 0
                    and self._last_judge_at is not None
                    and frame.timestamp - self._last_judge_at < self._poll_interval
                ):
                    return None
                self._last_judge_at = frame.timestamp
                reply = self._model.judge([frame], self._rule.prompt)
                verdict = evaluate_situation(self._rule, reply)
        except ModelError as exc:
            LOG.emit("session", f"模型调用失败：{exc}", level="error")
            self._faults.report(FaultKind.MODEL_UNAVAILABLE, str(exc), frame.timestamp)
            return None
        self._faults.clear(FaultKind.MODEL_UNAVAILABLE)
        elapsed_ms = (time.perf_counter() - started) * 1000

        dwelled = self._dwell.apply(verdict, frame.timestamp)
        if verdict.matched and not dwelled.matched:
            LOG.emit(
                "session",
                f"目标已出现但停留未满 {self._rule.dwell_seconds}s，暂不命中",
                target=verdict.target_id,
            )
        verdict = dwelled
        if verdict.matched:
            self._stats.record(frame.timestamp)

        event = self._events.consider(verdict, frame)
        if event is None:
            if verdict.matched:
                LOG.emit(
                    "session",
                    "命中但被边沿/冷却规则抑制，不产生事件",
                    target=verdict.target_id,
                    confidence=round(verdict.confidence, 2),
                )
            elif frame.timestamp - self._last_miss_log >= 1.0:
                self._last_miss_log = frame.timestamp
                LOG.emit(
                    "session",
                    f"未命中（判定 {elapsed_ms:.0f} ms）",
                    confidence=round(verdict.confidence, 2),
                )
            return None

        if not self._review(event):
            return None

        event = self._with_boxes(event)
        self._storage_save(event)
        self._notify(event)
        LOG.emit(
            "session",
            f"事件成立并已通知：{event.rule_name} 置信度 {event.confidence:.2f}",
            level="warn",
            target=event.target_id,
            confidence=round(event.confidence, 2),
        )
        return event

    def _review(self, event: Event) -> bool:
        """二次复核：让另一个模型独立再判一次，两个都成立才放行。

        只在事件候选成立时调用（边沿触发 + 冷却已经把频率压到很低），
        所以不会每帧都打第二个模型。复核否决会消耗掉这次冷却窗口——
        否则目标一直在场时会把复核模型打成刷屏。
        """
        if self._reviewer is None or event.frame is None:
            return True
        try:
            reply = self._reviewer.judge([event.frame], self._rule.prompt)
        except ModelError as exc:
            LOG.emit("review", f"复核模型调用失败：{exc}", level="error")
            self._faults.report(
                FaultKind.MODEL_UNAVAILABLE, f"复核模型：{exc}", event.timestamp
            )
            return self._review_on_failure == "accept"

        confirmed = reply.matched and reply.confidence >= self._review_min_confidence
        LOG.emit(
            "review",
            f"{'通过' if confirmed else '否决'}："
            f"置信度 {reply.confidence:.2f}，{reply.description}",
            level="warn" if confirmed else "error",
            confidence=round(reply.confidence, 2),
            confirmed=confirmed,
        )
        return confirmed

    def _with_boxes(self, event: Event) -> Event:
        """语义判断没有检测框。若规则带 box_query，就在事件这一帧上补一次检测，
        让通知截图能框出主体。只在事件成立时跑一次，代价可忽略。"""
        if self._rule.kind != "situation" or not self._rule.box_query:
            return event
        if event.frame is None:
            return event
        try:
            found = self._detector.detect(event.frame, self._rule.box_query)
        except Exception as exc:  # noqa: BLE001
            LOG.emit("session", f"为语义事件补画检测框失败：{exc}", level="warn")
            return event
        if not found:
            return event
        LOG.emit(
            "session",
            f"语义事件补画 {len(found)} 个检测框（{self._rule.box_query}）",
            boxes=len(found),
        )
        return replace(event, boxes=tuple(item.box for item in found))

    def _storage_save(self, event: Event) -> None:
        """落盘失败不能中断监测——事件丢了是遗憾，监测停了是事故。"""
        try:
            self._storage.save(event)
        except OSError as exc:
            LOG.emit("session", f"事件落盘失败：{exc}", level="error")

    def _notify(self, event: Event) -> None:
        """通知失败不能中断监测。"""
        try:
            self._notifier.notify(event)
        except Exception as exc:  # noqa: BLE001
            LOG.emit("session", f"通知发送失败：{exc}", level="error")
            self._faults.report(FaultKind.NOTIFY_FAILED, str(exc), event.timestamp)

    def _expire(self, now: float) -> None:
        if self._expired:
            return
        self._expired = True
        templates = self._templates
        self._notifier.notify_alert(
            Alert(
                category=AlertCategory.LIFECYCLE,
                title=templates.render_stop_title(self._rule.name),
                body=templates.render_stop_body(self._duration),
            )
        )
