"""经验的定期维护：把长期无新证据的条目归档。

为什么归档而不是删除：血缘要留着（`source_trace_id` 能回捞现场），管理员也能通过
状态机把 `archived` 重新打开。删除不可逆，而「过期」往往只是暂时的——业务口径
可能改回去。

为什么只归档「生效过」的：`use_count == 0` 说明它还没被检索到（场景稀疏或刚建立），
时间流逝不能证明它失效。只有「曾经有效、后来没人再用」才是真的跟不上业务。
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: 单次归档上限，避免首次运行时把大量行一次性改状态。
DEFAULT_ARCHIVE_LIMIT = 200


async def archive_stale_experiences(
    *,
    ttl_days: int = 90,
    limit: int = DEFAULT_ARCHIVE_LIMIT,
) -> dict[str, Any]:
    """把过期的 `approved` 经验转为 `archived`。"""
    from sqlalchemy import select

    from app.core.orm import AsyncSessionLocal
    from app.models.experience import Experience
    from app.services.ai.experience_service import stale_cutoff

    cutoff = stale_cutoff(ttl_days=ttl_days)

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(Experience)
                .where(
                    Experience.status == "approved",
                    Experience.use_count > 0,
                    Experience.updated_at < cutoff,
                )
                .limit(max(1, int(limit or DEFAULT_ARCHIVE_LIMIT)))
            )
        ).scalars().all()

        for row in rows:
            row.status = "archived"
            note = f"[auto-archived] 超过 {ttl_days} 天无新证据"
            existing = str(row.outcome or "").strip()
            row.outcome = f"{existing}\n{note}".strip() if existing else note

        if rows:
            await session.commit()

    logger.info("[Experience] archived %d stale entries (ttl=%dd)", len(rows), ttl_days)
    return {"archived": len(rows), "ttl_days": ttl_days}
