"""策略 A/B 判定自动化（P3-T3）纯函数层测试。"""
import pytest

from app.services.ai.ab_judgment_service import (
    EFFECTIVE_UPLIFT,
    MIN_SAMPLE_PER_ARM,
    RECOMMENDATIONS,
    VERDICT_LABELS,
    judge_ab,
)


def test_insufficient_when_any_arm_below_min_sample():
    r = judge_ab(treatment_rate=0.8, control_rate=0.5, treatment_n=10, control_n=200)
    assert r["verdict"] == "insufficient_data"
    assert r["needed_per_arm"] == MIN_SAMPLE_PER_ARM - 10


def test_insufficient_when_no_feedback_at_all():
    r = judge_ab(treatment_rate=None, control_rate=None, treatment_n=0, control_n=0)
    assert r["verdict"] == "insufficient_data"
    assert r["uplift"] is None


def test_effective_when_ci_lower_clears_threshold():
    # 0.75 vs 0.50，每组 60：差值 25pp，CI 下界远超 5pp
    r = judge_ab(treatment_rate=0.75, control_rate=0.50, treatment_n=60, control_n=60)
    assert r["verdict"] == "effective"
    assert r["ci_lower"] >= EFFECTIVE_UPLIFT


def test_promising_when_positive_but_below_threshold():
    # 差值 8pp、样本 400/组：CI 下界为正（约 +1.1pp）但未达 5pp
    r = judge_ab(treatment_rate=0.58, control_rate=0.50, treatment_n=400, control_n=400)
    assert r["verdict"] == "promising"
    assert 0 < r["ci_lower"]
    assert r["ci_lower"] < EFFECTIVE_UPLIFT


def test_worse_when_ci_upper_below_zero():
    r = judge_ab(treatment_rate=0.30, control_rate=0.60, treatment_n=100, control_n=100)
    assert r["verdict"] == "worse"
    assert r["ci_upper"] < 0


def test_no_effect_when_ci_spans_zero():
    r = judge_ab(treatment_rate=0.51, control_rate=0.50, treatment_n=400, control_n=400)
    assert r["verdict"] == "no_effect_yet"
    assert r["ci_lower"] <= 0 <= r["ci_upper"]


def test_labels_and_recommendations_cover_all_verdicts():
    for verdict in ("effective", "promising", "no_effect_yet", "worse", "insufficient_data"):
        assert verdict in VERDICT_LABELS
        assert verdict in RECOMMENDATIONS


def test_real_shape_current_data():
    """当前真实数据的形状：2 条反馈 → insufficient_data 且不抛错。"""
    r = judge_ab(treatment_rate=0.5, control_rate=None, treatment_n=1, control_n=1)
    assert r["verdict"] == "insufficient_data"
    assert r["needed_per_arm"] == MIN_SAMPLE_PER_ARM - 1
