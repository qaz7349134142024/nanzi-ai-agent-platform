"""心跳复盘（P3-T2）纯函数层测试：解析、聚合、环比、可读摘要。"""
import json
from collections import Counter

from app.services.ai.heartbeat_review_service import (
    aggregate_codes,
    compute_delta,
    render_report_summary,
    _parse_codes,
    _normalize_source,
)


# --------------------------------------------------------------------------- #
# 原因码解析与来源归一
# --------------------------------------------------------------------------- #

def test_parse_codes_json_array():
    assert _parse_codes('["inaccurate", "too_slow"]') == ["inaccurate", "too_slow"]


def test_parse_codes_bare_string():
    assert _parse_codes("inaccurate") == ["inaccurate"]


def test_parse_codes_list_passthrough():
    assert _parse_codes(["inaccurate"]) == ["inaccurate"]


def test_parse_codes_garbage_returns_empty():
    assert _parse_codes("") == []
    assert _parse_codes(None) == []


def test_normalize_source_defaults_to_explicit():
    assert _normalize_source(None) == "explicit"
    assert _normalize_source("") == "explicit"
    assert _normalize_source("SYSTEM") == "system"
    assert _normalize_source("bogus") == "explicit"


# --------------------------------------------------------------------------- #
# 展示聚合（白名单顺序 + 未知追加）
# --------------------------------------------------------------------------- #

def test_aggregate_codes_keeps_whitelist_order_and_counts():
    codes_by_source = {
        "explicit": Counter({"inaccurate": 3, "too_slow": 1}),
        "system": Counter({"rephrased_query": 2, "inaccurate": 1}),
    }
    breakdown = aggregate_codes(codes_by_source)
    by_code = {item["code"]: item["count"] for item in breakdown}
    assert by_code["inaccurate"] == 4
    assert by_code["too_slow"] == 1
    assert by_code["rephrased_query"] == 2
    # 白名单顺序：inaccurate 是 REASON_CODE_LABELS 第一项
    assert breakdown[0]["code"] == "inaccurate"


def test_aggregate_codes_appends_unknown_after_whitelist():
    breakdown = aggregate_codes({"system": Counter({"weird_code": 5})})
    known = {item["code"] for item in breakdown}
    assert "weird_code" not in known or breakdown[-1]["code"] == "weird_code"
    tail = [item for item in breakdown if item["code"] == "weird_code"]
    assert tail and tail[0]["label"] == "weird_code"
    assert tail[0]["count"] == 5


# --------------------------------------------------------------------------- #
# 环比与可读摘要
# --------------------------------------------------------------------------- #

def _window(total, up):
    return {
        "feedback_total": total,
        "up": up,
        "up_rate": round(up / total, 4) if total else None,
    }


def test_compute_delta_rates_and_total():
    delta = compute_delta(_window(100, 60), _window(80, 44))
    assert delta["feedback_total_delta"] == 20
    assert delta["up_rate_delta"] == round(0.6 - 0.55, 4)


def test_compute_delta_handles_missing_rates():
    delta = compute_delta(_window(0, 0), _window(10, 5))
    assert delta["up_rate_delta"] is None
    assert delta["feedback_total_delta"] == -10


def test_render_summary_with_data():
    report = {
        "window": {"start": "2026-12-07T00:00:00", "end": "2026-12-13T00:00:00"},
        "current": _window(100, 60),
        "delta": {"up_rate_delta": 0.05, "feedback_total_delta": 20},
        "failure_codes": [
            {"code": "inaccurate", "label": "答案不准", "count": 4},
            {"code": "too_slow", "label": "响应太慢", "count": 1},
        ],
        "top_failing_tools": [
            {"tool": "sql_query", "calls": 10, "failures": 4, "failure_rate": 0.4}
        ],
    }
    summary = render_report_summary(report)
    assert "正反馈率 60.0%" in summary
    assert "↑ 5.0pp" in summary
    assert "答案不准" in summary
    assert "sql_query" in summary


def test_render_summary_empty_window():
    report = {
        "window": {"start": "2026-12-07T00:00:00", "end": "2026-12-13T00:00:00"},
        "current": _window(0, 0),
        "delta": {"up_rate_delta": None, "feedback_total_delta": 0},
        "failure_codes": [],
        "top_failing_tools": [],
    }
    summary = render_report_summary(report)
    assert "没有带反馈的轮次" in summary
    assert "没有带标签的负反馈" in summary
    assert "没有工具失败记录" in summary


# --------------------------------------------------------------------------- #
# 漂移告警（P3-T4 首片）
# --------------------------------------------------------------------------- #

from app.services.ai.heartbeat_review_service import compute_drift_alerts


def test_drift_alert_on_up_rate_drop():
    current = _window(100, 40)
    previous = _window(100, 60)
    alerts = compute_drift_alerts(current, previous)
    codes = [a["code"] for a in alerts]
    assert "up_rate_drop" in codes  # 40% vs 60%，跌 20pp


def test_drift_no_alert_on_small_drop():
    current = _window(100, 55)
    previous = _window(100, 60)
    alerts = compute_drift_alerts(current, previous)
    assert [a for a in alerts if a["code"] == "up_rate_drop"] == []


def test_drift_alert_on_tool_failure_rate():
    current = _window(50, 25)
    current["top_failing_tools"] = [
        {"tool": "sql_query", "calls": 10, "failures": 6, "failure_rate": 0.6}
    ]
    alerts = compute_drift_alerts(current, _window(0, 0))
    hit = [a for a in alerts if a["code"] == "tool_failure_rate"]
    assert hit and hit[0]["tool"] == "sql_query"


def test_drift_no_alert_when_failures_below_min_count():
    current = _window(50, 25)
    current["top_failing_tools"] = [
        {"tool": "sql_query", "calls": 6, "failures": 3, "failure_rate": 0.5}
    ]
    alerts = compute_drift_alerts(current, _window(0, 0))
    assert [a for a in alerts if a["code"] == "tool_failure_rate"] == []


def test_drift_alert_on_stale_experiences():
    alerts = compute_drift_alerts(_window(10, 5), _window(10, 5), stale_experiences=25)
    hit = [a for a in alerts if a["code"] == "stale_experiences"]
    assert hit and hit[0]["level"] == "info"


def test_drift_no_alert_when_all_clean():
    current = _window(100, 65)
    current["top_failing_tools"] = []
    assert compute_drift_alerts(current, _window(100, 60), stale_experiences=3) == []


def test_summary_excludes_alert_lines():
    """告警只走结构化 drift_alerts 字段（看板着色渲染），不重复进 summary 文本。"""
    report = {
        "window": {"start": "2026-12-07T00:00:00", "end": "2026-12-13T00:00:00"},
        "current": _window(100, 30),
        "delta": {"up_rate_delta": -0.3, "feedback_total_delta": 0},
        "failure_codes": [],
        "top_failing_tools": [],
        "drift_alerts": [
            {"code": "up_rate_drop", "level": "warn", "message": "正反馈率环比下跌 30.0pp"}
        ],
    }
    summary = render_report_summary(report)
    assert "⚠" not in summary
    assert "正反馈率环比下跌" not in summary
