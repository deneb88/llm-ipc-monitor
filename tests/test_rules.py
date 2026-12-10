"""006 规则判定做全（含置信度门槛）—— 验收测试。

对应任务验收标准：
1. 给定规则与检测结果，命中与否和置信度符合预期
2. 判定为纯函数、无 I/O，测试不依赖模型或摄像头
3. 规则 schema 拒绝非法输入并给出明确错误
4. 置信度来源是模型自报的 0–1 值，规则层不做加权合成
"""

from __future__ import annotations

import pytest

from llm_ipc_monitor.domain import Detection, ModelReply, Verdict
from llm_ipc_monitor.rules import DwellFilter, Rule, evaluate_object, evaluate_situation


def det(label: str, confidence: float, track_id: int) -> Detection:
    return Detection(label=label, confidence=confidence, box=(0.0, 0.0, 0.1, 0.1), track_id=track_id)


class Test规则Schema:
    def test_包含四个维度(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="a black cat")
        assert rule.dwell_seconds == 0.0
        assert rule.min_confidence == 0.5
        assert rule.cooldown_seconds == 300.0

    def test_拒绝区域字段(self) -> None:
        with pytest.raises(Exception) as excinfo:
            Rule(name="黑猫", kind="object", prompt="p", region=[0, 0, 1, 1])  # type: ignore[call-arg]
        assert "region" in str(excinfo.value)

    def test_拒绝时段字段(self) -> None:
        with pytest.raises(Exception) as excinfo:
            Rule(name="黑猫", kind="object", prompt="p", schedule="22:00-06:00")  # type: ignore[call-arg]
        assert "schedule" in str(excinfo.value)

    def test_拒绝非法置信度(self) -> None:
        with pytest.raises(Exception) as excinfo:
            Rule(name="黑猫", kind="object", prompt="p", min_confidence=1.5)
        assert "min_confidence" in str(excinfo.value)

    def test_拒绝负停留时长(self) -> None:
        with pytest.raises(Exception) as excinfo:
            Rule(name="黑猫", kind="object", prompt="p", dwell_seconds=-1.0)
        assert "dwell_seconds" in str(excinfo.value)

    def test_拒绝未知监测类型(self) -> None:
        with pytest.raises(Exception) as excinfo:
            Rule(name="黑猫", kind="unknown", prompt="p")  # type: ignore[arg-type]
        assert "kind" in str(excinfo.value)


class Test具象判定:
    def test_无检测结果时未命中(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="p")
        verdict = evaluate_object(rule, [])
        assert verdict.matched is False
        assert verdict.confidence == 0.0
        assert verdict.target_id is None

    def test_多目标取置信度最高者(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="p", min_confidence=0.5)
        verdict = evaluate_object(rule, [det("cat", 0.3, 1), det("cat", 0.9, 2), det("dog", 0.6, 3)])
        assert verdict.confidence == 0.9
        assert verdict.target_id == "cat#2"

    def test_置信度恰等于阈值算命中(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="p", min_confidence=0.7)
        assert evaluate_object(rule, [det("cat", 0.7, 1)]).matched is True

    def test_置信度略低于阈值不命中(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="p", min_confidence=0.7)
        assert evaluate_object(rule, [det("cat", 0.69, 1)]).matched is False

    def test_判定是纯函数不修改输入(self) -> None:
        rule = Rule(name="黑猫", kind="object", prompt="p")
        detections = [det("cat", 0.9, 1)]
        evaluate_object(rule, detections)
        assert detections == [det("cat", 0.9, 1)]


class Test语义判定:
    def test_置信度原样透传不做合成(self) -> None:
        rule = Rule(name="危险姿势", kind="situation", prompt="p", min_confidence=0.5)
        reply = ModelReply(matched=True, confidence=0.83, description="趴卧")
        verdict = evaluate_situation(rule, reply)
        assert verdict.confidence == 0.83

    def test_模型说不满足时不命中(self) -> None:
        rule = Rule(name="危险姿势", kind="situation", prompt="p", min_confidence=0.1)
        reply = ModelReply(matched=False, confidence=0.95, description="正常")
        assert evaluate_situation(rule, reply).matched is False

    def test_置信度低于阈值时不命中(self) -> None:
        rule = Rule(name="危险姿势", kind="situation", prompt="p", min_confidence=0.9)
        reply = ModelReply(matched=True, confidence=0.5, description="疑似")
        assert evaluate_situation(rule, reply).matched is False

    def test_目标标识为规则名(self) -> None:
        rule = Rule(name="危险姿势", kind="situation", prompt="p")
        reply = ModelReply(matched=True, confidence=0.9, description="趴卧")
        assert evaluate_situation(rule, reply).target_id == "危险姿势"


class Test停留时长:
    def test_停留为零时立即命中(self) -> None:
        dwell = DwellFilter(0.0)
        verdict = Verdict(matched=True, confidence=0.9, description="cat", target_id="cat#1")
        assert dwell.apply(verdict, 0.0).matched is True

    def test_未停留满时长前不命中(self) -> None:
        dwell = DwellFilter(5.0)
        verdict = Verdict(matched=True, confidence=0.9, description="cat", target_id="cat#1")
        for timestamp in (0.0, 1.0, 4.9):
            assert dwell.apply(verdict, timestamp).matched is False

    def test_停留满时长后命中(self) -> None:
        dwell = DwellFilter(5.0)
        verdict = Verdict(matched=True, confidence=0.9, description="cat", target_id="cat#1")
        dwell.apply(verdict, 0.0)
        assert dwell.apply(verdict, 5.0).matched is True

    def test_目标消失后重新计时(self) -> None:
        dwell = DwellFilter(5.0)
        hit = Verdict(matched=True, confidence=0.9, description="cat", target_id="cat#1")
        gone = Verdict(matched=False, confidence=0.0, description="无", target_id="cat#1")
        dwell.apply(hit, 0.0)
        dwell.apply(gone, 1.0)
        assert dwell.apply(hit, 2.0).matched is False
        assert dwell.apply(hit, 7.0).matched is True

    def test_未命中时保留目标标识(self) -> None:
        dwell = DwellFilter(5.0)
        verdict = Verdict(matched=True, confidence=0.9, description="cat", target_id="cat#1")
        result = dwell.apply(verdict, 0.0)
        assert result.matched is False
        assert result.target_id == "cat#1"

    def test_多个目标各自独立计时(self) -> None:
        dwell = DwellFilter(5.0)
        first = Verdict(matched=True, confidence=0.9, description="cat", target_id="cat#1")
        second = Verdict(matched=True, confidence=0.9, description="cat", target_id="cat#2")
        dwell.apply(first, 0.0)
        dwell.apply(second, 3.0)
        assert dwell.apply(first, 5.0).matched is True
        assert dwell.apply(second, 5.0).matched is False
