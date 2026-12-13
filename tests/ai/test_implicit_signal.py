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


# --------------------------------------------------------------------------- #
# 用户中断信号（A1 收尾）：点「停止生成」= implicit 档位的自动归因
# --------------------------------------------------------------------------- #

def _make_fake_session(rowcount_value: int = 1):
    """最小 session 桩：execute 记录语句，不连库。"""
    class _Result:
        rowcount = rowcount_value

    class _Session:
        def __init__(self):
            self.statements = []

        async def execute(self, stmt):
            self.statements.append(stmt)
            return _Result()

        async def commit(self):
            pass

        async def rollback(self):
            pass

    return _Session()


def _run_update_and_params(trace_id: str, reason_code: str, source: str):
    """执行一次落库并返回编译后的写入参数，供断言校验口径。"""
    import asyncio
    from datetime import datetime

    from app.services.ai.implicit_signal_service import record_implicit_negative

    session = _make_fake_session()
    result = asyncio.run(
        record_implicit_negative(
            session, trace_id, reason_code, source=source,
            feedback_at=datetime(2026, 12, 13, 12, 0, 0),
        )
    )
    # 拒绝路径不执行任何语句：无语句时 params 返回 None，供断言区分
    params = session.statements[0].compile().params if session.statements else None
    return result, params


def test_aborted_is_valid_implicit_reason_code():
    from app.services.ai.implicit_signal_service import ALLOWED_IMPLICIT_REASON_CODES
    assert "aborted" in ALLOWED_IMPLICIT_REASON_CODES


def test_aborted_label_registered_for_stats_display():
    from app.utils.turn_feedback import REASON_CODE_LABELS
    assert REASON_CODE_LABELS.get("aborted") == "主动中断生成"


def test_record_rejects_unknown_code_without_touching_session():
    """非法原因码直接拒绝，session 不被触碰（脏码不得进反馈三列）。"""
    import asyncio
    from datetime import datetime

    from app.services.ai.implicit_signal_service import record_implicit_negative

    class _Boom:
        async def execute(self, *args, **kwargs):
            raise AssertionError("invalid code must be rejected before any DB call")

    result = asyncio.run(
        record_implicit_negative(_Boom(), "trace-x", "made_up", feedback_at=datetime.now())
    )
    assert result is False


def test_record_rejects_explicit_source():
    """source 只收 system/implicit：explicit 必须走 /chat/feedback 接口。"""
    result, _params = _run_update_and_params("t1", "aborted", "explicit")
    assert result is False


def test_abort_signal_writes_implicit_source_and_aborted_code():
    """中断信号落库口径：down + aborted + source=implicit，只写无反馈的行。"""
    result, params = _run_update_and_params("t1", "aborted", "implicit")
    assert result is True
    assert params["feedback"] == "down"
    assert params["feedback_source"] == "implicit"
    assert params["feedback_reason_codes"] == ["aborted"]


def test_rephrased_query_defaults_to_system_source():
    """离线扫表的默认来源仍是 system（不进反思候选），行为不变。"""
    result, params = _run_update_and_params("t1", "rephrased_query", "system")
    assert result is True
    assert params["feedback_source"] == "system"


def test_finalize_was_user_abort_matrix():
    """finalize 的中断判定：提问卡取消不算，断线不取消任务也不算。"""
    from app.services.ai.pipeline.context import PipelineContext
    from app.services.ai.pipeline.steps.finalize_step import _was_user_abort

    def make(**overrides):
        base = {
            "messages": [],
            "execution_status": "cancelled",
            "user_question_cancelled": False,
            "run_handle": None,
        }
        base.update(overrides)
        return PipelineContext(**base)

    class _Handle:
        def __init__(self, cancelled: bool):
            self.cancelled = cancelled

    # 点停止：取消 + 非提问卡 + handle 确认置位；handle 缺席判否（保守口径：
    # 显式停止必然经过 registry，缺席意味着不是用户点的停止）
    assert _was_user_abort(make(run_handle=_Handle(True))) is True
    assert _was_user_abort(make(run_handle=None)) is False
    # 提问卡「取消本次提问」不算中断
    assert _was_user_abort(
        make(user_question_cancelled=True, run_handle=_Handle(False))
    ) is False
    # 断线不取消任务：handle 存在但未置位不算
    assert _was_user_abort(make(run_handle=_Handle(False))) is False
    # 正常跑完的轮次不算
    assert _was_user_abort(make(execution_status="success")) is False
