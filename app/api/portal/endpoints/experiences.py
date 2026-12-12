"""经验审核接口。

权限复用平台技能管理（``element:skills:admin``）：经验的注入能力与“给所有人装技能”
是同一档风险——都会改变全体用户会拿到的回答，没必要再造一个角色。
"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_permission
from app.core.orm import get_db_session
from app.services.ai import experience_admin_service

router = APIRouter()

skill_platform_admin = require_permission("element", "element:skills:admin")


class ReviewRequest(BaseModel):
    #: approve / reject / archive / reopen
    action: str
    reason: Optional[str] = None


def _reviewer_name(user: Dict[str, Any]) -> str:
    return str((user or {}).get("username") or (user or {}).get("user_id") or "system")


@router.get("/")
async def list_experiences(
    status: Optional[str] = Query("draft", description="按状态筛，默认待审"),
    scene: Optional[str] = Query(None, description="按场景筛"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(skill_platform_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """经验审核列表，默认返回待审（draft）队列。"""
    return await experience_admin_service.list_experiences(
        db, status=status, scene=scene, page=page, size=size
    )


@router.post("/{experience_id}/review")
async def review_experience(
    experience_id: str,
    payload: ReviewRequest,
    user: Dict[str, Any] = Depends(skill_platform_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """通过 / 驳回 / 归档 / 重新打开一条经验。"""
    result = await experience_admin_service.review_experience(
        db,
        experience_id=experience_id,
        action=payload.action,
        reviewer=_reviewer_name(user),
        reason=payload.reason,
    )
    if result["ok"]:
        return {"code": 200, "data": result["item"]}

    error = str(result.get("error") or "")
    if error == "not_found":
        raise HTTPException(status_code=404, detail="经验不存在")
    if error.startswith("illegal transition"):
        # 409：状态冲突，不是参数错误。前端据此提示「该经验已被他人处理」。
        raise HTTPException(status_code=409, detail=error)
    raise HTTPException(status_code=400, detail=error)


@router.post("/reflect/{trace_id}")
async def reflect_trace(
    trace_id: str,
    force: bool = Query(False, description="跳过策略门槛（反回声室仍然生效）"),
    user: Dict[str, Any] = Depends(skill_platform_admin),
):
    """对指定回合手动触发一次反思提炼，用于验证与补提炼。"""
    from app.services.ai.experience_reflection_service import reflect_trace as run_reflection

    result = await run_reflection(trace_id, force=force)
    if result.get("reason") == "trace_not_found":
        raise HTTPException(status_code=404, detail="该 trace 没有执行历史")
    return {"code": 200, "data": result}


@router.get("/skill-proposal")
async def skill_proposal(
    scene: str = Query(..., description="场景，如 data"),
    intent: str = Query("", description="意图，留空则不限"),
    user: Dict[str, Any] = Depends(skill_platform_admin),
    db: AsyncSession = Depends(get_db_session),
):
    """把同场景同意图的高置信经验归纳成技能草稿提案。

    只返回提案与可粘贴的 markdown，不写入技能目录——草稿是否成立要人判断，
    落盘属于既有技能发布流的职责。
    """
    from app.services.ai.skill_draft_service import propose_skill_draft, render_skill_markdown

    result = await propose_skill_draft(db, scene=scene, intent=intent)
    if result.get("ready"):
        result["markdown"] = render_skill_markdown(result["draft"])
    return {"code": 200, "data": result}
