"""点踩归因：从执行信号推断失败原因。

两条不能破的规则：
1. 推断不出就留空——补一个「答案不准」能让统计好看，但那是猜的，会盖过真正
   有信号的原因；
2. 只给一个标签——「又慢又不准又不全」等于什么都没说。
"""
from app.services.ai.failure_attribution import (
    MIN_ANSWER_CHARS,
    SLOW_THRESHOLD_MS,
    infer_failure_codes,
)


def test_tool_failure_wins_over_everything():
    timeline = [{"type": "tool_result", "status": "failed", "tool_name": "execute_sql_query"}]
    codes = infer_failure_codes(
        execution_time_ms=SLOW_THRESHOLD_MS * 2,
        answer_text="x" * 100,
        timeline=timeline,
    )
    assert codes == ["tool_failed"]


def test_interrupted_means_incomplete():
    assert infer_failure_codes(answer_text="x" * 100, interrupted=True) == ["incomplete"]


def test_short_answer_means_incomplete():
    assert infer_failure_codes(answer_text="好" * (MIN_ANSWER_CHARS - 1)) == ["incomplete"]


def test_slow_answer_is_flagged():
    codes = infer_failure_codes(execution_time_ms=SLOW_THRESHOLD_MS, answer_text="x" * 100)
    assert codes == ["too_slow"]


def test_normal_answer_yields_no_label():
    """这是关键：没有证据时不许猜。"""
    assert infer_failure_codes(execution_time_ms=1000, answer_text="x" * 100) == []


def test_unknown_timeline_shapes_are_tolerated():
    for timeline in (None, "oops", 42, [None, "x", {}], [{"status": "failed"}]):
        assert infer_failure_codes(answer_text="x" * 100, timeline=timeline) == []


def test_tool_failure_detected_by_tool_name_without_type():
    timeline = [{"status": "error", "tool_name": "search"}]
    assert infer_failure_codes(answer_text="x" * 100, timeline=timeline) == ["tool_failed"]


def test_non_tool_error_event_is_ignored():
    """普通步骤的 error 不算工具失败，避免把模型报错也算成工具问题。"""
    timeline = [{"type": "step", "status": "error"}]
    assert infer_failure_codes(answer_text="x" * 100, timeline=timeline) == []
