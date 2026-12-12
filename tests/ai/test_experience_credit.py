"""经验信用分配：Beta 后验、证据门槛、均摊与自动降级。

最容易写错的两处，这里都用断言钉住：
1. 单看 Beta 后验均值，`1/1` 是 0.67，已经高于 0.6 门槛——所以「证据数」是必需条件，
   不是锦上添花；
2. 均摊权重必须是 1/k，否则注入得越多置信度涨得越快，等于鼓励系统多注入。
"""
import pytest

from app.services.ai.experience_service import (
    DEMOTE_NET_NEGATIVE,
    accumulate_credit,
    compute_confidence,
    credit_weight,
    is_auto_effective,
    should_demote,
)


def test_confidence_is_beta_posterior_mean():
    assert compute_confidence(0, 0) == 0.5
    assert compute_confidence(5, 0) == pytest.approx(0.8571, abs=1e-3)
    assert compute_confidence(4, 1) == pytest.approx(0.7143, abs=1e-3)


def test_confidence_never_divides_by_zero():
    assert compute_confidence(0, 0) == 0.5
    assert compute_confidence(None, None) == 0.5


def test_single_success_alone_cannot_be_auto_effective():
    confidence = compute_confidence(1, 0)
    assert confidence >= 0.6, "后验均值本身已过门槛，正因如此必须靠证据数拦截"
    assert is_auto_effective(confidence, 1) is False


def test_five_evidence_with_high_confidence_passes():
    assert is_auto_effective(compute_confidence(5, 0), 5) is True
    assert is_auto_effective(compute_confidence(4, 1), 5) is True


def test_enough_evidence_but_low_confidence_is_blocked():
    assert is_auto_effective(compute_confidence(6, 6), 12) is False


def test_manual_review_exempts_evidence_count_only():
    assert is_auto_effective(0.75, 0, manually_reviewed=True) is True


def test_credit_weight_splits_across_experiences():
    assert credit_weight(1) == 1.0
    assert credit_weight(4) == 0.25
    assert credit_weight(0) == 0.0


def test_accumulate_credit_shares_both_directions():
    success, fail = accumulate_credit(0.0, 0.0, positive=True, weight=0.25)
    assert (success, fail) == (0.25, 0.0)

    success, fail = accumulate_credit(success, fail, positive=False, weight=0.25)
    assert (success, fail) == (0.25, 0.25)


def test_accumulate_credit_never_goes_negative():
    success, fail = accumulate_credit(-5.0, -2.0, positive=True, weight=0.0)
    assert (success, fail) == (0.0, 0.0)


def test_demote_requires_net_negative_margin():
    assert should_demote(0.0, DEMOTE_NET_NEGATIVE) is True
    assert should_demote(2.0, 4.0) is False  # 净负 2，还不到
    assert should_demote(1.0, 4.0) is True  # 净负 3
