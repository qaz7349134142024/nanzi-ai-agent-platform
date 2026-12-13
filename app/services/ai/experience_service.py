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

import hashlib
import json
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

#: 归一化后的问题模式长度上限。
MAX_PATTERN_CHARS = 200


def normalize_query_pattern(pattern: str) -> str:
    """把问题模式收敛成可比较的形态：去空白、去标点、压到上限。

    去重与检索共用这一份规则，避免「查重按一种口径、检索按另一种」。
    """
    text = re.sub(r"\s+", "", str(pattern or ""))
    text = re.sub(r"[，。、；：？！,.;:?!]", "", text)
    return text[:MAX_PATTERN_CHARS]


def compute_fingerprint(scene: str, query_pattern: str) -> str:
    """去重指纹：``sha1(scene::归一化模式)``。

    用归一化后的模式而不是原文——同一句话换个说法（多个空格、多个逗号）应命中
    同一条经验，否则库里会堆满同一做法的多种表述。归一化后为空时返回空串，
    由调用方决定跳过。
    """
    normalized = normalize_query_pattern(query_pattern)
    if not normalized:
        return ""
    payload = f"{str(scene or '').strip().lower()}::{normalized}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


_PLACEHOLDER = re.compile(r"<[^<>]{0,20}>")


def strip_placeholders(text: str) -> str:
    """去掉 ``<年份>``、``<地区>`` 这类占位符。

    反思产出的模式常把具体值抽象成占位符（泛化性更好），但检索靠词面重合：
    ``<年份><地区>非税收入总额`` 与真实问句「2022年株洲市非税收入总额」几乎不
    重合，提炼出的经验会永远检索不到——泛化反而成了不可见。
    """
    return _PLACEHOLDER.sub("", str(text or ""))


def extract_terms(text: str) -> set[str]:
    """把文本切成用于重合度比较的词集合。占位符先剥掉。"""
    normalized = strip_placeholders(text).lower()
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
    owner_scope: str | None = None,
    top_k: int = 3,
    min_confidence: float = 0.6,
    candidate_limit: int = 200,
) -> list[dict[str, Any]]:
    """检索可注入的经验候选。

    只返回 ``status='approved'`` 的条目：草稿经验必须经人工审核才可进入提示词，
    这条闸门写在这里而不是交给调用方，避免某个新入口忘了传条件。

    ``owner_scope`` 是个人经验边界（架构文档开放问题 3）：传入当前用户标识时，
    「公共经验 + 该用户的个人经验」都可注入；不传（未知用户）只注入公共经验。
    个人经验同样要过 status/confidence/证据数闸门，边界只收窄可见集，不放宽
    任何质量门槛。
    """
    from app.models.experience import Experience

    if not scene or not str(query or "").strip():
        return []

    from sqlalchemy import and_, or_

    evidence = Experience.success_count + Experience.fail_count
    # 置信度门槛对所有人一视同仁：人工背书只豁免「证据数」，**不豁免「置信度」**。
    # 若把 reviewed_at 放在 or 的顶层，一条人审通过后被负反馈拉到 0.4 的经验仍会被
    # 注入——审核背书的是「数据缺失时的判断」，不是「数据变差后仍无条件相信」。
    effective = and_(
        Experience.confidence >= min_confidence,
        or_(
            Experience.reviewed_at.isnot(None),
            evidence >= MIN_EVIDENCE_COUNT,
        ),
    )
    # 过期经验不再注入：生效过但 90 天没有新证据，多半是业务口径变了。
    # use_count=0 的不过滤——它只是还没被用到，与时间无关。
    fresh = or_(
        Experience.use_count <= 0,
        Experience.updated_at >= stale_cutoff(),
    )
    # 个人经验可见性：公共（owner_scope IS NULL）对所有人可见；个人经验只对
    # 归属用户可见。未知用户（未传 owner_scope）只看公共集，fail-closed。
    if owner_scope:
        visibility = or_(
            Experience.owner_scope.is_(None),
            Experience.owner_scope == owner_scope,
        )
    else:
        visibility = Experience.owner_scope.is_(None)

    result = await db.execute(
        select(Experience)
        .where(
            Experience.scene == scene,
            Experience.status == "approved",
            Experience.tenant_scope == tenant_scope,
            effective,
            fresh,
            visibility,
        )
        .order_by(desc(Experience.confidence), desc(Experience.use_count))
        .limit(max(1, candidate_limit))
    )
    rows = result.scalars().all()
    return rank_experiences(query, [_to_payload(row) for row in rows], top_k=top_k)


# --------------------------------------------------------------------------- #
# 注入闸门（P1-T4）
# --------------------------------------------------------------------------- #

#: 注入配置默认值。**默认关闭**：注入会改变提示词内容，属于行为变更，必须由
#: 管理员显式开启；默认打开等于让所有人的对话结果悄悄变化。
DEFAULT_INJECTION_CONFIG: dict[str, Any] = {
    "enabled": False,
    "top_k": 3,
    "min_confidence": 0.6,
    "max_tokens": 800,
    # 对照组占比。默认 0 = 不分组（全量注入）：分组是为了做效果对照，属于实验
    # 行为，不该在没人决定的情况下把一部分用户排除在外。
    "control_ratio": 0.0,
}

#: 对照组分桶数。1000 桶足够表达 0.1% 的精度，且桶内哈希分布均匀。
_CONTROL_BUCKETS = 1000


def is_control_group(conversation_id: str, *, ratio: float) -> bool:
    """按会话哈希确定性地分流：返回 True 表示该会话不注入（对照组）。

    用 sha1 而不是内置 ``hash()``：后者在进程间随机化，服务重启后同一个会话会
    换到另一组，对照数据直接作废。

    按会话而不是按回合分桶：同一会话里时注入时不注入，用户会感到回答质量飘忽，
    而且组内方差变大、更难证明效果。
    """
    try:
        bounded = max(0.0, min(1.0, float(ratio or 0.0)))
    except (TypeError, ValueError):
        bounded = 0.0
    if bounded <= 0.0:
        return False
    if bounded >= 1.0:
        return True
    key = str(conversation_id or "").strip()
    if not key:
        return False

    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    bucket = int(digest[:8], 16) % _CONTROL_BUCKETS
    return bucket < int(round(bounded * _CONTROL_BUCKETS))

# --------------------------------------------------------------------------- #
# 置信度与信用分配（P1-T7）
# --------------------------------------------------------------------------- #

#: 自动生效所需的最小证据数。Beta 后验均值**挡不住**「一次成功」——1/1 的均值是
#: 2/3≈0.67，已经高于 0.6 门槛，所以必须额外要求样本量。
MIN_EVIDENCE_COUNT = 5

#: 自动生效的置信度下限，与注入配置的默认 min_confidence 保持一致。
MIN_AUTO_CONFIDENCE = 0.6

#: 净负证据达到该值即退回草稿，等人工复核。
DEMOTE_NET_NEGATIVE = 3.0

#: 生效过但长期没有新证据的经验视为过期。业务口径会变，旧做法可能已经是错的。
STALE_TTL_DAYS = 90


def stale_cutoff(*, ttl_days: int = STALE_TTL_DAYS, now: Any = None) -> Any:
    """过期判定的时间界限：最后证据早于它即视为长期无新证据。

    显式区分 None 与 0：`ttl_days or DEFAULT` 会把 0 当成「没传」而回退到 90 天，
    调用方传 0 想表达「按最短周期判定」时会得到相反的结果。
    """
    from datetime import datetime, timedelta

    reference = now if isinstance(now, datetime) else datetime.now()
    days = STALE_TTL_DAYS if ttl_days is None else int(ttl_days)
    return reference - timedelta(days=max(1, days))


def is_stale(
    *,
    use_count: float,
    updated_at: Any,
    ttl_days: int = STALE_TTL_DAYS,
    now: Any = None,
) -> bool:
    """经验是否已经过期。

    ``use_count == 0`` 的**不判过期**：它可能只是还没被检索到（场景稀疏、刚建立），
    与时间流逝无关。只有「生效过、后来再没人用」才说明它已经跟不上业务。
    """
    if float(use_count or 0.0) <= 0.0:
        return False
    if updated_at is None:
        return False
    return updated_at < stale_cutoff(ttl_days=ttl_days, now=now)


def compute_confidence(success_count: float, fail_count: float) -> float:
    """Beta(1,1) 先验的后验均值：(1+s)/(2+s+f)。

    相比 s/(s+f)：n=0 时不会除零，且小样本天然被拉回 0.5 附近。
    """
    success = max(0.0, float(success_count or 0.0))
    fail = max(0.0, float(fail_count or 0.0))
    return round((1.0 + success) / (2.0 + success + fail), 4)


def is_auto_effective(
    confidence: float,
    evidence_count: float,
    *,
    manually_reviewed: bool = False,
) -> bool:
    """能否自动进入注入候选（不含 status / scene 等其它门槛）。"""
    if manually_reviewed:
        return True
    return (
        float(evidence_count or 0.0) >= MIN_EVIDENCE_COUNT
        and float(confidence or 0.0) >= MIN_AUTO_CONFIDENCE
    )


def credit_weight(experience_count: int) -> float:
    """一次回合结果分摊给 k 条经验的权重。

    均摊而不是全记：一次成功不能同时证明 5 条经验都对，否则注入得越多涨得越快，
    会激励系统多注入。
    """
    count = int(experience_count or 0)
    return round(1.0 / count, 6) if count > 0 else 0.0


def accumulate_credit(
    success_count: float,
    fail_count: float,
    *,
    positive: bool,
    weight: float,
) -> tuple[float, float]:
    """把一份信用累加到计数上，返回 (success, fail)。"""
    success = max(0.0, float(success_count or 0.0))
    fail = max(0.0, float(fail_count or 0.0))
    share = max(0.0, float(weight or 0.0))
    if positive:
        return round(success + share, 6), fail
    return success, round(fail + share, 6)


def should_demote(success_count: float, fail_count: float) -> bool:
    """净负证据是否已到该退回草稿的程度。

    用「净负值」近似「连续纯负反馈」：只有累计值可用时无法判断严格连续性，
    净负 3 份意味着失败显著多于成功，继续注入的期望收益已经为负。
    """
    success = max(0.0, float(success_count or 0.0))
    fail = max(0.0, float(fail_count or 0.0))
    return (fail - success) >= DEMOTE_NET_NEGATIVE

#: 中文按 2 字符/token 估算，用于把 token 预算折成字符预算。宁可低估预算
#: （实际 token 更少），也不要把上下文挤爆。
_CHARS_PER_TOKEN = 2

#: 经验场景。政府审计人员的实际工作面比「通用 / 知识 / 数据」宽得多：查法规、
#: 写报告、找疑点是三类完全不同的工作，做法不能互相迁移——一条「怎么写整改建议」
#: 的经验注入到「某条例第几条怎么规定」的提问上，只会干扰回答。
ALLOWED_SCENES = frozenset({"assistant", "knowledge", "data", "law", "report", "issue"})

#: turn_kind → 经验场景。assistant 是兜底：general 与未识别类型都归到通用助手。
_SCENE_BY_TURN_KIND = {"knowledge": "knowledge", "data_query": "data"}

#: 关键词 → 业务场景。检索侧不能调用 LLM（会吃首 token 延迟），只能按词面判断；
#: 反思侧由模型给出更准的判定，两侧共用同一套场景枚举。
_SCENE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("law", ("法规", "条例", "办法", "准则", "第几条", "法律责任", "处罚", "依据")),
    ("report", ("写报告", "起草", "撰写", "汇报", "整改", "审计报告", "总结报告", "材料")),
    # 「异常」归 data 而不是 issue：审计语境下用户说「异常」多半是在看指标异动
    # （医保基金支出异常、资金异常流向），属于数据分析；真正的「找问题」用的是
    # 疑点、问题线索、违规、舞弊这些词。「有什么问题」这类问法才是找问题。
    ("issue", ("疑点", "问题线索", "违规", "舞弊", "不合规", "查什么问题", "风险点",
               "有什么问题", "哪些问题", "问题在哪", "存在什么问题")),
    ("data", (
        # 通用取数
        "销售额", "金额", "统计", "查询", "报表", "台账", "明细", "汇总", "多少",
        "占比", "环比", "同比", "合计", "笔数",
        # 审计大数据分析领域
        "财政", "预算", "决算", "国库", "转移支付", "专项资金", "补贴", "拨款",
        "财务", "账务", "凭证", "科目", "余额", "三公经费", "往来款",
        "医保", "社保", "公积金", "缴存", "报销", "结算", "参保",
        "资金流向", "拨付", "疑点数据", "比对", "异常", "分析",
        # 财政非税口径（真实问句里最常见的叫法，缺了会把整类问句判成通用助手）
        "非税", "土地出让金", "出让收入", "罚款", "缴款", "征收", "入库",
        "财政收入", "执收",
    )),
    ("knowledge", ("资料", "文档", "档案", "背景", "记录", "制度文件", "会议纪要", "附件")),
)


def _keyword_scene(turn_decision: Any, user_query: str) -> str:
    """关键词判定，仅作 LLM 不可用时的降级。

    关键词永远只能是兜底：真实问句（「那张单子是谁收的」「看下株洲的票据」）里
    根本没有词表里的字眼，靠词面判断必然漏判，而漏判会让正确场景的经验检索不到。
    """
    text = str(user_query or "")
    if text:
        for scene, words in _SCENE_KEYWORDS:
            if any(word in text for word in words):
                return scene
    kind = str(getattr(turn_decision, "turn_kind", "") or "").strip().lower()
    return _SCENE_BY_TURN_KIND.get(kind, "assistant")


def resolve_experience_scene(turn_decision: Any, *, user_query: str = "") -> str:
    """同步版场景判定（纯关键词）。仅供不依赖 LLM 的旧调用点与降级使用。"""
    return _keyword_scene(turn_decision, user_query)


SCENE_CLASSIFY_PROMPT = """你是政府审计业务的问题分类器。判断用户的提问属于哪一类工作，只输出一个词。

可选值：
- data：数据查询与分析。取数、统计、比对、找指标异动，涵盖财政、财务、医保、
  社保、公积金、非税、土地出让、专项资金等业务库
- law：法规条款查询。问某部法规/条例/准则/办法怎么规定、依据是什么
- report：报告与材料撰写。写审计报告、整改建议、汇报材料、总结
- issue：找问题与风险判断。问有没有疑点、是否存在违规、问题线索
- knowledge：查文档资料。翻项目档案、制度文件、会议纪要、背景材料
- assistant：以上都不是的通用问答或闲聊

区分要点：**问数据本身**（多少、哪些单位、分布、排名）是 data；**问条文规定**
（第几条、怎么规定、依据）是 law。同一个业务领域可以问成两类。

示例：
- 「土地出让金是哪个单位收的」「交警罚款单笔金额分布」→ data
- 「土地出让金管理办法第几条」「非税收入怎么规定的」→ law
- 「这批付款有没有违规」→ issue

只输出场景名本身，不要标点、不要解释。"""

#: 场景判定结果的缓存时间。同一个问题反复出现时不必每次都问模型。
_SCENE_CACHE_TTL_SECONDS = 7 * 24 * 3600
_SCENE_CACHE_KEY = "nanzi:exp:scene:{digest}"


def _scene_cache_key(user_query: str, scene: str) -> str:
    digest = hashlib.sha1(
        f"{scene}::{normalize_query_pattern(user_query)}".encode("utf-8")
    ).hexdigest()
    return _SCENE_CACHE_KEY.format(digest=digest)


async def _get_cached_scene(user_query: str) -> str:
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return ""
        value = await redis.get(_scene_cache_key(user_query, ""))
        scene = str(value or "").strip().lower()
        return scene if scene in ALLOWED_SCENES else ""
    except Exception:
        return ""


async def _cache_scene(user_query: str, scene: str) -> None:
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        await redis.set(
            _scene_cache_key(user_query, ""), scene, ex=_SCENE_CACHE_TTL_SECONDS
        )
    except Exception:
        return


async def classify_scene_with_llm(user_query: str) -> str:
    """用模型判断场景；不可用或解析失败时返回空串，由调用方降级。"""
    text = str(user_query or "").strip()
    if not text:
        return ""
    try:
        from app.core.llm.client import get_llm_async
        from app.services.ai.runtime.agentscope.chat import chat_client_from_handle
        from app.services.ai.runtime.agentscope.messages import (
            RuntimeContentBlock,
            RuntimeMessage,
        )

        llm = await get_llm_async(streaming=False, temperature=0.0)
        if not llm:
            return ""
        client = chat_client_from_handle(llm)
        raw = await client.generate_text(
            [
                RuntimeMessage(
                    role="system",
                    content=[RuntimeContentBlock(type="text", text=SCENE_CLASSIFY_PROMPT)],
                ),
                RuntimeMessage(
                    role="user",
                    content=[RuntimeContentBlock(type="text", text=text[:500])],
                ),
            ]
        )
    except Exception:
        return ""

    answer = str(raw or "").strip().lower()
    # 只认枚举值本身：模型偶尔会带上解释，取第一个出现的合法场景名。
    for scene in ("data", "law", "report", "issue", "knowledge", "assistant"):
        if scene in answer:
            return scene
    return ""


async def resolve_experience_scene_async(
    turn_decision: Any, *, user_query: str = ""
) -> str:
    """场景判定主入口：**缓存优先（AI 判过的），未命中用关键词，绝不在此调模型**。

    实测：真实模型判一次场景要 1~14 秒（即使登记时关了 thinking，AgentScope 的
    openai provider 未必透传该参数）。放在对话路径上等于每轮多几秒首 token 延迟，
    这在对话场景不可接受。

    所以改成离线学习：检索路径只读缓存与关键词（零延迟），模型校准由
    反思扫描任务（每日）批量完成并写缓存。首日可能用关键词判得不准，
    次日起逐步以模型结果为准——这正是「越用越准」应有的形态：学习在后台，
    用户在对话里感知不到成本。
    """
    text = str(user_query or "").strip()
    if not text:
        return _keyword_scene(turn_decision, "")

    cached = await _get_cached_scene(text)
    if cached:
        return cached
    return _keyword_scene(turn_decision, text)


async def calibrate_scene_offline(user_query: str) -> str:
    """离线校准：问模型并把结果写进缓存。供反思扫描与维护任务调用。"""
    text = str(user_query or "").strip()
    if not text:
        return ""
    existing = await _get_cached_scene(text)
    if existing:
        return existing
    scene = await classify_scene_with_llm(text)
    if scene:
        await _cache_scene(text, scene)
    return scene


def normalize_injection_config(raw: Any) -> dict[str, Any]:
    """把配置值收敛成可用配置；非法项逐项回退默认，而不是整份丢弃。

    配置来自 KV 表，可能被手工改坏（写成字符串、字段拼错）。逐项回退能保证
    即使只有一项写错，其余设置仍然生效。
    """
    config = dict(DEFAULT_INJECTION_CONFIG)
    data = raw
    if isinstance(raw, str):
        if not raw.strip():
            return config
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return config
    if not isinstance(data, dict):
        return config

    enabled = data.get("enabled")
    if isinstance(enabled, bool):
        config["enabled"] = enabled
    for key in ("top_k", "max_tokens"):
        value = data.get(key)
        if isinstance(value, (int, float)) and value > 0:
            config[key] = int(value)
    confidence = data.get("min_confidence")
    if isinstance(confidence, (int, float)):
        config["min_confidence"] = max(0.0, min(1.0, float(confidence)))
    control = data.get("control_ratio")
    if isinstance(control, (int, float)):
        config["control_ratio"] = max(0.0, min(1.0, float(control)))
    return config


def _render_value(value: Any) -> str:
    if isinstance(value, (str, int, float)):
        return str(value)
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return ""


def _render_block(item: dict[str, Any]) -> str:
    """渲染单条经验；无法渲染时返回空串。"""
    decision = item.get("decision")
    rendered = ""
    if isinstance(decision, dict):
        parts = [
            f"{key}: {_render_value(value)}"
            for key, value in decision.items()
            if _render_value(value)
        ]
        rendered = "；".join(parts)
    elif isinstance(decision, str):
        rendered = decision.strip()
    if not rendered:
        return ""

    pattern = str(item.get("query_pattern") or "").strip()
    header = f"- 同类问题「{pattern}」的既往做法" if pattern else "- 既往做法"
    return f"{header}：{rendered}"


def select_within_budget(
    experiences: Iterable[dict[str, Any]],
    *,
    max_tokens: int = DEFAULT_INJECTION_CONFIG["max_tokens"],
) -> list[dict[str, Any]]:
    """返回预算内**实际会被渲染**的条目（保持原顺序，超限即停）。

    信用分配必须按这个结果取 ID：若按检索结果取，预算只放得下 1 条时会返回 3 个
    ID，记账分母被虚增，没进提示词的经验也被记了账——那是纯噪声证据。
    """
    budget = max(0, int(max_tokens)) * _CHARS_PER_TOKEN
    selected: list[dict[str, Any]] = []
    used = 0
    for item in experiences or []:
        block = _render_block(item)
        if not block:
            continue
        if used + len(block) > budget:
            break
        selected.append({**item, "_block": block})
        used += len(block)
    return selected


def _render_suffix(selected: list[dict[str, Any]]) -> str:
    if not selected:
        return ""
    body = "\n".join(str(item.get("_block") or "") for item in selected).strip()
    if not body:
        return ""
    return (
        "以下经验来自你此前在同一类问题上的成功做法，供参考（与当前事实冲突时以事实为准）：\n"
        + body
    )


def format_experience_suffix(
    experiences: Iterable[dict[str, Any]],
    *,
    max_tokens: int = DEFAULT_INJECTION_CONFIG["max_tokens"],
) -> str:
    """把经验渲染成提示词片段。

    超预算时**整条丢弃**而不是截断半句：半句经验比没有经验更危险，模型会按残缺
    的口径执行。
    """
    return _render_suffix(select_within_budget(experiences, max_tokens=max_tokens))


async def load_injection_config() -> dict[str, Any]:
    """读取注入配置；读取失败一律按默认（关闭）处理。"""
    try:
        from app.services.config_service import ConfigService

        raw = await ConfigService.get("experience_inject_config", "")
    except Exception:
        return dict(DEFAULT_INJECTION_CONFIG)
    return normalize_injection_config(raw)


async def build_experience_injection(
    *,
    turn_decision: Any,
    user_query: str,
    tenant_scope: str = "default",
    owner_scope: str | None = None,
    conversation_id: str = "",
) -> tuple[str, list[str]]:
    """检索 + 渲染，返回 (提示词片段, 注入的经验 ID 列表)。

    ID 列表是信用分配的输入：回合结束后的反馈要按它归因，否则只能「所有经验
    一起涨」。任何异常都降级为不注入且不记录。
    """
    config = await load_injection_config()
    if not config.get("enabled") or not str(user_query or "").strip():
        return "", []

    # 对照组：不注入、也不记录注入清单。清单是记账的前提，不记录就等于这次反馈
    # 不会算到任何经验头上——这正是对照数据需要保持的干净状态。
    if is_control_group(conversation_id, ratio=config.get("control_ratio", 0.0)):
        return "", []

    try:
        from app.core.orm import AsyncSessionLocal

        async with AsyncSessionLocal() as session:
            hits = await search_experiences(
                session,
                scene=await resolve_experience_scene_async(turn_decision, user_query=user_query),
                query=user_query,
                tenant_scope=tenant_scope,
                owner_scope=owner_scope,
                top_k=config["top_k"],
                min_confidence=config["min_confidence"],
            )
    except Exception:
        # 经验注入是增益项，失败绝不能影响本轮对话。
        return "", []

    # 按「预算内实际渲染的条目」取 ID，而不是检索结果：否则记账分母虚增，
    # 没进提示词的经验也会被记上一笔噪声证据。
    selected = select_within_budget(hits, max_tokens=config["max_tokens"])
    text = _render_suffix(selected)
    if not text:
        return "", []
    return text, [str(item["id"]) for item in selected if item.get("id")]


async def build_experience_suffix(
    *,
    turn_decision: Any,
    user_query: str,
    tenant_scope: str = "default",
    owner_scope: str | None = None,
) -> str:
    """只要文本的兼容入口。"""
    text, _ = await build_experience_injection(
        turn_decision=turn_decision,
        user_query=user_query,
        tenant_scope=tenant_scope,
        owner_scope=owner_scope,
    )
    return text


# --------------------------------------------------------------------------- #
# 注入清单的运行时记录（信用分配的前置）
# --------------------------------------------------------------------------- #

#: 注入映射的存活时间。反馈通常在数分钟内到达，7 天足够覆盖「隔天回来补个反馈」；
#: 过期即视为该轮不结账，代价只是少一份证据。
_INJECTED_IDS_TTL_SECONDS = 7 * 24 * 3600
_INJECTED_IDS_KEY = "nanzi:exp:injected:{trace_id}"


def _injected_ids_key(trace_id: str) -> str:
    return _INJECTED_IDS_KEY.format(trace_id=trace_id)


async def has_injection_record(trace_id: str) -> bool:
    """本轮是否注入过经验。

    **只读**：消费清单是信用分配的事，反思这里如果也去取一次，会把本该记账的
    归因吃掉，导致「反思跑了但账没记」。
    """
    if not trace_id:
        return False
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return False
        return bool(await redis.exists(_injected_ids_key(trace_id)))
    except Exception:
        return False


async def remember_injected_ids(trace_id: str, ids: Iterable[str]) -> None:
    """记录本轮注入了哪些经验。失败只丢一次归因，不影响对话。"""
    id_list = [str(item) for item in (ids or []) if item]
    if not trace_id or not id_list:
        return
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        await redis.set(
            _injected_ids_key(trace_id),
            json.dumps(id_list, ensure_ascii=False),
            ex=_INJECTED_IDS_TTL_SECONDS,
        )
    except Exception:
        return


async def take_injected_ids(trace_id: str) -> list[str]:
    """读取并**删除**注入清单（一次性）。

    先删后解析：同一回合若被重复反馈，只有一个调用能拿到归因，天然幂等——
    这比在数据库上加标记更省，也避免「忘记检查标记」导致的重复记账。
    """
    if not trace_id:
        return []
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return []
        key = _injected_ids_key(trace_id)
        # GETDEL 才是原子的：GET + DEL 两步之间，并发的两次反馈会**都**读到同一份
        # 清单并各记一次账，置信度就被刷高了。Redis 6.2+ 才有 GETDEL，低版本回退。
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
        return [str(item) for item in data] if isinstance(data, list) else []
    except Exception:
        return []
