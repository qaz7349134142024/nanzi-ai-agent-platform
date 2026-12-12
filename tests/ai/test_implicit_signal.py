"""同义重问检测：从「用户又问了遍」读出上一轮没答好。

阈值取向是**宁可漏判，不可误判**——误判会拿掉一条好经验的信用，漏判只是少一份
证据。所以默认阈值 0.7，且叠加长度约束。
"""
from app.services.ai.implicit_signal_service import (
    MAX_LENGTH_RATIO,
    REPHRASE_THRESHOLD,
    detect_rephrase,
    overlap_ratio,
)


def test_near_identical_question_is_rephrase():
    assert detect_rephrase("上月销售额是多少", "上个月的销售额是多少") is True


def test_different_question_same_topic_is_not_rephrase():
    """同主题不同问题（怎么算 vs 是多少）不是重问，不能误判。"""
    assert detect_rephrase("上月销售额怎么算", "上月销售额是多少") is False


def test_followup_with_extra_scope_is_not_rephrase():
    """追加条件属于追问，不是重问。长度约束负责挡住这一类。"""
    assert (
        detect_rephrase(
            "上月销售额",
            "上月销售额，另外把华东的也按地区拆出来看一下",
        )
        is False
    )


def test_unrelated_questions_are_not_rephrase():
    assert detect_rephrase("帮我写一份周报", "上月销售额是多少") is False


def test_short_or_empty_input_is_not_rephrase():
    assert detect_rephrase("", "上月销售额") is False
    assert detect_rephrase("额", "额") is False
    assert detect_rephrase(None, None) is False


def test_overlap_ratio_is_containment_not_jaccard():
    """包含度对「一方覆盖另一方」敏感，这正是中文重问的形态。"""
    ratio = overlap_ratio("上月销售额是多少", "上个月的销售额是多少")
    assert ratio >= REPHRASE_THRESHOLD


def test_length_ratio_guard_is_effective():
    assert MAX_LENGTH_RATIO == 2.0
    # 长度相差 3 倍时，即使词面重合也判否
    assert detect_rephrase("销售额", "销售额的那个环比同比累计还有分区域的明细表") is False
