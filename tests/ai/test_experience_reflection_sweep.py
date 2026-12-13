"""反思扫描：候选筛选与限流。

批量任务最容易出事的两处：
1. 把失败回合也拿去做提炼——学到的「经验」是错的，还会被注入给别人；
2. 没有硬上限——每条候选都要一次 LLM 调用，上限缺失等于把成本交给数据量决定。
"""
from app.services.ai.experience_reflection_scheduler import (
    IMPLICIT_SWEEP_LIMIT,
    select_candidates,
    select_implicit_candidates,
)


def test_only_success_with_feedback_is_selected():
    rows = [
        ("t1", "success", "up"),
        ("t2", "failed", "down"),  # 失败不提炼
        ("t3", "success", None),  # 无反馈不提炼
        ("t4", "success", "down"),
    ]
    assert select_candidates(rows, limit=10) == ["t1", "t4"]


def test_candidates_are_deduplicated_in_order():
    rows = [
        ("t1", "success", "up"),
        ("t1", "success", "up"),
        ("t2", "success", "down"),
    ]
    assert select_candidates(rows, limit=10) == ["t1", "t2"]


def test_limit_is_enforced():
    rows = [(f"t{i}", "success", "up") for i in range(20)]
    assert len(select_candidates(rows, limit=5)) == 5


def test_zero_limit_returns_nothing():
    rows = [("t1", "success", "up")]
    assert select_candidates(rows, limit=0) == []


def test_malformed_rows_do_not_break_selection():
    rows = [
        ("", "success", "up"),
        ("t9", "", "up"),
        ("t10", "success"),
    ]
    # 空 trace_id、空状态、缺反馈列都应被跳过，而不是抛异常
    assert select_candidates(rows, limit=10) == []


def test_status_match_is_case_insensitive():
    assert select_candidates([("t1", "SUCCESS", "up")], limit=1) == ["t1"]


def test_implicit_candidates_pick_success_without_feedback():
    rows = [
        ("t1", "success", None),
        ("t2", "success", None),
    ]
    assert select_implicit_candidates(rows, limit=10) == ["t1", "t2"]


def test_implicit_candidates_reject_feedback_and_failure():
    rows = [
        ("t1", "success", "up"),  # 有反馈属于显式候选，不进隐式池
        ("t2", "failed", None),  # 失败不提炼
        ("t3", "success", None),
    ]
    assert select_implicit_candidates(rows, limit=10) == ["t3"]


def test_implicit_candidates_reject_truthy_feedback_values():
    # feedback 列在库里可能是空串而不是 NULL：空串视为无反馈，非空视为有反馈
    rows = [
        ("t1", "success", ""),
        ("t2", "success", "down"),
        ("t3", "success", None),
    ]
    assert select_implicit_candidates(rows, limit=10) == ["t1", "t3"]


def test_implicit_candidates_deduplicated_in_order():
    rows = [
        ("t1", "success", None),
        ("t1", "success", None),
        ("t2", "success", None),
    ]
    assert select_implicit_candidates(rows, limit=10) == ["t1", "t2"]


def test_implicit_candidates_limit_is_enforced():
    rows = [(f"t{i}", "success", None) for i in range(20)]
    assert len(select_implicit_candidates(rows, limit=IMPLICIT_SWEEP_LIMIT)) == IMPLICIT_SWEEP_LIMIT


def test_implicit_candidates_zero_limit_returns_nothing():
    rows = [("t1", "success", None)]
    assert select_implicit_candidates(rows, limit=0) == []


def test_implicit_candidates_malformed_rows_do_not_break_selection():
    rows = [
        ("", "success", None),
        ("t9", "", None),
        ("t10", "success"),
    ]
    assert select_implicit_candidates(rows, limit=10) == []
