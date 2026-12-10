"""011 自然语言转规则、拒答与单任务约束 —— 验收测试。

对应任务验收标准：
1. 一句自然语言能生成规则并直接启用，不要求试跑，也不单独展示规则内容供确认
2. 表达不了的需求被明确拒绝，说明原因并列出最接近的可选方案，且不创建任何规则
3. 已有任务在跑时再创建任务会被拒绝或要求先停止
4. 监测类型由使用者用开关显式选择，系统不做自动分支路由
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from llm_ipc_monitor.adapters.model import ModelError
from llm_ipc_monitor.nl import RuleDrafter
from llm_ipc_monitor.rules import Rule
from llm_ipc_monitor.tasks import Task, TaskState, TaskStore


class ScriptedClient:
    def __init__(self, reply: str) -> None:
        self._reply = reply
        self.system: str = ""
        self.user: str = ""

    def complete(self, system: str, user: str) -> str:
        self.system = system
        self.user = user
        return self._reply


def supported(**rule: object) -> str:
    payload = {
        "name": "黑猫",
        "prompt": "a black cat",
        "min_confidence": 0.5,
        "dwell_seconds": 0.0,
        "cooldown_seconds": 300.0,
    }
    payload.update(rule)
    return json.dumps({"supported": True, "rule": payload}, ensure_ascii=False)


def rejected(reason: str = "需要区域划定，一期不支持", alternatives: object = None) -> str:
    return json.dumps(
        {
            "supported": False,
            "reason": reason,
            "alternatives": alternatives
            if alternatives is not None
            else ["监测整幅画面里是否有猫", "监测门是否开着"],
        },
        ensure_ascii=False,
    )


class Test生成规则:
    def test_一句自然语言生成规则(self) -> None:
        drafter = RuleDrafter(ScriptedClient(supported()), kind="object")
        draft = drafter.draft("监测一只黑色的猫")
        assert draft.supported
        assert draft.rule is not None
        assert draft.rule.prompt == "a black cat"

    def test_规则包含四个维度(self) -> None:
        drafter = RuleDrafter(ScriptedClient(supported(dwell_seconds=5.0)), kind="object")
        rule = drafter.draft("猫停留 5 秒才提醒")
        assert rule is not None
        assert rule.rule is not None
        assert rule.rule.dwell_seconds == 5.0
        assert rule.rule.min_confidence == 0.5
        assert rule.rule.cooldown_seconds == 300.0

    def test_监测类型来自开关而非自动路由(self) -> None:
        object_drafter = RuleDrafter(ScriptedClient(supported()), kind="object")
        situation_drafter = RuleDrafter(ScriptedClient(supported()), kind="situation")
        object_rule = object_drafter.draft("监测一只黑色的猫")
        situation_rule = situation_drafter.draft("监测一只黑色的猫")
        assert object_rule.rule is not None
        assert situation_rule.rule is not None
        assert object_rule.rule.kind == "object"
        assert situation_rule.rule.kind == "situation"

    def test_模型不得自行指定监测类型(self) -> None:
        drafter = RuleDrafter(ScriptedClient(supported(kind="situation")), kind="object")
        with pytest.raises(ModelError):
            drafter.draft("监测一只黑色的猫")

    def test_提示词说明不支持区域与时段(self) -> None:
        client = ScriptedClient(supported())
        RuleDrafter(client, kind="object").draft("监测门口的猫")
        assert "区域" in client.system
        assert "时段" in client.system

    def test_解析被代码块包裹的_json(self) -> None:
        client = ScriptedClient(f"```json\n{supported()}\n```")
        draft = RuleDrafter(client, kind="object").draft("监测黑猫")
        assert draft.supported


class Test拒答:
    def test_表达不了时拒答且不创建规则(self) -> None:
        drafter = RuleDrafter(ScriptedClient(rejected()), kind="object")
        draft = drafter.draft("只监测画面左上角那一块")
        assert draft.rule is None
        assert draft.supported is False

    def test_拒答说明原因(self) -> None:
        drafter = RuleDrafter(ScriptedClient(rejected()), kind="object")
        draft = drafter.draft("只监测画面左上角那一块")
        assert draft.rejection_reason == "需要区域划定，一期不支持"

    def test_拒答给出最接近方案(self) -> None:
        drafter = RuleDrafter(ScriptedClient(rejected()), kind="object")
        draft = drafter.draft("只监测画面左上角那一块")
        assert len(draft.alternatives) == 2

    def test_拒答缺少原因时视为模型故障(self) -> None:
        payload = json.dumps({"supported": False, "alternatives": []}, ensure_ascii=False)
        drafter = RuleDrafter(ScriptedClient(payload), kind="object")
        with pytest.raises(ModelError):
            drafter.draft("随便什么")

    def test_拒答缺少方案列表时不崩溃(self) -> None:
        payload = json.dumps(
            {"supported": False, "reason": "做不到"}, ensure_ascii=False
        )
        draft = RuleDrafter(ScriptedClient(payload), kind="object").draft("随便什么")
        assert draft.rule is None
        assert draft.alternatives == []

    def test_模型编造非法规则时报错而非放行(self) -> None:
        drafter = RuleDrafter(
            ScriptedClient(supported(min_confidence=3.0)), kind="object"
        )
        with pytest.raises(ModelError):
            drafter.draft("监测黑猫")

    def test_模型输出无法解析时报错(self) -> None:
        drafter = RuleDrafter(ScriptedClient("我不知道"), kind="object")
        with pytest.raises(ModelError):
            drafter.draft("监测黑猫")


class Test单任务约束:
    def _store(self, tmp_path: Path) -> TaskStore:
        return TaskStore(tmp_path / "tasks.json")

    def _task(self, state: TaskState) -> Task:
        return Task(
            id="t1",
            rule=Rule(name="黑猫", kind="object", prompt="p"),
            duration_seconds=3600.0,
            started_at=0.0,
            state=state,
        )

    def test_没有运行中任务时可以创建(self, tmp_path: Path) -> None:
        assert self._store(tmp_path).can_start() is True

    def test_已有运行中任务时不能创建(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(self._task(TaskState.RUNNING))
        assert store.can_start() is False

    def test_任务停止后可以再创建(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(self._task(TaskState.RUNNING))
        store.upsert(self._task(TaskState.STOPPED))
        assert store.can_start() is True

    def test_未恢复任务不阻塞创建(self, tmp_path: Path) -> None:
        store = self._store(tmp_path)
        store.upsert(self._task(TaskState.UNRECOVERED))
        assert store.can_start() is True
