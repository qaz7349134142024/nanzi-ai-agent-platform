"""经验审核：状态机与置信度衔接。

两个点必须被测试盯住：
1. 状态转移只能走白名单——否则前端传任意状态就能把草稿改成可用；
2. 人工通过后置信度必须高过检索门槛（0.6），否则「审核通过」不产生任何效果，
   管理员会以为系统不认这条经验。
"""
from app.services.ai.experience_admin_service import (
    APPROVED_CONFIDENCE_FLOOR,
    can_transition,
    resolve_action_status,
    resolve_approved_confidence,
)


def test_draft_can_only_go_to_approved_or_rejected():
    assert can_transition("draft", "approved")
    assert can_transition("draft", "rejected")
    assert not can_transition("draft", "archived")
    assert not can_transition("draft", "draft")


def test_approved_cannot_be_reapproved():
    """重复通过会掩盖「已被他人处理」这一事实。"""
    assert not can_transition("approved", "approved")
    assert can_transition("approved", "archived")


def test_rejected_can_be_reopened_but_not_directly_approved():
    assert can_transition("rejected", "draft")
    assert not can_transition("rejected", "approved")


def test_unknown_status_rejects_every_transition():
    assert not can_transition("weird", "approved")
    assert not can_transition("", "approved")


def test_action_maps_to_target_status():
    assert resolve_action_status("approve") == "approved"
    assert resolve_action_status(" REJECT ") == "rejected"
    assert resolve_action_status("archive") == "archived"
    assert resolve_action_status("reopen") == "draft"
    assert resolve_action_status("nope") is None


def test_approval_lifts_confidence_above_search_threshold():
    assert resolve_approved_confidence(0.5) == APPROVED_CONFIDENCE_FLOOR
    assert APPROVED_CONFIDENCE_FLOOR > 0.6


def test_approval_keeps_higher_confidence():
    assert resolve_approved_confidence(0.95) == 0.95
