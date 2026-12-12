"""ChatBI 案例镜像：映射规则与幂等。

不测「开关打开后线上会发生什么」（那需要真实数据），但把最容易写错的映射与
判重条件钉住——它们决定了镜像出来的经验能不能用。
"""
from types import SimpleNamespace

from app.services.ai.chatbi_experience_mirror import (
    MIRROR_INTENT,
    MIRROR_SCENE,
    _is_truthy,
    build_mirror_payload,
)


def _example(**overrides):
    base = {
        "sql_text": "SELECT sum(amount) FROM fact_sales WHERE month = '2026-11'",
        "user_query": "上月销售额是多少",
        "refined_query": "",
        "sql_metadata": {"dataset_id": "ds-1"},
        "feedback_type": "up",
        "trace_id": "trace-1",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_payload_maps_scene_and_intent():
    payload = build_mirror_payload(_example())
    assert payload is not None
    assert payload["scene"] == MIRROR_SCENE
    assert payload["intent"] == MIRROR_INTENT
    assert payload["query_pattern"] == "上月销售额是多少"


def test_refined_query_wins_over_raw_query():
    payload = build_mirror_payload(_example(refined_query="上月销售额合计"))
    assert payload["query_pattern"] == "上月销售额合计"


def test_sql_is_truncated_to_budget():
    payload = build_mirror_payload(_example(sql_text="SELECT " + "x" * 1000))
    assert payload is not None
    assert len(payload["decision"]["reference_sql"]) == 600


def test_missing_sql_is_not_mirrored():
    """没有 SQL 的案例没有可复用做法，镜像过去只是占位。"""
    assert build_mirror_payload(_example(sql_text="   ")) is None
    assert build_mirror_payload(_example(sql_text=None)) is None


def test_missing_query_is_not_mirrored():
    assert build_mirror_payload(_example(user_query="")) is None


def test_dataset_id_only_when_present():
    assert "dataset_id" in build_mirror_payload(_example())["decision"]
    assert "dataset_id" not in build_mirror_payload(_example(sql_metadata=None))["decision"]


def test_switch_parsing():
    for value in ("1", "true", "TRUE", "yes", "on", " On "):
        assert _is_truthy(value) is True
    for value in ("", "0", "false", "no", None, "off"):
        assert _is_truthy(value) is False


def test_trace_id_preserved_for_idempotency():
    payload = build_mirror_payload(_example())
    assert payload["source_trace_id"] == "trace-1"
