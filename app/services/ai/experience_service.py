"""经验检索：把「用户这次的问题」映射到「历史上值得复用的做法」。

检索分两步，界线必须清楚：
1. **SQL 侧做硬门槛**（scene / status=approved / tenant_scope / confidence 下限）——
   这些是不可妥协的条件，尤其 status：draft 经验一律不可注入，这是防投毒的第一道闸，
   不能靠检索排序来“碰巧过滤”；
2. **Python 侧做相似度排序**（词法重合 × 置信度）——只对通过门槛的少量候选算分，
   避免把打分逻辑塞进 SQL 导致跨库方言差异。

刻意不引入向量：向量检索需要额外的 embedding 服务与索引同步，而经验的复用判定
本质上依赖「场景 + 结构」而不是语义近似；等 P1 数据积累出真实的误召回样本再评估。
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from sqlalchemy import desc, select

#: 中文没有空格，按字符 2-gram 切片；整段切分会让「查一下上月销售额」与
#: 「上月销售额统计」零重合，而这两句在业务上显然是同一类问题。
_TERM_SPLIT = re.compile(r"[^\w\u4e00-\u9fff]+")

#: 词法重合与置信度的权重。置信度只做加权、不做门槛判断——门槛在 SQL 侧，
#: 否则低置信经验会靠词面偶然命中挤掉高置信的同类经验。
LEXICAL_WEIGHT = 0.75
CONFIDENCE_WEIGHT = 0.25

#: 低于该分数视为「不相关」，宁可不注入也不要塞一条似是而非的经验。
MIN_SCORE = 0.15


def extract_terms(text: str) -> set[str]:
    """把文本切成用于重合度比较的词集合。"""
    normalized = str(text or "").lower()
    terms: set[str] = set()
    for chunk in _TERM_SPLIT.split(normalized):
        if not chunk:
            continue
        if chunk.isascii():
            if len(chunk) >= 2:
                terms.add(chunk)
            continue
        if len(chunk) < 2:
            continue
        for index in range(len(chunk) - 1):
            terms.add(chunk[index : index + 2])
    return terms


def score_experience(
    query: str,
    *,
    query_pattern: str,
    intent: str = "",
    confidence: float = 0.5,
) -> float:
    """单条经验与当前问题的匹配分（0~1）。"""
    query_terms = extract_terms(query)
    if not query_terms:
        return 0.0
    doc_terms = extract_terms(f"{query_pattern} {intent}")
    if not doc_terms:
        return 0.0

    intersection = query_terms & doc_terms
    if not intersection:
        # 零词面重合直接判不匹配，不给 confidence 加权分：否则「置信度很高但与当前
        # 问题毫无关系」的经验会靠加权拿到及格分，把候选集撑满。
        return 0.0

    overlap = len(intersection) / len(query_terms)
    bounded_confidence = max(0.0, min(1.0, float(confidence or 0.0)))
    return round(overlap * LEXICAL_WEIGHT + bounded_confidence * CONFIDENCE_WEIGHT, 4)


def rank_experiences(
    query: str,
    rows: Iterable[dict[str, Any]],
    *,
    top_k: int = 3,
    min_score: float = MIN_SCORE,
) -> list[dict[str, Any]]:
    """按匹配分排序并截断；同分时优先置信度更高的。"""
    scored: list[dict[str, Any]] = []
    for row in rows:
        score = score_experience(
            query,
            query_pattern=str(row.get("query_pattern") or ""),
            intent=str(row.get("intent") or ""),
            confidence=float(row.get("confidence") or 0.0),
        )
        if score >= min_score:
            scored.append({**row, "score": score})

    scored.sort(
        key=lambda item: (-item["score"], -float(item.get("confidence") or 0.0)),
    )
    return scored[: max(0, top_k)]


def _to_payload(row: Any) -> dict[str, Any]:
    return {
        "id": str(getattr(row, "id", "")),
        "scene": getattr(row, "scene", ""),
        "intent": getattr(row, "intent", ""),
        "query_pattern": getattr(row, "query_pattern", ""),
        "decision": getattr(row, "decision", None),
        "outcome": getattr(row, "outcome", None),
        "confidence": float(getattr(row, "confidence", 0.0) or 0.0),
        "use_count": int(getattr(row, "use_count", 0) or 0),
        "success_count": int(getattr(row, "success_count", 0) or 0),
        "fail_count": int(getattr(row, "fail_count", 0) or 0),
    }


async def search_experiences(
    db: Any,
    *,
    scene: str,
    query: str,
    tenant_scope: str = "default",
    top_k: int = 3,
    min_confidence: float = 0.6,
    candidate_limit: int = 200,
) -> list[dict[str, Any]]:
    """检索可注入的经验候选。

    只返回 ``status='approved'`` 的条目：草稿经验必须经人工审核才可进入提示词，
    这条闸门写在这里而不是交给调用方，避免某个新入口忘了传条件。
    """
    from app.models.experience import Experience

    if not scene or not str(query or "").strip():
        return []

    result = await db.execute(
        select(Experience)
        .where(
            Experience.scene == scene,
            Experience.status == "approved",
            Experience.tenant_scope == tenant_scope,
            Experience.confidence >= min_confidence,
        )
        .order_by(desc(Experience.confidence), desc(Experience.use_count))
        .limit(max(1, candidate_limit))
    )
    rows = result.scalars().all()
    return rank_experiences(query, [_to_payload(row) for row in rows], top_k=top_k)
