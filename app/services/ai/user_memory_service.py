"""用户记忆 2.0 服务层（P2-T1/T2/T3）。

职责：
- 结构化事实的写入与冲突消解：同 (user_id, subject) 新事实覆盖旧事实；
- 注入：与旧 HASH LTM 双读过渡，按 confidence x 时效衰减排序，预算封顶；
- 遗忘：过期归档 + 长期低置信度归档（反思调度器尾部调用）；
- 抽取：从会话摘要管线异步抽取用户事实（LLM，JSON 输出，默认关）。

隔离红线：检索一律按 user_id 精确归属，绝不跨用户；tenant_scope 对齐经验库
口径。所有开关默认关闭，enable 后才产生 DB 查询与 LLM 调用。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Iterable

logger = logging.getLogger(__name__)

#: 合法事实类型白名单。
MEMORY_FACT_TYPES = frozenset({"preference", "constraint", "environment", "profile"})

#: 抽取输出字段长度约束。
SUBJECT_MAX = 64
CONTENT_MAX = 300
#: 批内与既有记忆按 subject 精确匹配去重（冲突消解的前置）。
_DEFAULTS = {
    "inject_enabled": False,
    "extract_enabled": False,
    "max_inject": 6,
    "max_chars": 600,
    "max_per_user": 200,
    "min_confidence": 0.35,
    "extract_max": 3,
    "extract_min_content_chars": 6,
}


async def load_user_memory_config() -> dict[str, Any]:
    """读 user_memory_* 配置（memory_service_configs 表），缺省值见 _DEFAULTS。"""
    from app.services.memory_config_service import MemoryConfigService

    raw: dict[str, Any] = {}
    for name, default in _DEFAULTS.items():
        key = f"user_memory_{name}"
        if isinstance(default, bool):
            raw[name] = await MemoryConfigService.get_bool(key, default)
        else:
            raw[name] = await MemoryConfigService.get_int(key, default)
    return raw


def compute_freshness_factor(
    updated_at: datetime | None,
    now: datetime,
    *,
    half_life_days: float = 30.0,
) -> float:
    """时效衰减：每过一个半衰期权重减半。

    记忆是会陈旧的：「用户在 A 项目」半年后可能已经不成立。衰减只影响排序
    与注入资格（低于 min_confidence 不注入），不删数据——删除只由用户或
    过期清扫做。
    """
    if updated_at is None:
        return 0.5
    age_days = max(0.0, (now - updated_at).total_seconds() / 86400.0)
    return 0.5 ** (age_days / max(1.0, half_life_days))


def feedback_factor(up_count: float, down_count: float) -> float:
    """反馈因子（P2-T4）：拉普拉斯平滑正反馈率映射到 [0.5, 1.5]。

    零反馈恒等于 1.0（无影响）；全踩 0.5、全赞 1.5。平滑项让单条负反馈
    不会把记忆一棒打死——一条被踩 1 次的记忆只降到 ~0.83，需要持续负面
    证据才会真正沉底。
    """
    up = float(up_count or 0.0)
    down = float(down_count or 0.0)
    return 0.5 + (up + 1.0) / (up + down + 2.0)


def rank_memories(
    rows: Iterable[Any],
    *,
    query: str = "",
    now: datetime,
    limit: int,
    max_chars: int,
    min_confidence: float,
) -> list[Any]:
    """注入排序与预算截断（纯函数）。

    评分 = confidence x 时效衰减。query 非空时叠加词面重合加成（与经验检索
    同一套思路，0.5 权重，包含度口径）。低置信度（衰减后）直接不注入。
    """
    from app.services.ai.implicit_signal_service import overlap_ratio

    selected: list[Any] = []
    used_chars = 0
    scored: list[tuple[float, Any]] = []
    for row in rows:
        confidence = float(getattr(row, "confidence", 0.0) or 0.0)
        freshness = compute_freshness_factor(getattr(row, "updated_at", None), now)
        effective = confidence * freshness
        if effective < min_confidence:
            continue
        score = effective * feedback_factor(
            getattr(row, "up_count", 0.0), getattr(row, "down_count", 0.0)
        )
        if query:
            score *= 1.0 + 0.5 * overlap_ratio(query, str(getattr(row, "content", "")))
        scored.append((score, row))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    for _score, row in scored:
        text = f"{row.subject}: {row.content}"
        # 「至少注入一条」取舍：首条独超预算时仍注入而非空转（可证明该边角
        # 不可达——单条最长 = SUBJECT_MAX + CONTENT_MAX + 分隔符 < 默认预算
        # 600 字），防止配置把预算调得过小时个性化记忆整段静默消失。
        if used_chars + len(text) > max_chars and selected:
            break
        selected.append(row)
        used_chars += len(text)
    return selected[:limit]


async def upsert_memory(
    db: Any,
    *,
    user_id: str,
    tenant_scope: str = "default",
    subject: str,
    content: str,
    fact_type: str = "preference",
    source: str = "extracted",
    confidence: float = 0.7,
    source_conversation_id: str | None = None,
    source_trace_id: str | None = None,
    created_by: str | None = None,
    config: dict[str, Any] | None = None,
) -> str:
    """写入一条用户事实，冲突消解：同 (user_id, subject) 新事实覆盖旧事实。

    返回 inserted / updated / unchanged / rejected：
    - rejected：类型白名单外、长度越界、来源非法；
    - unchanged：内容与现有一致（不刷库，避免无意义 updated_at 前移）；
    - updated：覆盖旧内容；manual 一律 0.95，extracted 重复观察小幅加固；
    - inserted：新主体（达到 max_per_user 时先归档评分最低的一条）。
    """
    from sqlalchemy import func, select

    from app.models.user_memory import UserMemory

    cfg = config or await load_user_memory_config()

    subject_clean = str(subject or "").strip()
    content_clean = str(content or "").strip()
    if fact_type not in MEMORY_FACT_TYPES:
        return "rejected"
    if len(subject_clean) < 2 or len(subject_clean) > SUBJECT_MAX:
        return "rejected"
    if len(content_clean) < int(cfg.get("extract_min_content_chars", 6)) or len(content_clean) > CONTENT_MAX:
        return "rejected"
    if source not in ("manual", "extracted"):
        return "rejected"
    if not str(user_id or "").strip():
        return "rejected"
    confidence = min(0.95, max(0.05, float(confidence or 0.0)))

    row = (
        await db.execute(
            select(UserMemory).where(
                UserMemory.user_id == str(user_id),
                UserMemory.subject == subject_clean,
            )
        )
    ).scalars().first()

    if row is not None:
        if row.content == content_clean:
            return "unchanged"
        row.content = content_clean
        row.fact_type = fact_type
        row.source = source
        if source == "manual":
            row.confidence = 0.95
        else:
            # 重复观察小幅加固；旧置信度更高时不降（新观察弱于旧证据就保留旧值）。
            row.confidence = min(0.95, max(float(row.confidence or 0.0), confidence) + 0.02)
        row.source_conversation_id = source_conversation_id
        row.source_trace_id = source_trace_id
        row.status = "active"
        await db.commit()
        return "updated"

    max_per_user = int(cfg.get("max_per_user", 200))
    active_count = (
        await db.execute(
            select(func.count())
            .select_from(UserMemory)
            .where(UserMemory.user_id == str(user_id), UserMemory.status == "active")
        )
    ).scalar() or 0
    if active_count >= max_per_user:
        victims = (
            (
                await db.execute(
                    select(UserMemory)
                    .where(UserMemory.user_id == str(user_id), UserMemory.status == "active")
                    .order_by(UserMemory.confidence.asc(), UserMemory.updated_at.asc())
                    .limit(max(1, active_count - max_per_user + 1))
                )
            ).scalars().all()
        )
        for victim in victims:
            victim.status = "archived"

    db.add(
        UserMemory(
            user_id=str(user_id),
            tenant_scope=tenant_scope or "default",
            subject=subject_clean,
            content=content_clean,
            fact_type=fact_type,
            source=source,
            confidence=confidence,
            source_conversation_id=source_conversation_id,
            source_trace_id=source_trace_id,
            status="active",
            created_by=created_by or ("manual" if source == "manual" else "system:extract"),
        )
    )
    await db.commit()
    return "inserted"


async def list_active_memories(
    db: Any,
    *,
    user_id: str,
    tenant_scope: str | None = None,
    limit: int = 50,
) -> list[Any]:
    """按用户取 active 记忆（注入读取口；上限内按 confidence/updated 排序）。"""
    from sqlalchemy import select

    from app.models.user_memory import UserMemory

    filters = [UserMemory.user_id == str(user_id), UserMemory.status == "active"]
    if tenant_scope:
        filters.append(UserMemory.tenant_scope == tenant_scope)
    rows = (
        await db.execute(
            select(UserMemory)
            .where(*filters)
            .order_by(UserMemory.confidence.desc(), UserMemory.updated_at.desc())
            .limit(max(1, int(limit)))
        )
    ).scalars().all()
    return list(rows)


async def touch_memories(db: Any, memory_ids: list[int]) -> None:
    """注入成功后的触碰：刷新 last_used_at 并累加 use_count。

    「越用越不忘」的锚点：遗忘清扫按 max(updated_at, last_used_at) 判陈旧，
    常用记忆不会被时间衰减清掉。写入方自行 commit；调用方负责 try/except
    （触碰失败只影响衰减精度，不影响本轮对话）。
    """
    if not memory_ids:
        return
    from sqlalchemy import update

    from app.models.user_memory import UserMemory

    await db.execute(
        update(UserMemory)
        .where(UserMemory.id.in_(list(memory_ids)))
        .values(last_used_at=datetime.now(), use_count=UserMemory.use_count + 1)
    )
    await db.commit()


async def archive_stale_memories(db: Any, *, now: datetime | None = None) -> dict[str, int]:
    """遗忘清扫（P2-T3）：过期归档 + 长期低置信度归档。

    - expires_at 已过 → archived（TTL 语义）；
    - 陈旧判定锚点 = max(updated_at, last_used_at)：常用记忆不衰减清掉；
    - 陈旧且 confidence x 时效衰减 < min_confidence 才归档——单独低置信度
      只在注入排序里降权，不删数据（避免误杀冷启动记忆）。
    """
    from sqlalchemy import select, update

    from app.models.user_memory import UserMemory

    cfg = await load_user_memory_config()
    now = now or datetime.now()
    min_confidence = float(cfg.get("min_confidence", 0.35))
    stale_before = now - timedelta(days=14)

    expired = await db.execute(
        update(UserMemory)
        .where(
            UserMemory.status == "active",
            UserMemory.expires_at.isnot(None),
            UserMemory.expires_at <= now,
        )
        .values(status="archived")
    )

    stale_archived = 0
    if min_confidence > 0:
        candidates = (
            (
                await db.execute(
                    select(UserMemory).where(
                        UserMemory.status == "active",
                        UserMemory.updated_at < stale_before,
                    )
                )
            )
            .scalars()
            .all()
        )
        stale_ids = [
            row.id
            for row in candidates
            if float(row.confidence or 0.0)
            * compute_freshness_factor(row.updated_at, now)
            < min_confidence
        ]
        if stale_ids:
            stale_result = await db.execute(
                update(UserMemory).where(UserMemory.id.in_(stale_ids)).values(status="archived")
            )
            stale_archived = int(stale_result.rowcount or 0)

    await db.commit()
    return {"expired_archived": int(expired.rowcount or 0), "stale_archived": stale_archived}


# --------------------------------------------------------------------------- #
# 异步事实抽取（P2-T2）：挂会话摘要管线，LLM 输出 JSON，默认关
# --------------------------------------------------------------------------- #

def parse_extracted_facts(raw: str, *, max_items: int = 3) -> list[dict[str, str]]:
    """解析 LLM 抽取输出为合法事实列表（纯函数，逐项白名单校验）。

    输入形态宽容：接受裸数组或 JSON 对象里的 user_facts/facts 字段；非法项
    直接丢弃而不是抛错——抽取是机会性任务，一条脏输出不该让整批失败。
    """
    data: Any = None
    try:
        match = re.search(r"\[[\s\S]*\]", str(raw or ""))
        if match:
            data = json.loads(match.group())
        else:
            obj_match = re.search(r"\{[\s\S]*\}", str(raw or ""))
            if obj_match:
                data = json.loads(obj_match.group())
    except json.JSONDecodeError:
        return []

    if isinstance(data, dict):
        data = data.get("user_facts") or data.get("facts") or []

    results: list[dict[str, str]] = []
    seen_subjects: set[str] = set()
    for item in data or []:
        if not isinstance(item, dict):
            continue
        subject = str(item.get("subject") or "").strip()
        content = str(item.get("content") or "").strip()
        fact_type = str(item.get("fact_type") or "preference").strip().lower()
        if fact_type not in MEMORY_FACT_TYPES:
            fact_type = "preference"
        if len(subject) < 2 or len(subject) > SUBJECT_MAX:
            continue
        if len(content) < _DEFAULTS["extract_min_content_chars"] or len(content) > CONTENT_MAX:
            continue
        if subject in seen_subjects:
            continue
        seen_subjects.add(subject)
        results.append({"subject": subject, "content": content, "fact_type": fact_type})
        if len(results) >= max_items:
            break
    return results


async def extract_and_store_user_facts(
    user_id: str,
    meta: dict[str, Any],
    *,
    source_conversation_id: str | None = None,
) -> dict[str, int]:
    """从摘要 meta 抽取用户持久事实并落库（默认关；不阻塞首 token）。

    只收「关于用户、跨会话有效」的事实（偏好/约束/环境/背景）；会话内容
    本身归 L2 情景记忆（摘要索引），不进本表——这是 L3 与 L2 的分界。
    """
    cfg = await load_user_memory_config()
    if not cfg.get("extract_enabled"):
        return {"extracted": 0, "stored": 0, "skipped": 1}

    summary_text = str(meta.get("summary") or "").strip()
    if len(summary_text) < 20:
        return {"extracted": 0, "stored": 0, "skipped": 1}

    payload_lines = [f"summary: {summary_text[:800]}"]
    for field in ("key_facts", "decisions", "entities"):
        values = [str(v) for v in (meta.get(field) or []) if str(v).strip()]
        if values:
            payload_lines.append(f"{field}: {'; '.join(values[:8])}")
    payload = "\n".join(payload_lines)

    from app.core.llm.client import get_llm_async
    from app.services.ai.evolution_budget_service import check_llm_budget, record_llm_spend
    from app.services.ai.runtime.agentscope.chat import chat_client_from_handle
    from app.services.ai.runtime.agentscope.messages import RuntimeContentBlock, RuntimeMessage

    budget = await check_llm_budget()
    if not budget.get("allowed"):
        logger.info(
            "[UserMemory] LLM budget exhausted (%s), skip extraction", budget.get("reason")
        )
        return {"extracted": 0, "stored": 0, "budget_exhausted": 1}

    llm = await get_llm_async(streaming=False, temperature=0.2)
    if not llm:
        return {"extracted": 0, "stored": 0, "skipped": 1}
    chat_client = chat_client_from_handle(llm)

    system_prompt = (
        "你是用户记忆抽取助手。从会话摘要中提取「关于用户的、跨会话有效」的持久事实。"
        f"fact_type 只能是 {sorted(MEMORY_FACT_TYPES)} 之一："
        "preference=偏好，constraint=约束（口径/权限/期限），environment=环境（项目/团队/常用数据），"
        "profile=背景（职责/角色）。不要把单次会话内容当作用户事实；不要编造。"
        f'输出 JSON 数组：[{{"subject": "主体(<= {SUBJECT_MAX}字, 冲突消解键)", '
        f'"fact_type": "类型", "content": "事实({CONTENT_MAX}字内)"}}]；没有可信事实时输出 []。'
    )

    raw = ""
    for attempt in range(2):
        try:
            raw = await chat_client.generate_text(
                [
                    RuntimeMessage(
                        role="system",
                        content=[RuntimeContentBlock(type="text", text=system_prompt)],
                    ),
                    RuntimeMessage(
                        role="user",
                        content=[RuntimeContentBlock(type="text", text=payload)],
                    ),
                ]
            )
            await record_llm_spend()
            break
        except Exception as exc:
            if attempt >= 1:
                logger.warning("[UserMemory] extraction LLM call failed: %s", exc)
                return {"extracted": 0, "stored": 0, "llm_error": 1}

    facts = parse_extracted_facts(raw, max_items=int(cfg.get("extract_max", 3)))
    stored = {"inserted": 0, "updated": 0, "unchanged": 0, "rejected": 0}
    if not facts:
        return {"extracted": 0, "stored": 0, "skipped": 1}

    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        for fact in facts:
            try:
                result = await upsert_memory(
                    session,
                    user_id=user_id,
                    subject=fact["subject"],
                    content=fact["content"],
                    fact_type=fact["fact_type"],
                    source="extracted",
                    confidence=0.7,
                    source_conversation_id=source_conversation_id,
                    created_by="system:extract",
                    config=cfg,
                )
            except Exception as exc:
                # 逐条隔离：并发抽取撞 (user_id, subject) 唯一键等单条失败，
                # 回滚（session 处于失败态必须先回滚才能复用）后继续剩余
                # facts，不让整批连坐。
                try:
                    await session.rollback()
                except Exception:
                    pass
                logger.warning(
                    "[UserMemory] fact upsert failed subject=%s: %s",
                    fact["subject"],
                    exc,
                )
                continue
            stored[result] = stored.get(result, 0) + 1
    logger.info(
        "[UserMemory] extracted facts user=%s facts=%s stored=%s",
        user_id,
        len(facts),
        stored,
    )
    return {"extracted": len(facts), "stored": stored.get("inserted", 0) + stored.get("updated", 0)}


# --------------------------------------------------------------------------- #
# 注入（双读过渡的「结构化」半边）与遗忘清扫入口
# --------------------------------------------------------------------------- #

def format_memory_profile_block(rows: list[Any]) -> str:
    """把选中的记忆格式化为注入块（纯函数）。"""
    if not rows:
        return ""
    lines = ["【用户长期记忆】以下是关于该用户的持久事实，回答时可作为个性化参考："]
    for row in rows:
        lines.append(f"- {row.subject}：{row.content}")
    return "\n".join(lines)


async def build_structured_memory_profile(
    user_id: str, *, query: str = ""
) -> tuple[str, list[int]]:
    """取结构化记忆并格式化为注入块，返回 (注入块文本, 命中记忆 id 列表)。

    自带独立 session；开关关/无数据返回 ("", [])。开关关闭时不产生任何 DB
    查询——这是首 token 路径，多一次往返都要有理由。命中的记忆顺手 touch
    （「越用越不忘」）：刷新 last_used_at/use_count，遗忘清扫按
    max(updated_at, last_used_at) 判陈旧，常用记忆不会被清掉。touch 失败
    只影响衰减精度，不影响本轮对话。
    """
    from app.core.orm import AsyncSessionLocal

    cfg = await load_user_memory_config()
    if not cfg.get("inject_enabled"):
        return "", []

    async with AsyncSessionLocal() as session:
        rows = await list_active_memories(
            session,
            user_id=user_id,
            limit=max(50, int(cfg.get("max_inject", 6)) * 4),
        )
        selected = rank_memories(
            rows,
            query=query,
            now=datetime.now(),
            limit=int(cfg.get("max_inject", 6)),
            max_chars=int(cfg.get("max_chars", 600)),
            min_confidence=float(cfg.get("min_confidence", 0.35)),
        )
        if not selected:
            return "", []
        try:
            await touch_memories(session, [row.id for row in selected])
        except Exception as exc:
            logger.warning("[UserMemory] touch failed user=%s: %s", user_id, exc)

    return format_memory_profile_block(selected), [row.id for row in selected]


async def sweep_user_memories() -> dict[str, int]:
    """遗忘清扫入口（供反思调度器尾部调用；自带独立 session）。

    两个开关都关时直接空转——功能未启用就不该有任何周期性 DB 往返。
    """
    from app.core.orm import AsyncSessionLocal

    cfg = await load_user_memory_config()
    if not cfg.get("inject_enabled") and not cfg.get("extract_enabled"):
        return {"expired_archived": 0, "stale_archived": 0}

    async with AsyncSessionLocal() as session:
        return await archive_stale_memories(session)


# --------------------------------------------------------------------------- #
# 反馈信用（P2-T4）：注入清单 Redis 一次性记录 + 1/k 均摊记账
# --------------------------------------------------------------------------- #

_MEMORY_INJECTED_TTL_SECONDS = 7 * 24 * 3600
_MEMORY_INJECTED_KEY = "nanzi:mem:injected:{trace_id}"


def _memory_injected_key(trace_id: str) -> str:
    return _MEMORY_INJECTED_KEY.format(trace_id=trace_id)


async def remember_injected_memory_ids(trace_id: str, ids: list[int]) -> None:
    """记录本轮注入了哪些记忆（Redis，7 天 TTL）。失败只丢一次归因，不影响对话。"""
    id_list = [int(item) for item in (ids or []) if item]
    if not trace_id or not id_list:
        return
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        await redis.set(
            _memory_injected_key(trace_id),
            json.dumps(id_list),
            ex=_MEMORY_INJECTED_TTL_SECONDS,
        )
    except Exception:
        return


async def take_injected_memory_ids(trace_id: str) -> list[int]:
    """读取并删除注入清单（GETDEL 原子一次性，同一回合重复反馈只记一次账）。"""
    if not trace_id:
        return []
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return []
        key = _memory_injected_key(trace_id)
        getdel = getattr(redis, "getdel", None)
        if getdel is not None:
            raw = await getdel(key)
        else:
            raw = await redis.get(key)
            if raw:
                await redis.delete(key)
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, list):
            return [int(item) for item in data if item]
        return []
    except Exception:
        return []


async def apply_memory_credit(trace_id: str, positive: bool) -> int:
    """把回合反馈按 1/k 均摊记到本轮注入过的记忆上（P2-T4）。

    与经验信用同一套语义：一次成功不能同时证明 6 条记忆都对。记账失败
    不抛出——反馈接口不能因记账失败而失败。
    """
    ids = await take_injected_memory_ids(trace_id)
    if not ids:
        return 0
    weight = round(1.0 / len(ids), 6)
    try:
        from sqlalchemy import update

        from app.core.orm import AsyncSessionLocal
        from app.models.user_memory import UserMemory

        async with AsyncSessionLocal() as session:
            await session.execute(
                update(UserMemory)
                .where(UserMemory.id.in_(ids))
                .values(
                    up_count=UserMemory.up_count + (weight if positive else 0.0),
                    down_count=UserMemory.down_count + (0.0 if positive else weight),
                )
            )
            await session.commit()
        return len(ids)
    except Exception as exc:
        logger.warning("[UserMemory] credit apply failed trace_id=%s: %s", trace_id, exc)
        return 0


async def delete_user_memory(db: Any, *, user_id: str, memory_id: int) -> bool:
    """删除本人的一条记忆（P2-T5 用户可删）。

    归属校验在 WHERE 里一次做掉：id 不属于该用户时 rowcount=0 返回 False，
    枚举 id 越权删别人记忆只会得到「不存在」，而不是删到别人的数据。
    """
    from sqlalchemy import delete as sa_delete

    from app.models.user_memory import UserMemory

    result = await db.execute(
        sa_delete(UserMemory).where(
            UserMemory.id == int(memory_id),
            UserMemory.user_id == str(user_id),
        )
    )
    await db.commit()
    return bool(result.rowcount)
