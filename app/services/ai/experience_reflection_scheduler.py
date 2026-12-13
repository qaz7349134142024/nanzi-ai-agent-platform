"""经验反思的自动触发：每日扫描「有反馈的成功回合」，提炼为经验草稿。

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

#: 扫描窗口与候选上限：先粗筛 200 条，再按 limit 精挑。
_SCAN_HOURS = 24
_SCAN_ROWS = 200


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
    hours: int = _SCAN_HOURS,
) -> dict[str, Any]:
    """扫描并提炼。返回统计，供调度日志与手动接口使用。"""
    from sqlalchemy import desc, select

    from app.core.orm import AsyncSessionLocal
    from app.models.audit import AgentExecutionHistory
    from app.services.ai.experience_reflection_service import reflect_trace
    from app.services.ai.experience_service import calibrate_scene_offline

    since = datetime.now() - timedelta(hours=max(1, int(hours or _SCAN_HOURS)))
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

        candidates = select_candidates(rows, limit=limit)
        row_map = {str(row[0]): row for row in rows if row and row[0]}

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
        "[ReflectionSweep] scanned=%d candidates=%d processed=%d stored=%d skipped=%d",
        len(rows),
        len(candidates),
        processed,
        stored,
        skipped,
    )
    return {
        "scanned": len(rows),
        "candidates": len(candidates),
        "processed": processed,
        "stored": stored,
        "skipped": skipped,
    }
