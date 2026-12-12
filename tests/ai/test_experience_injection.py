"""经验注入闸门：默认关闭、预算控制、配置容错。

注入会改变提示词，属于行为变更——默认必须关闭。预算超限时整条丢弃而非截断，
因为半句经验会让模型按残缺口径执行，比没有经验更危险。
"""
from types import SimpleNamespace

import pytest

from app.services.ai.experience_service import (
    DEFAULT_INJECTION_CONFIG,
    is_control_group,
    select_within_budget,
    build_experience_suffix,
    format_experience_suffix,
    normalize_injection_config,
    resolve_experience_scene,
)


def test_scene_maps_turn_kind():
    assert resolve_experience_scene(SimpleNamespace(turn_kind="knowledge")) == "knowledge"
    assert resolve_experience_scene(SimpleNamespace(turn_kind="data_query")) == "data"
    assert resolve_experience_scene(SimpleNamespace(turn_kind="general")) == "assistant"
    assert resolve_experience_scene(None) == "assistant"


def test_injection_is_disabled_by_default():
    assert DEFAULT_INJECTION_CONFIG["enabled"] is False
    assert normalize_injection_config("")["enabled"] is False
    assert normalize_injection_config(None)["enabled"] is False


def test_valid_config_is_parsed():
    parsed = normalize_injection_config(
        '{"enabled": true, "top_k": 5, "min_confidence": 0.8, "max_tokens": 1200}'
    )
    assert parsed == {
        "enabled": True,
        "top_k": 5,
        "min_confidence": 0.8,
        "max_tokens": 1200,
        "control_ratio": 0.0,
    }


def test_bad_field_falls_back_alone():
    """一项写坏不应让整份配置失效。"""
    partial = normalize_injection_config('{"enabled": true, "top_k": "abc"}')
    assert partial["enabled"] is True
    assert partial["top_k"] == DEFAULT_INJECTION_CONFIG["top_k"]


def test_invalid_json_returns_defaults():
    assert normalize_injection_config("{not json") == DEFAULT_INJECTION_CONFIG


def test_format_returns_empty_without_experiences():
    assert format_experience_suffix([]) == ""
    assert format_experience_suffix(None or []) == ""


def test_format_drops_whole_item_when_over_budget():
    """超预算整条丢弃，不截半句。"""
    experiences = [
        {"query_pattern": "A", "intent": "", "decision": {"steps": "x" * 50}},
        {"query_pattern": "B", "intent": "", "decision": {"steps": "y" * 500}},
    ]
    text = format_experience_suffix(experiences, max_tokens=60)  # 预算约 120 字符
    assert "「A」" in text
    assert "x" * 50 in text
    assert "y" not in text


def test_format_skips_decision_without_renderable_content():
    assert format_experience_suffix([{"query_pattern": "A", "decision": {}}]) == ""


@pytest.mark.asyncio
async def test_build_suffix_returns_empty_when_disabled(monkeypatch):
    async def fake_config():
        return dict(DEFAULT_INJECTION_CONFIG)

    monkeypatch.setattr(
        "app.services.ai.experience_service.load_injection_config", fake_config
    )
    suffix = await build_experience_suffix(turn_decision=None, user_query="查上月销售额")
    assert suffix == ""


def test_selected_items_are_exactly_what_gets_rendered():
    """信用分配按 selected 取 ID；它必须与真正渲染进提示词的条目一致。

    若按检索结果取 ID，预算只放得下 1 条时会返回 3 个 ID——记账分母虚增，
    没进提示词的经验也被记上噪声证据。
    """
    experiences = [
        {"id": "a", "query_pattern": "A", "decision": {"steps": "x" * 10}},
        {"id": "b", "query_pattern": "B", "decision": {"steps": "y" * 500}},
    ]
    selected = select_within_budget(experiences, max_tokens=30)  # 约 60 字符预算
    assert [item["id"] for item in selected] == ["a"]

    text = format_experience_suffix(experiences, max_tokens=30)
    assert "「A」" in text
    assert "「B」" not in text


def test_control_group_off_by_default():
    assert is_control_group("conv-1", ratio=0.0) is False


def test_control_group_ratio_bounds():
    assert is_control_group("conv-1", ratio=1.0) is True
    assert is_control_group("conv-1", ratio=-1) is False


def test_control_group_assignment_is_stable():
    """确定性是硬要求：服务重启后同一会话必须仍在同一组，否则对照数据作废。"""
    first = [is_control_group(f"conv-{i}", ratio=0.1) for i in range(50)]
    second = [is_control_group(f"conv-{i}", ratio=0.1) for i in range(50)]
    assert first == second


def test_control_group_distribution_is_close_to_ratio():
    sample = 2000
    share = sum(is_control_group(f"conv-{i}", ratio=0.1) for i in range(sample)) / sample
    assert 0.07 <= share <= 0.13


def test_empty_conversation_is_never_control():
    assert is_control_group("", ratio=0.5) is False
