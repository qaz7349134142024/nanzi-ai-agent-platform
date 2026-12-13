"""用户记忆 2.0 服务层测试（P2-T1/T2/T3）。

覆盖纯函数层：抽取输出解析、时效衰减、注入排序与预算、格式化；以及
upsert 的参数校验分支（拒绝路径不触 DB）。DB 全路径由真库 E2E 与 CI 覆盖。
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.services.ai.user_memory_service import (
    compute_freshness_factor,
    format_memory_profile_block,
    parse_extracted_facts,
    rank_memories,
)

NOW = datetime(2026, 12, 13, 12, 0, 0)


def _row(**kw):
    base = dict(id=1, confidence=0.7, updated_at=NOW, subject="主体", content="内容内容内容内容")
    base.update(kw)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------------- #
# 抽取输出解析
# --------------------------------------------------------------------------- #

def test_parse_bare_array():
    raw = '[{"subject": "报销口径", "fact_type": "constraint", "content": "差旅报销走财务平台"}]'
    facts = parse_extracted_facts(raw)
    assert len(facts) == 1
    assert facts[0]["subject"] == "报销口径"
    assert facts[0]["fact_type"] == "constraint"


def test_parse_object_wrapper():
    raw = '{"user_facts": [{"subject": "常驻地", "content": "工作地在株洲"}]}'
    facts = parse_extracted_facts(raw)
    assert len(facts) == 1
    assert facts[0]["fact_type"] == "preference"


def test_parse_coerces_unknown_fact_type():
    facts = parse_extracted_facts('[{"subject": "某主体", "fact_type": "weird", "content": "内容内容内容内容"}]')
    assert facts and facts[0]["fact_type"] == "preference"


def test_parse_drops_invalid_items():
    raw = (
        '[{"subject": "短", "content": "内容内容内容内容"},'
        ' {"subject": "正常主体", "content": "内容内容内容内容"},'
        ' {"subject": "重复主体", "content": "内容内容内容内容"},'
        ' {"subject": "重复主体", "content": "另一段内容内容"},'
        ' {"subject": "短内容主体", "content": "太短"},'
        ' {"content": "缺 subject 的内容内容"}]'
    )
    facts = parse_extracted_facts(raw)
    subjects = [f["subject"] for f in facts]
    assert subjects == ["正常主体", "重复主体"]


def test_parse_caps_at_max_items():
    raw = "[" + ",".join(
        f'{{"subject": "主体{i:02d}", "content": "内容内容内容内容"}}' for i in range(5)
    ) + "]"
    assert len(parse_extracted_facts(raw, max_items=3)) == 3


def test_parse_garbage_returns_empty():
    assert parse_extracted_facts("这不是 JSON") == []
    assert parse_extracted_facts("") == []


# --------------------------------------------------------------------------- #
# 时效衰减
# --------------------------------------------------------------------------- #

def test_freshness_full_when_just_updated():
    assert compute_freshness_factor(NOW, NOW) > 0.99


def test_freshness_halves_after_half_life():
    factor = compute_freshness_factor(NOW - timedelta(days=30), NOW)
    assert abs(factor - 0.5) < 0.01


def test_freshness_none_defaults_to_half():
    assert compute_freshness_factor(None, NOW) == 0.5


# --------------------------------------------------------------------------- #
# 注入排序与预算
# --------------------------------------------------------------------------- #

def test_rank_orders_by_confidence_times_freshness():
    old_high = _row(id=1, confidence=0.9, updated_at=NOW - timedelta(days=60))
    fresh_mid = _row(id=2, confidence=0.7, updated_at=NOW)
    selected = rank_memories(
        [old_high, fresh_mid],
        now=NOW, limit=5, max_chars=2000, min_confidence=0.35,
    )
    assert selected[0].id == 2  # 0.9x0.25=0.225 输给 0.7x1.0=0.7


def test_rank_excludes_below_effective_min_confidence():
    stale_low = _row(id=1, confidence=0.5, updated_at=NOW - timedelta(days=90))
    selected = rank_memories(
        [stale_low],
        now=NOW, limit=5, max_chars=2000, min_confidence=0.35,
    )
    assert selected == []  # 0.5x0.125=0.0625 低于门槛，不注入


def test_rank_respects_limit_and_char_budget():
    rows = [_row(id=i, content="内容" * 40) for i in range(4)]
    selected_limit = rank_memories(rows, now=NOW, limit=2, max_chars=2000, min_confidence=0.1)
    assert len(selected_limit) == 2
    selected_budget = rank_memories(rows, now=NOW, limit=10, max_chars=170, min_confidence=0.1)
    assert len(selected_budget) == 2  # 每条约 164 字符，预算内装两条


def test_rank_query_boost_can_overturn_confidence():
    matcher = _row(id=1, confidence=0.7, content="上月销售额统计口径")
    other = _row(id=2, confidence=0.75, content="写周报的格式要求")
    selected = rank_memories(
        [matcher, other],
        query="上月销售额",
        now=NOW, limit=5, max_chars=2000, min_confidence=0.1,
    )
    assert selected[0].id == 1  # 0.7x(1+0.5x1.0)=1.05 > 0.75


def test_format_block_contains_header_and_bullets():
    text = format_memory_profile_block([_row(subject="常驻地", content="工作地在株洲")])
    assert "用户长期记忆" in text
    assert "常驻地：工作地在株洲" in text


# --------------------------------------------------------------------------- #
# upsert 参数校验（拒绝路径不触 DB）
# --------------------------------------------------------------------------- #

class _BoomSession:
    async def execute(self, *args, **kwargs):
        raise AssertionError("rejected path must not touch the session")

    async def commit(self):
        raise AssertionError("rejected path must not touch the session")


_CFG = {"inject_enabled": False, "extract_enabled": False, "max_inject": 6, "max_chars": 2000, "max_per_user": 200, "min_confidence": 0.35, "extract_max": 3, "extract_min_content_chars": 6}


def _run_upsert(**kw):
    """统一助手：显式传 config 绕开真库配置加载（拒绝路径本就不触 DB）。"""
    import asyncio

    from app.services.ai.user_memory_service import upsert_memory

    kwargs = {"user_id": "u1"}
    kwargs.update(kw)
    kwargs.setdefault("config", _CFG)
    return asyncio.run(upsert_memory(_BoomSession(), **kwargs))


def test_upsert_rejects_unknown_fact_type():
    result = _run_upsert(subject="某主体", content="内容内容内容内容", fact_type="weird")
    assert result == "rejected"


def test_upsert_rejects_short_subject():
    result = _run_upsert(subject="短", content="内容内容内容内容")
    assert result == "rejected"


def test_upsert_rejects_short_content():
    result = _run_upsert(subject="某主体", content="太短")
    default_min = 6
    assert result == "rejected"


def test_upsert_rejects_bad_source():
    result = _run_upsert(subject="某主体", content="内容内容内容内容", source="hacked")
    assert result == "rejected"


def test_upsert_rejects_empty_user():
    result = _run_upsert(user_id="", subject="某主体", content="内容内容内容内容")
    assert result == "rejected"


# --------------------------------------------------------------------------- #
# P2-T4：反馈因子与按反馈重排
# --------------------------------------------------------------------------- #

def test_feedback_factor_neutral_at_zero():
    from app.services.ai.user_memory_service import feedback_factor
    assert feedback_factor(0.0, 0.0) == 1.0


def test_feedback_factor_range():
    from app.services.ai.user_memory_service import feedback_factor
    assert feedback_factor(0.0, 10.0) > 0.5
    assert feedback_factor(10.0, 0.0) < 1.5
    assert feedback_factor(0.0, 3.0) < 1.0
    assert feedback_factor(3.0, 0.0) > 1.0


def test_rank_downweights_negative_feedback_memory():
    praised = _row(id=1, confidence=0.7, up_count=4.0, down_count=0.0)
    panned = _row(id=2, confidence=0.7, up_count=1.0, down_count=3.0)
    selected = rank_memories([panned, praised], now=NOW, limit=5, max_chars=2000, min_confidence=0.1)
    assert selected[0].id == 1


def test_rank_single_downvote_does_not_kill():
    """单次踩不误杀：拉普拉斯平滑让 1 踩的记忆（0.8 置信）仍能注入。"""
    panned_once = _row(id=1, confidence=0.8, up_count=0.0, down_count=1.0)
    selected = rank_memories([panned_once], now=NOW, limit=5, max_chars=2000, min_confidence=0.35)
    assert len(selected) == 1
