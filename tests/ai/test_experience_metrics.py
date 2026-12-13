"""经验效果看板：注入率、处理组/对照组对比、健康度、反思抽检不合格率。

对照组判定是按会话哈希确定性重算的，所以历史轮次无论何时发生都能正确归组；
测试用 monkeypatch 把 ratio 设为 1（全员对照）来验证归组逻辑，不依赖真实配置。
"""
import asyncio
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import app.services.ai.experience_metrics_service as metrics_svc
import app.services.ai.experience_service as experience_service
from app.services.ai.experience_metrics_service import _up_rate, get_experience_metrics, _verdict


class _Row:
    def __init__(self, conv, feedback, injected, status="approved", use_count=0.0,
                 updated_at=None, created_by="human"):
        self.conversation_id = conv
        self.feedback = feedback
        self.injected_experience_ids = injected
        self.status = status
        self.use_count = use_count
        self.updated_at = updated_at or datetime.now()
        self.created_by = created_by


@pytest.fixture
def ratio_one(monkeypatch):
    """把注入配置替换成 ratio=1：所有未注入轮次都归对照组。"""

    async def fake_config() -> dict:
        return {"enabled": True, "top_k": 3, "min_confidence": 0.6,
                "max_tokens": 800, "control_ratio": 1.0}

    # load_injection_config 在被测函数内局部导入，必须 patch 源模块
    monkeypatch.setattr(experience_service, "load_injection_config", fake_config)


@pytest.mark.parametrize(
    "ups,downs,expected",
    [(3, 1, 0.75), (0, 2, 0.0), (2, 0, 1.0)],
)
def test_up_rate(ups, downs, expected):
    rows = [_Row("c", "up", None) for _ in range(ups)] + [_Row("c", "down", None) for _ in range(downs)]
    assert _up_rate(rows) == expected


def test_up_rate_no_feedback_returns_none():
    """没数据时返回 None 而不是 0——「没样本」不能被画成 0%。"""
    assert _up_rate([_Row("c", None, None)]) is None
    assert _up_rate([]) is None


def test_verdict_branches():
    assert _verdict(0.8, 0.7) == "effective"      # ≥5pp
    assert _verdict(0.5, 0.5) == "no_effect_yet"
    assert _verdict(0.4, 0.7) == "worse"
    assert _verdict(None, 0.5) == "insufficient_data"
    assert _verdict(0.5, None) == "insufficient_data"


def test_metrics_end_to_end(monkeypatch, ratio_one):
    """注入率、两组 up 率、健康度、抽检不合格率一次算齐。"""
    tag = uuid.uuid4().hex[:6]
    now = datetime.now()
    history_rows = []
    # 实验组：注入 + 3 up 1 down
    for i, fb in enumerate(["up", "up", "up", "down"]):
        history_rows.append(_Row(f"conv-exp-{tag}", fb, ["exp-1"]))
    # 对照组：未注入 + 1 up 1 down（ratio=1 → 全员对照）
    for fb in ["up", "down"]:
        history_rows.append(_Row(f"conv-ctl-{tag}", fb, None))
    # 无反馈轮：既不算处理组也不算对照组的正反馈率
    history_rows.append(_Row(f"conv-ctl-{tag}", None, None))

    exp_rows = [
        _Row("c", "up", None, status="draft", created_by="system:auto"),
        _Row("c", "up", None, status="rejected", created_by="system:auto"),
        _Row("c", "up", None, status="approved", created_by="human"),
        _Row("c", "up", None, status="approved", created_by="human",
             use_count=3.0, updated_at=now - timedelta(days=120)),  # 过期
    ]

    class _FakeResult:
        def __init__(self, data):
            self._data = data

        def all(self):
            return self._data

    async def run():
        seq = {"n": 0}

        async def fake_execute(stmt):
            # 按调用顺序返回：第一次是历史轮次，第二次是经验全表
            seq["n"] += 1
            return _FakeResult(history_rows if seq["n"] == 1 else exp_rows)

        fake_db = SimpleNamespace(execute=fake_execute)
        result = await get_experience_metrics(
            fake_db, start=now - timedelta(hours=1), end=now + timedelta(minutes=1)
        )
        return result

    m = asyncio.run(run())

    assert m["injection"]["injection_rate"] == pytest.approx(4 / 7, abs=1e-3)
    assert m["effect"]["treatment_up_rate"] == 0.75
    assert m["effect"]["control_up_rate"] == 0.5
    assert m["effect"]["uplift"] == pytest.approx(0.25, abs=1e-3)
    assert m["effect"]["verdict"] == "effective"
    assert m["health"]["draft"] == 1 and m["health"]["rejected"] == 1
    assert m["health"]["stale"] == 1
    assert m["reflection_quality"]["auto_rejected"] == 1
    # draft 不计入已审：2 条自动经验中只有 rejected 已审，不合格率 1/1
    assert m["reflection_quality"]["reject_rate"] == 1.0


def test_metrics_without_control_ratio_reports_insufficient(monkeypatch, fake_cache=None):
    """默认 ratio=0 时对照组恒为空，结论必须是 insufficient_data 而不是拿 0 冒充。"""

    async def fake_config() -> dict:
        return {"enabled": True, "top_k": 3, "min_confidence": 0.6,
                "max_tokens": 800, "control_ratio": 0.0}

    # load_injection_config 在被测函数内局部导入，必须 patch 源模块
    monkeypatch.setattr(experience_service, "load_injection_config", fake_config)

    class _FakeResult:
        def __init__(self, data):
            self._data = data

        def all(self):
            return self._data

    now = datetime.now()
    history_rows = [_Row("conv-1", "up", ["exp-1"])]
    exp_rows: list = []

    async def fake_execute(stmt):
        fake_execute.calls = getattr(fake_execute, "calls", 0) + 1
        return _FakeResult(history_rows if fake_execute.calls == 1 else exp_rows)

    fake_db = SimpleNamespace(execute=fake_execute)
    m = asyncio.run(
        get_experience_metrics(fake_db, start=now - timedelta(hours=1), end=now)
    )
    assert m["effect"]["control_up_rate"] is None
    assert m["effect"]["verdict"] == "insufficient_data"
