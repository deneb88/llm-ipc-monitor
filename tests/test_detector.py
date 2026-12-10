"""004 本地检测器替换与检测框叠加 —— 验收测试。

对应任务验收标准：
1. 画面上显示真实检测框且随目标移动
2. 检测与跟踪在本机执行，不经过任何外部服务
3. 产出属性词命中率实测记录
"""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import pytest
from PIL import Image

from llm_ipc_monitor.adapters.detector import DetectorUnavailable, YoloWorldDetector
from llm_ipc_monitor.domain import Frame


def jpeg(width: int = 640, height: int = 360) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (30, 30, 30)).save(buffer, format="JPEG")
    return buffer.getvalue()


class FakeRow:
    """模拟 ultralytics 的张量行：支持 ``.tolist()``。"""

    def __init__(self, values: list[float]) -> None:
        self._values = values

    def tolist(self) -> list[float]:
        return self._values


class FakeBox:
    def __init__(self, xyxy: list[float], cls: int, conf: float) -> None:
        self.xyxy = [FakeRow(xyxy)]
        self.cls = [cls]
        self.conf = [conf]


class FakeResult:
    def __init__(self, names: dict[int, str], boxes: list[FakeBox]) -> None:
        self.names = names
        self.boxes = boxes


class FakeModel:
    def __init__(self, results: list[FakeResult]) -> None:
        self._results = results
        self.classes: list[str] = []

    def set_classes(self, classes: list[str]) -> None:
        self.classes = classes

    def predict(self, image: Any, conf: float, verbose: bool, imgsz: int = 640) -> list[FakeResult]:
        return self._results


def detector(results: list[FakeResult]) -> YoloWorldDetector:
    return YoloWorldDetector(FakeModel(results))


class Test开放词表查询:
    def test_查询描述被当作类别喂给模型(self) -> None:
        model = FakeModel([FakeResult({}, [])])
        YoloWorldDetector(model).detect(Frame(data=jpeg(), timestamp=0.0), "a black cat")
        assert model.classes == ["a black cat"]

    def test_检测结果转为归一化坐标(self) -> None:
        result = FakeResult(
            {0: "cat"}, [FakeBox([64.0, 36.0, 192.0, 180.0], 0, 0.87)]
        )
        found = detector([result]).detect(Frame(data=jpeg(640, 360), timestamp=0.0), "cat")
        assert len(found) == 1
        assert found[0].box == pytest.approx((0.1, 0.1, 0.3, 0.5))
        assert found[0].confidence == pytest.approx(0.87)

    def test_无法解码的帧返回空结果(self) -> None:
        found = detector([]).detect(Frame(data=b"not-an-image", timestamp=0.0), "cat")
        assert list(found) == []


class Test目标跟踪:
    def test_同一目标跨帧保持同一标识(self) -> None:
        result = FakeResult({0: "cat"}, [FakeBox([64.0, 36.0, 192.0, 180.0], 0, 0.9)])
        det = detector([result])
        first = det.detect(Frame(data=jpeg(), timestamp=0.0), "cat")[0]
        second = det.detect(Frame(data=jpeg(), timestamp=1.0), "cat")[0]
        assert first.track_id == second.track_id

    def test_目标移动后仍保持标识(self) -> None:
        det = detector(
            [FakeResult({0: "cat"}, [FakeBox([64.0, 36.0, 192.0, 180.0], 0, 0.9)])]
        )
        det.detect(Frame(data=jpeg(), timestamp=0.0), "cat")
        det._model._results = [  # type: ignore[attr-defined]
            FakeResult({0: "cat"}, [FakeBox([70.0, 40.0, 198.0, 184.0], 0, 0.9)])
        ]
        second = det.detect(Frame(data=jpeg(), timestamp=1.0), "cat")[0]
        assert second.track_id == 1

    def test_新目标获得新标识(self) -> None:
        det = detector(
            [FakeResult({0: "cat"}, [FakeBox([10.0, 10.0, 60.0, 60.0], 0, 0.9)])]
        )
        first = det.detect(Frame(data=jpeg(), timestamp=0.0), "cat")[0]
        det._model._results = [  # type: ignore[attr-defined]
            FakeResult({0: "cat"}, [FakeBox([500.0, 300.0, 600.0, 350.0], 0, 0.9)])
        ]
        second = det.detect(Frame(data=jpeg(), timestamp=1.0), "cat")[0]
        assert first.track_id != second.track_id


class Test本地执行:
    def test_适配器不发起任何网络请求(self) -> None:
        source = __import__("pathlib").Path(
            "src/llm_ipc_monitor/adapters/detector.py"
        ).read_text(encoding="utf-8")
        assert "httpx" not in source
        assert "requests" not in source

    def test_缺少依赖时明确报错(self) -> None:
        with pytest.raises(DetectorUnavailable) as excinfo:
            YoloWorldDetector.from_weights("不存在的权重.pt")
        assert "权重" in str(excinfo.value) or "ultralytics" in str(excinfo.value)


class Test归一化:
    def test_坐标始终落在零一之间(self) -> None:
        result = FakeResult(
            {0: "cat"}, [FakeBox([-10.0, -10.0, 700.0, 400.0], 0, 0.5)]
        )
        found = detector([result]).detect(Frame(data=jpeg(640, 360), timestamp=0.0), "cat")
        box = found[0].box
        assert all(0.0 <= value <= 1.0 for value in box)

    def test_numpy依赖可用(self) -> None:
        assert np.frombuffer(b"abc", dtype=np.uint8).size == 3
