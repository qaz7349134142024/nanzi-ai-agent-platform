"""ChatBI 案例 → 统一经验库的镜像写入（P1-T2）。

ChatBI 的 SQL 采纳案例本质就是「数据查询场景的经验」，但一直躺在
`ai_chatbi_examples` 里，只能被 ChatBI 自己用。镜像写入让它在统一经验库里也能
被检索与注入，同时保留原表——**双写过渡**，不是迁移。

几条必须守住的边界：
- **开关默认关闭**：这是往已上线链路旁边加一条写入路径，默认打开等于让线上数据
  多一份来源不明的副本；
- **幂等**：同一案例重复反馈时不重复写入（按指纹 + 来源 trace 判重）；
- **不回填历史**：回填需要真实数据与人工抽查，且一旦写歪很难区分来源，留给单独
  的数据任务；
- **失败绝不外抛**：镜像失败只记日志，不能影响 ChatBI 案例本身与用户反馈。
"""
from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 开关配置键。值为 "true"/"1"/"on" 时启用。
DUAL_WRITE_CONFIG_KEY = "chatbi_experience_dual_write"

#: 镜像经验的场景与意图。ChatBI 只处理数据查询。
MIRROR_SCENE = "data"
MIRROR_INTENT = "问数"

#: 参考 SQL 的截断长度：经验用于提示词，不是 SQL 仓库，过长的 SQL 会挤爆预算。
MAX_SQL_CHARS = 600


def _is_truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


async def is_dual_write_enabled() -> bool:
    """读取双写开关；读取失败按关闭处理。"""
    try:
        from app.services.config_service import ConfigService

        raw = await ConfigService.get(DUAL_WRITE_CONFIG_KEY, "")
    except Exception:
        return False
    return _is_truthy(raw)


def build_mirror_payload(example: Any) -> Optional[dict[str, Any]]:
    """把一条 ChatBI 案例映射成经验字段；缺关键信息时返回 None。

    只镜像「有 SQL 的成功案例」：没有 SQL 的案例没有可复用的做法，
    空 SQL 镜像过去只会在经验库里占位。
    """
    sql_text = str(getattr(example, "sql_text", "") or "").strip()
    user_query = str(getattr(example, "user_query", "") or "").strip()
    if not sql_text or not user_query:
        return None

    metadata = getattr(example, "sql_metadata", None)
    dataset_id = ""
    if isinstance(metadata, dict):
        dataset_id = str(metadata.get("dataset_id") or "")

    return {
        "scene": MIRROR_SCENE,
        "intent": MIRROR_INTENT,
        "query_pattern": str(getattr(example, "refined_query", "") or user_query)[:512],
        "decision": {
            "approach": "按此前采纳的 SQL 口径查询",
            "reference_sql": sql_text[:MAX_SQL_CHARS],
            **({"dataset_id": dataset_id} if dataset_id else {}),
        },
        "outcome": "来自 ChatBI 采纳案例",
        "feedback_type": str(getattr(example, "feedback_type", "") or "up"),
        "source_trace_id": str(getattr(example, "trace_id", "") or "") or None,
    }


async def mirror_chatbi_example(
    example: Any,
    *,
    db: Any = None,
    tenant_scope: str = "default",
) -> dict[str, Any]:
    """把一条 ChatBI 案例镜像进经验库。返回 ``{mirrored, reason}``，从不抛错。"""
    if example is None:
        return {"mirrored": False, "reason": "empty_example"}
    if not await is_dual_write_enabled():
        return {"mirrored": False, "reason": "disabled"}

    payload = build_mirror_payload(example)
    if payload is None:
        return {"mirrored": False, "reason": "insufficient_fields"}

    try:
        return await _write(payload, db=db, tenant_scope=tenant_scope)
    except Exception as exc:
        logger.warning("[ChatBI Mirror] write failed: %s", exc)
        return {"mirrored": False, "reason": f"error: {exc}"}


async def _write(
    payload: dict[str, Any],
    *,
    db: Any,
    tenant_scope: str,
) -> dict[str, Any]:
    import uuid

    from sqlalchemy import select

    from app.models.experience import Experience
    from app.services.ai.experience_service import compute_confidence, compute_fingerprint

    fingerprint = compute_fingerprint(payload["scene"], payload["query_pattern"])

    async def _run(session: Any) -> dict[str, Any]:
        # 幂等：同一来源 trace 或同指纹已存在就不再写。ChatBI 案例可能被多次反馈，
        # 每次都写一条会把经验库灌满同一条 SQL 的副本。
        conditions = [Experience.tenant_scope == tenant_scope]
        if payload["source_trace_id"]:
            conditions.append(Experience.source_trace_id == payload["source_trace_id"])
        else:
            conditions.append(Experience.query_pattern == payload["query_pattern"])

        existing = (
            await session.execute(select(Experience).where(*conditions).limit(1))
        ).scalars().first()
        if existing is not None:
            return {"mirrored": False, "reason": "duplicate"}

        row = Experience(
            id=str(uuid.uuid4()),
            scene=payload["scene"],
            intent=payload["intent"],
            query_pattern=payload["query_pattern"],
            fingerprint=fingerprint or None,
            decision=payload["decision"],
            outcome=payload["outcome"],
            feedback_type=payload["feedback_type"],
            confidence=compute_confidence(0, 0),
            status="draft",
            tenant_scope=tenant_scope,
            source_trace_id=payload["source_trace_id"],
            created_by="system:chatbi",
        )
        session.add(row)
        await session.commit()
        return {"mirrored": True, "reason": "ok", "experience_id": row.id}

    if db is not None:
        return await _run(db)
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        return await _run(session)
