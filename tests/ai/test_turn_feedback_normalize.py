"""对话级反馈：原因标签与来源的归一化契约。

反馈是低价值、高频的轻量写入——为一条脏标签拒掉整次反馈，用户会以为没点上。
所以归一化必须「丢弃非法项、保留合法项」，且白名单与中文文案单点定义。
"""
from app.utils.turn_feedback import (
    ALLOWED_FEEDBACK_SOURCES,
    ALLOWED_REASON_CODES,
    MAX_REASON_CODES,
    REASON_CODE_LABELS,
    normalize_feedback_reason_codes,
    normalize_feedback_source,
)


def test_none_and_empty_become_empty_list():
    assert normalize_feedback_reason_codes(None) == []
    assert normalize_feedback_reason_codes([]) == []
    assert normalize_feedback_reason_codes("") == []


def test_whitelisted_codes_are_kept_and_normalized():
    assert normalize_feedback_reason_codes(["Inaccurate", " TOO_SLOW "]) == [
        "inaccurate",
        "too_slow",
    ]


def test_unknown_codes_are_dropped_not_raised():
    assert normalize_feedback_reason_codes(["inaccurate", "hack", "随便填"]) == ["inaccurate"]


def test_duplicates_collapse():
    assert normalize_feedback_reason_codes(["too_slow", "too_slow", "TOO_SLOW"]) == ["too_slow"]


def test_a_single_string_is_accepted_as_one_code():
    assert normalize_feedback_reason_codes("inaccurate") == ["inaccurate"]


def test_unexpected_container_types_are_ignored():
    assert normalize_feedback_reason_codes({"a": "b"}) == []
    assert normalize_feedback_reason_codes(123) == []


def test_result_is_capped():
    codes = list(ALLOWED_REASON_CODES)
    assert len(codes) > MAX_REASON_CODES
    assert len(normalize_feedback_reason_codes(codes)) == MAX_REASON_CODES


def test_source_whitelist():
    assert normalize_feedback_source("IMPLICIT") == "implicit"
    assert normalize_feedback_source("explicit") == "explicit"
    assert normalize_feedback_source("user") is None
    assert normalize_feedback_source(None) is None
    assert normalize_feedback_source(1) is None


def test_labels_and_whitelist_stay_in_sync():
    """文案表与白名单必须同源，否则会出现「能提交但没中文名」的标签。"""
    assert set(REASON_CODE_LABELS) == set(ALLOWED_REASON_CODES)
    assert ALLOWED_FEEDBACK_SOURCES == {"explicit", "implicit"}
