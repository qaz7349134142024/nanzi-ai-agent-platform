"""离线反思：该不该提炼、怎么解析、怎么防回声室。

提炼质量最终取决于提示词，但**是否提炼**和**解析容错**是纯逻辑，必须被钉住——
尤其反回声室这条：漏掉它，系统会把自己注入的内容当成功依据反复强化。
"""
from app.services.ai.experience_reflection_service import (
    build_reflection_messages,
    compute_fingerprint,
    normalize_query_pattern,
    parse_reflection_payload,
    should_reflect,
)


def test_pattern_is_normalized_and_capped():
    assert normalize_query_pattern(" 上月 销售额，统计 ") == "上月销售额统计"
    assert len(normalize_query_pattern("x" * 500)) == 200


def test_reflection_skipped_when_experience_was_injected():
    """反回声室：注入过经验的轮次不再反思。"""
    assert (
        should_reflect(
            has_feedback=True,
            tool_call_count=3,
            experience_injected=True,
        )
        is False
    )


def test_reflection_skipped_for_failed_turns():
    assert (
        should_reflect(
            has_feedback=True,
            tool_call_count=2,
            experience_injected=False,
            status="failed",
        )
        is False
    )


def test_reflection_requires_feedback_or_tools():
    assert should_reflect(has_feedback=False, tool_call_count=0, experience_injected=False) is False
    assert should_reflect(has_feedback=True, tool_call_count=0, experience_injected=False) is True
    assert should_reflect(has_feedback=False, tool_call_count=1, experience_injected=False) is True


def test_parse_accepts_json_wrapped_in_code_fence():
    raw = '```json\n{"valuable": true, "scene": "data", "intent": "查询", "query_pattern": "<时间>销售额", "decision": {"steps": "先确认口径再聚合"}, "outcome": "完成"}\n```'
    payload = parse_reflection_payload(raw)
    assert payload is not None
    assert payload["scene"] == "data"
    assert payload["decision"] == {"steps": "先确认口径再聚合"}


def test_parse_rejects_non_valuable_and_garbage():
    assert parse_reflection_payload('{"valuable": false}') is None
    assert parse_reflection_payload("这一轮没什么可提炼的") is None
    assert parse_reflection_payload("") is None


def test_parse_falls_back_to_assistant_for_unknown_scene():
    payload = parse_reflection_payload(
        '{"valuable": true, "scene": "unknown", "query_pattern": "x", "decision": {"steps": "y"}}'
    )
    assert payload is not None
    assert payload["scene"] == "assistant"


def test_parse_turns_string_decision_into_steps():
    payload = parse_reflection_payload(
        '{"valuable": true, "query_pattern": "x", "decision": "先查后算"}'
    )
    assert payload is not None
    assert payload["decision"] == {"steps": "先查后算"}


def test_parse_drops_nested_values():
    """嵌套对象会把 JSON 列撑爆，只保留标量与列表。"""
    payload = parse_reflection_payload(
        '{"valuable": true, "query_pattern": "x", "decision": {"steps": "y", "nested": {"a": 1}}}'
    )
    assert payload is not None
    assert "nested" not in payload["decision"]


def test_parse_rejects_empty_decision():
    assert (
        parse_reflection_payload('{"valuable": true, "query_pattern": "x", "decision": {}}')
        is None
    )


def test_build_messages_tolerates_missing_fields():
    messages = build_reflection_messages({})
    assert len(messages) == 2
    assert "工具调用序列：无" in messages[1].content[0].text


def test_parse_handles_trailing_prose():
    """JSON 后面补说明文字是最常见的输出形态，不能因此解析失败。"""
    raw = '{"valuable": true, "query_pattern": "x", "decision": {"steps": "y"}}\n\n以上是提炼结果。'
    payload = parse_reflection_payload(raw)
    assert payload is not None
    assert payload["query_pattern"] == "x"


def test_parse_skips_unparseable_brace_before_real_json():
    """模型先给个格式示例再说正事时，不能因为第一个 { 解不出就整体放弃。"""
    raw = '示例 {"这不合法": "仅示意"} 实际结果：{"valuable": true, "query_pattern": "x", "decision": {"steps": "y"}}'
    payload = parse_reflection_payload(raw)
    assert payload is not None
    assert payload["query_pattern"] == "x"


def test_parse_trusts_first_valid_object():
    """第一个能解析的对象就是答案：它说不可提炼，就不再往后找。"""
    raw = '{"valuable": false} 后面还有 {"valuable": true, "query_pattern": "x"}'
    assert parse_reflection_payload(raw) is None


def test_fingerprint_ignores_whitespace_and_punctuation():
    """同一句话换个写法必须命中同一条经验，否则库会被同一做法填满。"""
    a = compute_fingerprint("data", "上月 销售额统计")
    b = compute_fingerprint("data", "上月销售额统计。")
    assert a == b


def test_fingerprint_separates_scenes():
    assert compute_fingerprint("data", "同一句话") != compute_fingerprint("assistant", "同一句话")


def test_empty_pattern_yields_empty_fingerprint():
    assert compute_fingerprint("data", "   ") == ""
