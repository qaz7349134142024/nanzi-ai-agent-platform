"""把一轮反馈结到被注入的经验上。

这是「越用越聪明」的最后一环：没有它，经验的置信度永远停在初始值，系统不会
因为用得久而变好。

三条不可动摇的规则：
1. **只结本轮真正注入过的经验**（清单来自 Redis，一次性读取）；
2. **均摊**：k 条经验共享一份信用，权重 1/k。一次成功不能同时证明 k 条都对，
   否则注入得越多涨得越快，等于奖励系统多注入；
3. **记账失败不影响反馈本身**：调用方负责降级，本模块只做它该做的事。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def apply_credit(
    *,
    trace_id: str,
    positive: bool,
    db: Any = None,
) -> dict[str, Any]:
    """对某轮注入过的经验记一次信用。

    返回 ``{applied, demoted, reason}``：``applied`` 为实际记账条数，
    ``demoted`` 为因净负证据被退回草稿的条数。
    """
    from app.services.ai.experience_service import (
        accumulate_credit,
        compute_confidence,
        credit_weight,
        should_demote,
        take_injected_ids,
    )

    # 一次性读取：先删后解析，同一回合被重复反馈时只有第一个调用能拿到归因。
    injected_ids = await take_injected_ids(trace_id)
    if not injected_ids:
        return {"applied": 0, "demoted": 0, "reason": "no_injection_record"}

    weight = credit_weight(len(injected_ids))

    async def _run(session: Any) -> tuple[int, int]:
        from sqlalchemy import select

        from app.models.experience import Experience

        rows = (
            await session.execute(select(Experience).where(Experience.id.in_(injected_ids)))
        ).scalars().all()

        applied = 0
        demoted = 0
        for row in rows:
            # 注入次数按实际发生计 1，不按 k 均摊——「被用了 3 次」是事实，
            # 与「这次结果能证明多少」是两回事。
            row.use_count = float(row.use_count or 0.0) + 1.0
            row.success_count, row.fail_count = accumulate_credit(
                row.success_count,
                row.fail_count,
                positive=positive,
                weight=weight,
            )
            row.confidence = compute_confidence(row.success_count, row.fail_count)

            if row.status == "approved" and should_demote(row.success_count, row.fail_count):
                # 净负证据到量就退回草稿，并撤销人工背书：背书的意义是「暂缺数据时
                # 相信人的判断」，数据已经否定了这个判断，就不该继续豁免。
                row.status = "draft"
                row.reviewed_at = None
                row.reviewed_by = None
                demoted += 1
            applied += 1

        await session.commit()
        return applied, demoted

    try:
        if db is not None:
            applied, demoted = await _run(db)
        else:
            from app.core.orm import AsyncSessionLocal

            async with AsyncSessionLocal() as session:
                applied, demoted = await _run(session)
    except Exception as exc:
        logger.warning("[Experience] credit apply failed for trace %s: %s", trace_id, exc)
        return {"applied": 0, "demoted": 0, "reason": f"error: {exc}"}

    logger.info(
        "[Experience] credit trace=%s positive=%s applied=%d demoted=%d weight=%.3f",
        trace_id,
        positive,
        applied,
        demoted,
        weight,
    )
    return {"applied": applied, "demoted": demoted, "reason": None}
