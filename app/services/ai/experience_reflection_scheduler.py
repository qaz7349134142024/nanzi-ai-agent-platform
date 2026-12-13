"""经验反思的自动触发：每日扫描值得提炼的成功回合，写成经验草稿。

候选有两个来源，显式反馈优先、隐式信号补足：
1. 显式反馈：有点赞/点踩的成功回合——判据最强；
2. 隐式信号：无反馈但成功且确实调用过工具的回合——用户大多数时候不点反馈，
   如果只看显式反馈，工具轮里最有沉淀价值的那批会永远进不了经验库。

为什么不是每轮结束就反思：反思要调 LLM，放在对话路径上会直接拉高首 token 延迟，
而且大多数回合没有值得提炼的做法。批量错峰到凌晨，成本可控且不与用户抢资源。

为什么用 Redis 集合标记「已反思」而不是加列：这只是运行时去重，不需要进历史表
的长期结构；加列要迁移，且清理策略（保留多久）反而更麻烦。TTL 到期后若旧回合
被再次扫到，`_store_experience` 的查重会挡住重复写入，不会产生脏数据。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Iterable

logger = logging.getLogger(__name__)

#: 「已反思」标记的存活时间。比扫描窗口长很多，确保同一回合不会被反复提炼。
_REFLECTED_TTL_SECONDS = 30 * 24 * 3600
_REFLECTED_KEY = "nanzi:exp:reflected:{trace_id}"

#: 单次扫描最多处理的回合数。每条都要一次 LLM 调用，必须有硬上限。
DEFAULT_SWEEP_LIMIT = 5

#: 隐式候选（无反馈的成功工具轮）的每日上限，独立于显式反馈候选。
#: 无反馈轮判据弱（不知道用户满不满意），量必须比显式候选更克制；
#: 与显式上限合计 8 条/天，即反思任务每天最多 8 次 LLM 调用。
IMPLICIT_SWEEP_LIMIT = 3

#: 扫描窗口与候选上限：先粗筛 200 条，再按 limit 精挑。
_SCAN_HOURS = 24
_SCAN_ROWS = 200
_IMPLICIT_SCAN_ROWS = 200


def _reflected_key(trace_id: str) -> str:
    return _REFLECTED_KEY.format(trace_id=trace_id)


def select_candidates(
    rows: Iterable[Any],
    *,
    limit: int = DEFAULT_SWEEP_LIMIT,
) -> list[str]:
    """从查询结果里挑出值得反思的 trace_id。

    只取 `status=success` 且有反馈的回合：失败回合学到的「经验」是错的，
    无反馈回合缺少「这样做对不对」的判据。
    """
    picked: list[str] = []
    seen: set[str] = set()
    # 先归一化上限并短路：否则「先 append 再比较」会让 limit=0 时仍然产出 1 条。
    limit_effective = max(0, int(limit or 0))
    if limit_effective == 0:
        return picked

    for row in rows:
        trace_id = str(row[0] or "") if len(row) > 0 else ""
        status = str(row[1] or "") if len(row) > 1 else ""
        feedback = row[2] if len(row) > 2 else None
        if not trace_id or not feedback:
            continue
        if status.lower() != "success":
            continue
        if trace_id in seen:
            continue
        seen.add(trace_id)
        picked.append(trace_id)
        if len(picked) >= limit_effective:
            break
    return picked


def select_implicit_candidates(
    rows: Iterable[Any],
    *,
    limit: int = IMPLICIT_SWEEP_LIMIT,
) -> list[str]:
    """从查询结果里挑出「无反馈的成功回合」作为隐式候选。

    判据对应 `should_reflect` 的「无反馈但有工具调用」分支：这类轮次缺少用户
    满意度判据，所以量必须比显式候选更克制（独立上限），且在主流程里还要过
    重问检测——重问说明用户实际没被解决，不能拿来提炼。
    """
    picked: list[str] = []
    seen: set[str] = set()
    limit_effective = max(0, int(limit or 0))
    if limit_effective == 0:
        return picked

    for row in rows:
        # 缺反馈列的畸形行保守跳过：无法确认「确实无反馈」，宁可漏掉一条经验，
        # 也不把状态不明的回合拿去提炼（与 select_candidates 的防御口径一致）。
        if len(row) < 3:
            continue
        trace_id = str(row[0] or "") if len(row) > 0 else ""
        status = str(row[1] or "") if len(row) > 1 else ""
        feedback = row[2] if len(row) > 2 else None
        if not trace_id or feedback:
            continue
        if status.lower() != "success":
            continue
        if trace_id in seen:
            continue
        seen.add(trace_id)
        picked.append(trace_id)
        if len(picked) >= limit_effective:
            break
    return picked


async def _is_reflected(trace_id: str) -> bool:
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return False
        return bool(await redis.exists(_reflected_key(trace_id)))
    except Exception:
        return False


async def _mark_reflected(trace_id: str) -> None:
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        await redis.set(_reflected_key(trace_id), "1", ex=_REFLECTED_TTL_SECONDS)
    except Exception:
        return


async def _is_rephrased_later(session: Any, row: Any) -> bool:
    """该回合之后是否紧跟一条相似提问。

    重问是比「点踩」更常见的负信号：用户不会专门去点踩，但会换句话再问一遍。
    这样的回合不该拿来提炼——提炼出来的「做法」恰恰是没解决问题的那种。
    """
    from app.models.audit import AgentExecutionHistory
    from app.services.ai.implicit_signal_service import detect_rephrase

    if len(row) < 6:
        return False
    conversation_id, created_at, query = row[3], row[4], row[5]
    if not conversation_id or created_at is None:
        return False

    try:
        from sqlalchemy import select

        next_query = (
            await session.execute(
                select(AgentExecutionHistory.query)
                .where(
                    AgentExecutionHistory.conversation_id == conversation_id,
                    AgentExecutionHistory.created_at > created_at,
                )
                .order_by(AgentExecutionHistory.created_at)
                .limit(1)
            )
        ).scalar()
    except Exception:
        return False

    return detect_rephrase(query, next_query)


async def run_reflection_sweep(
    *,
    limit: int = DEFAULT_SWEEP_LIMIT,
    implicit_limit: int = IMPLICIT_SWEEP_LIMIT,
    hours: int = _SCAN_HOURS,
) -> dict[str, Any]:
    """扫描并提炼。返回统计，供调度日志与手动接口使用。"""
    from sqlalchemy import desc, select

    from app.core.orm import AsyncSessionLocal
    from app.models.audit import AgentExecutionHistory, AgentExecutionTrace
    from app.services.ai.experience_reflection_service import reflect_trace
    from app.services.ai.experience_service import calibrate_scene_offline

    since = datetime.now() - timedelta(hours=max(1, int(hours or _SCAN_HOURS)))

    # 隐式候选的「确实调用过工具」在 SQL 里用 EXISTS 预过滤：纯闲聊轮没有做法
    # 可提炼，送进 reflect_trace 只会白占隐式名额，还会被标记 reflected，
    # 30 天内即使后来有了反馈也不再参与反思。
    tool_call_exists = (
        select(AgentExecutionTrace.id)
        .where(
            AgentExecutionTrace.trace_id == AgentExecutionHistory.trace_id,
            AgentExecutionTrace.tool_name.isnot(None),
        )
        .exists()
    )

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(
                    AgentExecutionHistory.trace_id,
                    AgentExecutionHistory.status,
                    AgentExecutionHistory.feedback,
                    AgentExecutionHistory.conversation_id,
                    AgentExecutionHistory.created_at,
                    AgentExecutionHistory.query,
                )
                .where(
                    AgentExecutionHistory.created_at >= since,
                    AgentExecutionHistory.feedback.isnot(None),
                )
                .order_by(desc(AgentExecutionHistory.created_at))
                .limit(_SCAN_ROWS)
            )
        ).all()

        implicit_rows = (
            await session.execute(
                select(
                    AgentExecutionHistory.trace_id,
                    AgentExecutionHistory.status,
                    AgentExecutionHistory.feedback,
                    AgentExecutionHistory.conversation_id,
                    AgentExecutionHistory.created_at,
                    AgentExecutionHistory.query,
                )
                .where(
                    AgentExecutionHistory.created_at >= since,
                    AgentExecutionHistory.feedback.is_(None),
                    AgentExecutionHistory.status == "success",
                    tool_call_exists,
                )
                .order_by(desc(AgentExecutionHistory.created_at))
                .limit(_IMPLICIT_SCAN_ROWS)
            )
        ).all()

        explicit_candidates = select_candidates(rows, limit=limit)
        # 隐式候选独立于显式上限；与显式候选重复的 trace 以显式口径处理一次。
        seen_explicit = set(explicit_candidates)
        implicit_candidates = [
            trace_id
            for trace_id in select_implicit_candidates(implicit_rows, limit=implicit_limit)
            if trace_id not in seen_explicit
        ]
        candidates = explicit_candidates + implicit_candidates
        row_map = {
            str(row[0]): row
            for row in [*rows, *implicit_rows]
            if row and row[0]
        }

        # 重问检查在同一个 session 内完成，避免为每个候选重开连接。
        rephrased: set[str] = set()
        for trace_id in candidates:
            row = row_map.get(trace_id)
            if row is not None and await _is_rephrased_later(session, row):
                rephrased.add(trace_id)

    # 顺带用模型校准这些问题的场景判定，结果写缓存——对话路径只读缓存，
    # 这样「用 AI 判断」不必付出几秒的对话延迟，校准成本落在日频任务里。
    for trace_id in candidates:
        row = row_map.get(trace_id)
        if row is not None and len(row) >= 6 and row[5]:
            try:
                await calibrate_scene_offline(str(row[5]))
            except Exception:
                continue

    processed = 0
    stored = 0
    skipped = 0
    for trace_id in candidates:
        if trace_id in rephrased:
            # 直接标记已处理：同一个被重问的回合不值得下次再算一遍。
            await _mark_reflected(trace_id)
            skipped += 1
            continue
        if await _is_reflected(trace_id):
            skipped += 1
            continue
        try:
            result = await reflect_trace(trace_id)
        except Exception as exc:  # 单条失败不影响其它
            logger.warning("[ReflectionSweep] trace %s failed: %s", trace_id, exc)
            continue

        reason = result.get("reason")
        # LLM 不可用 / 存储失败不标记：下次还能重试。其余结果都算「处理过了」。
        transient = isinstance(reason, str) and reason.startswith(("llm_", "store_error"))
        if not transient:
            await _mark_reflected(trace_id)
        processed += 1
        if result.get("stored"):
            stored += 1

    logger.info(
        "[ReflectionSweep] scanned=%d explicit=%d implicit=%d candidates=%d "
        "processed=%d stored=%d skipped=%d",
        len(rows) + len(implicit_rows),
        len(rows),
        len(implicit_rows),
        len(candidates),
        processed,
        stored,
        skipped,
    )
    return {
        "scanned": len(rows) + len(implicit_rows),
        "candidates": len(candidates),
        "implicit_candidates": len(implicit_candidates),
        "processed": processed,
        "stored": stored,
        "skipped": skipped,
    }
