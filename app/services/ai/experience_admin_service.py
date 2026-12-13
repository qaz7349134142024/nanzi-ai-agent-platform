"""经验审核：草稿 → 通过 / 驳回 → 归档。

审核是防投毒的第二道闸（第一道是 `status` 默认 draft）。这里必须解决一个衔接
问题：检索侧有 ``confidence`` 门槛（默认 0.6），而经验初始值是 0.5——如果人工
通过时不抬高置信度，「审核通过」就等于没生效，管理员会以为系统不认这条经验。

状态转移表写死在服务里：前端只能传动作（approve/reject/archive），不能传目标
状态，避免有人用任意状态值把草稿直接改成可用。
"""
from __future__ import annotations

from datetime import datetime

from typing import Any, Optional

#: 允许的状态转移。审核只能在白名单的边上走。
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"approved", "rejected"},
    "rejected": {"draft"},
    "approved": {"archived"},
    "archived": {"approved"},
}

#: 人工通过的置信度下限。必须高于检索侧默认门槛（0.6），否则通过了也检索不到。
APPROVED_CONFIDENCE_FLOOR = 0.75

#: 前端可传的动作 → 目标状态。
_ACTION_TO_STATUS = {
    "approve": "approved",
    "reject": "rejected",
    "archive": "archived",
    "reopen": "draft",
}

#: 分页上限。审核队列是人工处理级别的数据量，超过这个页数只可能是异常请求。
MAX_PAGE = 1000


def can_transition(current: str, target: str) -> bool:
    """当前状态能否转到目标状态。"""
    allowed = ALLOWED_TRANSITIONS.get(str(current or "").strip().lower())
    if not allowed:
        return False
    return target in allowed


def resolve_action_status(action: str) -> Optional[str]:
    """把动作名翻译成目标状态；未知动作返回 None。"""
    return _ACTION_TO_STATUS.get(str(action or "").strip().lower())


def resolve_approved_confidence(current: float) -> float:
    """人工通过时把置信度抬到下限；已经更高的保持不动。"""
    return max(float(current or 0.0), APPROVED_CONFIDENCE_FLOOR)


def _to_payload(row: Any) -> dict[str, Any]:
    updated_at = getattr(row, "updated_at", None)
    return {
        "id": str(getattr(row, "id", "")),
        "scene": getattr(row, "scene", ""),
        "intent": getattr(row, "intent", ""),
        "query_pattern": getattr(row, "query_pattern", ""),
        "decision": getattr(row, "decision", None),
        "outcome": getattr(row, "outcome", None),
        "feedback_type": getattr(row, "feedback_type", ""),
        "use_count": int(getattr(row, "use_count", 0) or 0),
        "success_count": int(getattr(row, "success_count", 0) or 0),
        "fail_count": int(getattr(row, "fail_count", 0) or 0),
        "confidence": float(getattr(row, "confidence", 0.0) or 0.0),
        "status": getattr(row, "status", ""),
        "source_trace_id": getattr(row, "source_trace_id", None),
        "tenant_scope": getattr(row, "tenant_scope", "default"),
        "created_by": getattr(row, "created_by", None),
        "created_at": getattr(row, "created_at", None),
        "updated_at": updated_at,
    }


async def list_experiences(
    db: Any,
    *,
    status: Optional[str] = None,
    scene: Optional[str] = None,
    page: int = 1,
    size: int = 20,
) -> dict[str, Any]:
    """审核列表。默认查 draft（待审队列），也支持按状态/场景筛。"""
    from sqlalchemy import desc, func, select

    from app.models.experience import Experience

    conditions = []
    if status:
        conditions.append(Experience.status == status)
    if scene:
        conditions.append(Experience.scene == scene)

    page = max(1, int(page or 1))
    # 上限不是防君子而是防慢查询：page 无上限时，一个 page=999999 的请求就会让
    # 数据库先扫掉几十万行再丢弃。审核队列不会有这么多数据。
    page = min(page, MAX_PAGE)
    size = min(max(1, int(size or 20)), 100)

    count_stmt = select(func.count()).select_from(Experience)
    list_stmt = select(Experience).order_by(desc(Experience.created_at))
    for condition in conditions:
        count_stmt = count_stmt.where(condition)
        list_stmt = list_stmt.where(condition)

    total = int((await db.execute(count_stmt)).scalar() or 0)
    rows = (
        await db.execute(list_stmt.offset((page - 1) * size).limit(size))
    ).scalars().all()

    return {
        "total": total,
        "page": page,
        "size": size,
        "items": [_to_payload(row) for row in rows],
    }


async def review_experience(
    db: Any,
    *,
    experience_id: str,
    action: str,
    reviewer: str = "system",
    reason: Optional[str] = None,
) -> dict[str, Any]:
    """执行一次审核动作。

    返回 ``{"ok": bool, "error": str | None, "item": dict | None}``，由端点层决定
    HTTP 状态码——服务层不抛 HTTPException，便于在脚本/任务里复用。
    """
    from sqlalchemy import select

    from app.models.experience import Experience

    target_status = resolve_action_status(action)
    if target_status is None:
        return {"ok": False, "error": f"unsupported action: {action}", "item": None}

    result = await db.execute(select(Experience).where(Experience.id == experience_id))
    row = result.scalars().first()
    if row is None:
        return {"ok": False, "error": "not_found", "item": None}

    current_status = str(getattr(row, "status", "") or "")
    if not can_transition(current_status, target_status):
        return {
            "ok": False,
            "error": f"illegal transition: {current_status} -> {target_status}",
            "item": None,
        }

    row.status = target_status
    if target_status == "approved":
        # 人工背书，必须把置信度抬过检索门槛，否则「通过」不产生任何效果。
        row.confidence = resolve_approved_confidence(getattr(row, "confidence", 0.0))
        # 背书还要落在 reviewed_at/reviewed_by 上：检索的「豁免证据数」分支只认这两列。
        # 漏写它，审核通过但证据不足的经验（反思刚产出的就是这样）会被检索条件永远
        # 挡在外面，等于审了也白审——这是端到端实测发现的真实缺陷。
        row.reviewed_at = datetime.now()
        row.reviewed_by = reviewer
    if target_status == "draft":
        # 重新打开为草稿：背书随之撤销，与「数据否定人工判断时撤销背书」同一语义。
        row.reviewed_at = None
        row.reviewed_by = None
    if target_status == "rejected" and reason:
        row.outcome = f"{row.outcome or ''}\n[rejected by {reviewer}] {reason}".strip()

    await db.commit()
    await db.refresh(row)
    return {"ok": True, "error": None, "item": _to_payload(row)}
