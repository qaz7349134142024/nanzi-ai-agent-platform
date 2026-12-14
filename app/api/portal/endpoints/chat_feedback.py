import logging
from datetime import datetime
from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional

from app.core.orm import get_db_session as get_db
from app.core.dependencies import require_api_key
from app.models.audit import AgentExecutionHistory
from app.services.chatbi_example_service import ExampleService
from app.utils.turn_feedback import (
    REASON_CODE_LABELS,
    normalize_feedback_reason_codes,
    normalize_feedback_source,
)

logger = logging.getLogger(__name__)

router = APIRouter()

class FeedbackRequest(BaseModel):
    trace_id: str
    feedback: str  # "up" or "down"
    user_id: Optional[str] = None
    # 负反馈原因标签（白名单见 app/utils/turn_feedback.py）；点赞时通常为空。
    reason_codes: Optional[list[str]] = None
    # explicit=用户显式反馈；implicit=系统推断的隐式采纳。缺省按 explicit 记。
    source: Optional[str] = None


@router.get("/feedback/reason-codes")
async def list_feedback_reason_codes(_=Depends(require_api_key)):
    """反馈原因标签字典。

    中文文案只在这里定义一份：前端渲染与后端统计都读同一份口径，避免两边各写
    一套导致「用户点的」和「看板算的」对不上。
    """
    from app.utils.turn_feedback import USER_SELECTABLE_REASON_CODES

    # 只回用户可选的标签：rephrased_query / aborted 是系统推断档位，出现在
    # 点踩选择器里会诱导误选、污染显式统计。
    return {
        "code": 200,
        "data": [
            {"value": key, "label": label}
            for key, label in REASON_CODE_LABELS.items()
            if key in USER_SELECTABLE_REASON_CODES
        ],
    }

@router.post("/feedback")
async def collect_feedback(
    request: FeedbackRequest, 
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db), 
    _=Depends(require_api_key)
):
    """
    收集用户对 AI 回答的反馈。
    """
    if request.feedback not in ["up", "down", "none"]:
        raise HTTPException(status_code=400, detail="Invalid feedback type. Must be 'up', 'down', or 'none'.")

    # 1. 更新执行历史表
    stmt = select(AgentExecutionHistory).filter(
        AgentExecutionHistory.trace_id == request.trace_id
    )
    result = await db.execute(stmt)
    history = result.scalars().first()
    
    if not history:
        raise HTTPException(status_code=404, detail="Trace not found.")

    try:
        new_feedback = None if request.feedback == "none" else request.feedback
        setattr(history, "feedback", new_feedback)
        if new_feedback is None:
            # 撤销反馈时一并清掉归因维度：否则「已取消」的行仍留着旧标签，
            # 会被反馈覆盖率和失败模式统计算进去。
            setattr(history, "feedback_reason_codes", None)
            setattr(history, "feedback_source", None)
            setattr(history, "feedback_at", None)
        else:
            codes = normalize_feedback_reason_codes(request.reason_codes)
            source = normalize_feedback_source(request.source) or "explicit"
            if source == "system":
                # system 只能由离线扫表写入（implicit_signal_service）；
                # 客户端伪造 system 会让反馈逃过反思候选与统计口径。
                source = "explicit"
            if not codes and new_feedback == "down":
                # 用户点踩但没选原因时，从执行信号推断。推断不出就留空——
                # 硬猜一个「答案不准」会让失败模式统计比「未知」更误导。
                from app.services.ai.failure_attribution import infer_failure_codes

                codes = infer_failure_codes(
                    execution_time_ms=getattr(history, "execution_time_ms", None),
                    answer_text=getattr(history, "summary", "") or "",
                    timeline=getattr(history, "process_timeline", None),
                )
                if codes:
                    source = "implicit"
            setattr(history, "feedback_reason_codes", codes)
            setattr(history, "feedback_source", source)
            setattr(history, "feedback_at", datetime.now())
        await db.commit()
    except Exception as e:
        await db.rollback()
        pass

    # 2. 触发经验沉淀 (只有 up / down 时沉淀)
    example = None
    if request.feedback in ["up", "down"]:
        example = await ExampleService.create_from_feedback(
            db=db, 
            trace_id=request.trace_id, 
            feedback_type=request.feedback,
            user_id=request.user_id
        )

    # 2.1 ChatBI 案例镜像进统一经验库（P1-T2）。开关默认关闭，失败不影响反馈。
    if example is not None:
        try:
            from app.services.ai.chatbi_experience_mirror import mirror_chatbi_example

            await mirror_chatbi_example(example, db=db)
        except Exception as mirror_err:
            logger.warning("[Feedback] chatbi mirror failed: %s", mirror_err)

    # 3. 信用分配：把这次结果结到本轮注入过的经验上（均摊），
    #    净负到量会自动退回草稿。记账失败绝不能让反馈接口失败。
    if request.feedback in ["up", "down"]:
        try:
            from app.services.ai.experience_credit_service import apply_credit

            await apply_credit(
                trace_id=request.trace_id,
                positive=request.feedback == "up",
            )
        except Exception as credit_err:
            logger.warning("[Feedback] experience credit failed: %s", credit_err)

    # 4. 记忆信用（P2-T4）：同一套一次性清单 + 1/k 均摊；清单不存在（本轮没
    #    注入或开关关着）时内部空转。失败不影响反馈接口。
    if request.feedback in ["up", "down"]:
        try:
            from app.services.ai.user_memory_service import apply_memory_credit

            await apply_memory_credit(
                trace_id=request.trace_id,
                positive=request.feedback == "up",
            )
        except Exception as memory_credit_err:
            logger.warning("[Feedback] memory credit failed: %s", memory_credit_err)

    return {
        "code": 200, 
        "message": "已更新您的反馈" if request.feedback == "none" else "感谢您的反馈！", 
        "data": {"example_id": example.id if example else None}
    }
