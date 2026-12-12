"""基线采集脚本的口径与输出契约。

分位数与格式化是纯逻辑，最容易静默算错（空序列、单值、插值边界），而它们直接
决定基线数字能否被采信。Markdown 段落的开关也要锁：只跑 DB 时不该出现 Redis 段，
否则读报告的人会以为缓存指标也是 0。
"""
import pytest

from scripts.collect_chat_baseline import _fmt, _percentile, _render


def _db_stats(**overrides):
    stats = {
        "window_days": 7,
        "sampled_turns": 100,
        "success_rate": 0.98,
        "failed_turns": 2,
        "duration_p50_ms": 2100.0,
        "duration_p95_ms": 6000.0,
        "avg_prompt_tokens": 8000.0,
        "avg_completion_tokens": 400.0,
        "feedback_coverage": 0.31,
    }
    stats.update(overrides)
    return stats


def _redis_stats(**overrides):
    stats = {
        "scanned_keys": 5,
        "scanned_records": 50,
        "call_p50_ms": 100.0,
        "call_p95_ms": 300.0,
        "cache_hit_rate": 0.0,
        "context_p95_tokens": 60000.0,
        "context_near_64k_ratio": 0.25,
    }
    stats.update(overrides)
    return stats


def test_percentile_handles_empty_and_single():
    assert _percentile([], 0.5) is None
    assert _percentile([42.0], 0.95) == 42.0


def test_percentile_interpolates_between_neighbours():
    values = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert _percentile(values, 0.5) == 30.0
    assert _percentile(values, 0.95) == pytest.approx(48.0)


def test_fmt_marks_missing_values():
    assert _fmt(None) == "-"
    assert _fmt(12.34, 1, " ms") == "12.3 ms"
    assert _fmt(0.0, 1, "%") == "0.0%"


def test_render_db_only_has_no_redis_section():
    report = _render(_db_stats(), None)
    assert "整轮耗时 p95" in report
    assert "反馈覆盖率" in report
    assert "单次模型调用" not in report


def test_render_includes_redis_section_and_surfaces_error():
    report = _render(_db_stats(), {"error": "Redis 不可用"})
    assert "单次模型调用" in report
    assert "Redis 不可用" in report


def test_render_shows_zero_cache_hit_explicitly():
    """缓存命中为 0 是一个有意义的结论（网关未启用前缀缓存），必须显示而不是 '-'。"""
    report = _render(_db_stats(), _redis_stats(cache_hit_rate=0.0))
    assert "0.0%" in report
    assert "前缀缓存命中率" in report


def test_render_surfaces_db_error_without_keyerror():
    """DB 段失败时只跳过表格，不能让整份报告崩掉——否则 Redis 那半边也白采。"""
    report = _render({"error": "OperationalError: Can't connect to MySQL"}, None)
    assert "采集失败" in report
    assert "OperationalError" in report
    assert "整轮耗时 p95" not in report
