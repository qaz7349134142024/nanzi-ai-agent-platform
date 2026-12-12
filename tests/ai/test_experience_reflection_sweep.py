"""反思扫描：候选筛选与限流。

批量任务最容易出事的两处：
1. 把失败回合也拿去做提炼——学到的「经验」是错的，还会被注入给别人；
2. 没有硬上限——每条候选都要一次 LLM 调用，上限缺失等于把成本交给数据量决定。
"""
from app.services.ai.experience_reflection_scheduler import select_candidates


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
