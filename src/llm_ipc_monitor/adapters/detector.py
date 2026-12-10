"""本地开放词表检测器。

用 YOLO-World 做开放词表检测：把规则里的查询描述直接当类别喂给模型。
检测与跟踪都在本机执行，不经过任何外部服务。

权重路径是配置项；``ultralytics`` 属于可选依赖组，未安装时构造会明确报错。
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any

import cv2
import numpy as np

from llm_ipc_monitor.domain import Box, Detection, Frame
from llm_ipc_monitor.logbus import LOG

__all__ = ["DetectorUnavailable", "YoloWorldDetector"]


class DetectorUnavailable(RuntimeError):
    """检测器不可用：缺依赖或缺权重。"""


def _iou(a: Box, b: Box) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


class YoloWorldDetector:
    """开放词表检测 + 简单 IoU 跟踪（给事件语义提供稳定的目标标识）。"""

    def __init__(
        self,
        model: Any,
        conf: float = 0.05,
        iou_threshold: float = 0.3,
        imgsz: int = 640,
    ) -> None:
        self._model = model
        self._conf = conf
        self._iou_threshold = iou_threshold
        self._imgsz = imgsz
        self._current_query: str | None = None
        self._tracks: list[tuple[int, Box]] = []
        self._next_id = 1

    @classmethod
    def from_weights(
        cls,
        weights: str,
        device: str = "cpu",
        conf: float = 0.05,
        imgsz: int = 640,
    ) -> YoloWorldDetector:
        try:
            from ultralytics import YOLOWorld  # type: ignore[attr-defined]
        except ImportError as exc:
            raise DetectorUnavailable(
                "未安装 ultralytics；请执行 `uv sync --group detector`"
            ) from exc
        try:
            model = YOLOWorld(weights)
        except Exception as exc:
            raise DetectorUnavailable(f"检测器权重加载失败：{weights}") from exc
        model.to(device)
        return cls(model, conf=conf, imgsz=imgsz)

    def detect(self, frame: Frame, query: str) -> Sequence[Detection]:
        image = cv2.imdecode(np.frombuffer(frame.data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return []
        height, width = image.shape[:2]

        if query != self._current_query:
            self._model.set_classes([query])
            self._current_query = query
            LOG.emit("detector", f"类别嵌入已更新：{query}", query=query)
        started = time.perf_counter()
        results = self._model.predict(
            image, conf=self._conf, imgsz=self._imgsz, verbose=False
        )
        elapsed_ms = (time.perf_counter() - started) * 1000

        boxes: list[tuple[str, float, Box]] = []
        for result in results:
            names = getattr(result, "names", {})
            for box in getattr(result, "boxes", []):
                x1, y1, x2, y2 = (float(value) for value in box.xyxy[0].tolist())
                label = str(names.get(int(box.cls[0]), query))
                confidence = float(box.conf[0])
                boxes.append(
                    (
                        label,
                        confidence,
                        (
                            min(1.0, max(0.0, x1 / width)),
                            min(1.0, max(0.0, y1 / height)),
                            min(1.0, max(0.0, x2 / width)),
                            min(1.0, max(0.0, y2 / height)),
                        ),
                    )
                )

        detections = [
            Detection(label=label, confidence=confidence, box=box, track_id=self._assign(box))
            for label, confidence, box in boxes
        ]
        LOG.emit(
            "detector",
            f"检测 {query!r} → {len(detections)} 个目标，{elapsed_ms:.0f} ms",
            query=query,
            hits=len(detections),
            ms=round(elapsed_ms, 1),
            top=round(max((item.confidence for item in detections), default=0.0), 2),
        )
        return detections

    def _assign(self, box: Box) -> int:
        best_id: int | None = None
        best_iou = 0.0
        for track_id, previous in self._tracks:
            score = _iou(box, previous)
            if score > best_iou:
                best_iou = score
                best_id = track_id
        if best_id is not None and best_iou >= self._iou_threshold:
            self._tracks = [
                (track_id, box if track_id == best_id else previous)
                for track_id, previous in self._tracks
            ]
            return best_id
        track_id = self._next_id
        self._next_id += 1
        self._tracks.append((track_id, box))
        return track_id
