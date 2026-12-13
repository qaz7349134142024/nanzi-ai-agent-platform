"""把多条高置信经验归纳成技能草稿（提案）。

为什么不直接写入技能目录：技能本体是文件系统 + 发布记录（`skill_publications`），
写入要经过格式转换与审核流；而且草稿是否成立取决于经验是否真的积累了足够样本，
先让人看再决定，比自动落盘安全。

所以这里的产出是**提案**：一段可直接粘贴的 SKILL.md 骨架，管理员确认后再走既有的
技能发布流程。这样既不碰已上线的发布链路，也让「经验 → 技能」这一步有人把关。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 少于这么多源经验就不值得归纳：两条还能叫「做法」，一条只能叫「一次经历」。
MIN_SOURCE_EXPERIENCES = 2

#: 单次归纳最多喂入的经验条数，避免提示词过长反而降低归纳质量。
MAX_SOURCE_EXPERIENCES = 10

SKILL_DRAFT_PROMPT = """你在把一批「同一类问题的既往做法」归纳成一份可复用的技能说明。

输入是多条已验证有效的经验（每条含问题模式与做法）。请归纳成一份技能草稿。

要求：
- 只归纳做法，**不要复述任何具体数据、数字或结论**；
- 若经验彼此矛盾，取多数一致的做法，并在 notes 里注明分歧；
- steps 必须可执行（先做什么、再做什么、什么情况下不适用）。

输出严格 JSON，不要 markdown 代码块：
{"name": "技能名（中文，不超过 12 字）",
 "description": "一句话说明解决什么问题",
 "when_to_use": ["适用场景"],
 "steps": ["步骤"],
 "notes": "分歧或边界说明，没有则空串"}
"""


def build_skill_draft_messages(
    experiences: list[dict[str, Any]],
    *,
    scene: str = "",
    intent: str = "",
) -> list[Any]:
    """构造归纳请求。经验内容按「模式 / 做法」逐条列出。"""
    from app.services.ai.runtime.agentscope.messages import RuntimeContentBlock, RuntimeMessage

    lines = [f"场景：{scene or '通用'}｜意图：{intent or '未标注'}", "经验列表："]
    for index, item in enumerate(experiences, 1):
        decision = item.get("decision")
        if isinstance(decision, dict):
            decision_text = "；".join(f"{k}: {v}" for k, v in decision.items())
        else:
            decision_text = str(decision or "")
        lines.append(
            f"{index}. 问题模式：{item.get('query_pattern') or '—'}｜做法：{decision_text[:300]}"
        )

    return [
        RuntimeMessage(
            role="system",
            content=[RuntimeContentBlock(type="text", text=SKILL_DRAFT_PROMPT)],
        ),
        RuntimeMessage(
            role="user",
            content=[RuntimeContentBlock(type="text", text="\n".join(lines))],
        ),
    ]


def parse_skill_draft(raw: str) -> Optional[dict[str, Any]]:
    """解析模型输出。与反思解析同一套思路：容忍围栏与说明文字，优先取带 name 的对象。"""
    text = str(raw or "").strip()
    if not text:
        return None

    decoder = json.JSONDecoder()
    data: Any = None
    for match in re.finditer(r"\{", text):
        try:
            candidate, _end = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if isinstance(candidate, dict) and "name" in candidate and "steps" in candidate:
            data = candidate
            break
    if data is None:
        return None

    name = str(data.get("name") or "").strip()[:32]
    steps = data.get("steps")
    if not isinstance(steps, list):
        steps = [steps] if steps else []
    cleaned_steps = [str(step).strip()[:300] for step in steps if str(step or "").strip()]
    if not name or not cleaned_steps:
        return None

    when_to_use = data.get("when_to_use")
    if not isinstance(when_to_use, list):
        when_to_use = [when_to_use] if when_to_use else []

    return {
        "name": name,
        "description": str(data.get("description") or "").strip()[:200],
        "when_to_use": [str(item).strip()[:100] for item in when_to_use if str(item or "").strip()],
        "steps": cleaned_steps,
        "notes": str(data.get("notes") or "").strip()[:300],
    }


async def select_source_experiences(
    db: Any,
    *,
    scene: str,
    intent: str = "",
    tenant_scope: str = "default",
    min_confidence: float = 0.75,
    limit: int = MAX_SOURCE_EXPERIENCES,
) -> list[dict[str, Any]]:
    """挑出可归纳的源经验：同场景、同意图、已通过、置信度够高。"""
    from sqlalchemy import desc, select

    from app.models.experience import Experience

    conditions = [
        Experience.scene == scene,
        Experience.status == "approved",
        Experience.tenant_scope == tenant_scope,
        Experience.confidence >= min_confidence,
    ]
    if intent:
        conditions.append(Experience.intent == intent)

    rows = (
        await db.execute(
            select(Experience)
            .where(*conditions)
            .order_by(desc(Experience.confidence), desc(Experience.success_count))
            .limit(max(1, min(int(limit or MAX_SOURCE_EXPERIENCES), MAX_SOURCE_EXPERIENCES)))
        )
    ).scalars().all()

    return [
        {
            "id": str(row.id),
            "query_pattern": getattr(row, "query_pattern", ""),
            "decision": getattr(row, "decision", None),
            "confidence": float(getattr(row, "confidence", 0.0) or 0.0),
        }
        for row in rows
    ]


async def propose_skill_draft(
    db: Any,
    *,
    scene: str,
    intent: str = "",
    tenant_scope: str = "default",
) -> dict[str, Any]:
    """生成技能草稿提案。返回 ``{ready, reason, draft, source_count}``。"""
    sources = await select_source_experiences(
        db, scene=scene, intent=intent, tenant_scope=tenant_scope
    )
    if len(sources) < MIN_SOURCE_EXPERIENCES:
        return {
            "ready": False,
            "reason": "not_enough_experiences",
            "draft": None,
            "source_count": len(sources),
        }

    # 成本预算（P4-T4）：管理员触发的提案同样计数——便宜但不是免费，
    # 统一口径才能算出「离线任务今天花了多少次调用」。
    from app.services.ai.evolution_budget_service import check_llm_budget, record_llm_spend

    budget = await check_llm_budget()
    if not budget.get("allowed"):
        logger.info("[SkillDraft] LLM budget exhausted (%s)", budget.get("reason"))
        return {
            "ready": False,
            "reason": "budget_exhausted",
            "draft": None,
            "source_count": len(sources),
        }

    try:
        from app.core.llm.client import get_llm_async
        from app.services.ai.runtime.agentscope.chat import chat_client_from_handle

        llm = await get_llm_async(streaming=False, temperature=0.3)
        if not llm:
            return {
                "ready": False,
                "reason": "llm_unavailable",
                "draft": None,
                "source_count": len(sources),
            }
        chat_client = chat_client_from_handle(llm)
        raw = await chat_client.generate_text(
            build_skill_draft_messages(sources, scene=scene, intent=intent)
        )
        await record_llm_spend()
    except Exception as exc:
        logger.warning("[SkillDraft] llm call failed: %s", exc)
        return {
            "ready": False,
            "reason": f"llm_error: {exc}",
            "draft": None,
            "source_count": len(sources),
        }

    draft = parse_skill_draft(raw)
    if draft is None:
        return {
            "ready": False,
            "reason": "unparsable_draft",
            "draft": None,
            "source_count": len(sources),
        }

    return {
        "ready": True,
        "reason": None,
        "draft": draft,
        "source_count": len(sources),
    }


def render_skill_markdown(draft: dict[str, Any]) -> str:
    """把草稿渲染成 SKILL.md 文本，供管理员直接粘贴。"""
    lines = [f"# {draft.get('name') or '未命名技能'}", ""]
    description = str(draft.get("description") or "").strip()
    if description:
        lines += [description, ""]

    when_to_use = draft.get("when_to_use") or []
    if when_to_use:
        lines += ["## 何时使用", ""]
        lines += [f"- {item}" for item in when_to_use]
        lines.append("")

    lines += ["## 步骤", ""]
    for index, step in enumerate(draft.get("steps") or [], 1):
        lines.append(f"{index}. {step}")
    lines.append("")

    notes = str(draft.get("notes") or "").strip()
    if notes:
        lines += ["## 注意", "", notes, ""]

    return "\n".join(lines).strip() + "\n"
