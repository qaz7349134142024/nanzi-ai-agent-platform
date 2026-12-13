"""离线反思：从一轮轨迹里提炼「做法的经验」，写成草稿待审。

与摘要生成的关键区别：
- 摘要记录「发生了什么」——事实，属于 L2 情景记忆；
- 反思提炼「下次该怎么做」——方法，属于 L3 语义记忆。

提示词必须把这条界线讲死，否则模型只会复述答案（"上月销售额是 120 万"），
产出的"经验"没有任何复用价值，还会把事实污染进经验库。

反回声室：注入过经验的轨迹不参与反思。否则系统会把自己注入的内容当作成功
依据再提炼一次，形成自我强化。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 允许的场景取值，与检索侧的 scene 对齐。
ALLOWED_SCENES = frozenset({"assistant", "knowledge", "data", "law", "report", "issue"})

#: 经验正文的长度上限，防止单条经验挤爆注入预算。
MAX_DECISION_CHARS = 400
MAX_PATTERN_CHARS = 200

REFLECTION_SYSTEM_PROMPT = """你是对话系统的经验提炼器。给定一轮真实对话轨迹（用户问题、工具调用、最终回答、用户反馈），判断这一轮是否包含「下次可复用的做法」。

判断标准：
- 只有「换一个同类问题，照这个做法能做得更好」时才值得提炼；
- 答案里的事实、数字、结论都不是做法，绝对不要写进 decision；
- 简单问答、闲聊、没有方法的轮次，返回 {"valuable": false}；
- scene 只能是以下之一：assistant（通用）/ knowledge（文档检索）/ data（数据查证）/
  law（法规条款查询）/ report（报告与材料撰写）/ issue（疑点与风险识别）；
- query_pattern 保留**业务核心词**，去掉具体时间、地区、人名、数值，写成
  「非税收入总额统计」这样能与真实问句直接比对的形式。**不要用 <年份><地区> 这类
  占位符**：检索靠词面重合，占位符会让提炼出的经验永远匹配不上（实测四条问句全部
  未命中），泛化反而成了不可见。

输出严格 JSON，不要 markdown 代码块，二选一：
{"valuable": true, "scene": "assistant|knowledge|data", "intent": "简短意图归类", "query_pattern": "归一化问题模式", "decision": {"steps": "1-3 句可执行做法"}, "outcome": "本轮结果一句话"}
{"valuable": false}
"""


# 归一化与指纹统一由 experience_service 提供：去重（指纹）与检索必须共用同一套
# 归一化规则，两处各写一份迟早会出现「查重按 A 口径、检索按 B 口径」。
# 这里 re-export 以保持既有导入路径可用。
from app.services.ai.experience_service import (  # noqa: F401
    compute_fingerprint,
    normalize_query_pattern,
)


def should_reflect(
    *,
    has_feedback: bool,
    tool_call_count: int,
    experience_injected: bool,
    status: str = "success",
) -> bool:
    """是否值得对这一轮做反思。

    - 注入过经验的轮次直接跳过：防止把自己的注入当成成功依据再提炼；
    - 需要显式反馈或至少一次工具调用：否则多半是闲聊，没有做法可提炼；
    - 失败的轮次不提炼：失败往往是环境或权限问题，学到的"经验"是错的。
    """
    if experience_injected:
        return False
    if str(status or "").lower() != "success":
        return False
    return bool(has_feedback) or int(tool_call_count or 0) > 0


def build_reflection_messages(trace: dict[str, Any]) -> list[Any]:
    """构造反思请求消息。轨迹字段缺失时降级为空串，不抛错。"""
    from app.services.ai.runtime.agentscope.messages import RuntimeContentBlock, RuntimeMessage

    lines = [
        f"用户问题：{trace.get('query') or ''}",
        f"路由场景：{trace.get('scene') or trace.get('turn_kind') or 'assistant'}",
        f"用户反馈：{trace.get('feedback') or '无'}",
    ]

    tool_steps = trace.get("tool_steps") or []
    if tool_steps:
        lines.append("工具调用序列：")
        for index, step in enumerate(tool_steps[:12], 1):
            lines.append(f"  {index}. {step}")
    else:
        lines.append("工具调用序列：无")

    lines.append(f"最终回答：{str(trace.get('summary') or '')[:1500]}")

    return [
        RuntimeMessage(
            role="system",
            content=[RuntimeContentBlock(type="text", text=REFLECTION_SYSTEM_PROMPT)],
        ),
        RuntimeMessage(
            role="user",
            content=[RuntimeContentBlock(type="text", text="\n".join(lines))],
        ),
    ]


def parse_reflection_payload(raw: str) -> Optional[dict[str, Any]]:
    """解析模型输出，返回规范化后的经验；不值得提炼时返回 None。

    模型常把 JSON 包在 ```json 里，或前后带解释语，所以要求它严格只输出 JSON 会
    显著提高失败率。但也不能用 ``\\{[\\s\\S]*\\}`` 一把抓：贪婪匹配会从第一个 ``{``
    吃到最后一个 ``}``，一旦模型在 JSON 后补了说明文字或给了两个对象，整段就再也
    解析不出来。这里对每个 ``{`` 起点做一次「从这里开始能解出完整对象吗」的尝试，
    取第一个成功的。
    """
    text = str(raw or "").strip()
    if not text:
        return None

    decoder = json.JSONDecoder()
    data: Any = None
    fallback: Any = None
    for match in re.finditer(r"\{", text):
        try:
            candidate, _end = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if not isinstance(candidate, dict):
            continue
        # 模型常在正式答案前先给一个「格式示例」，那也是合法 JSON。用 valuable 键
        # 区分「答案」与「示例」：只有答案才带这个字段。
        if "valuable" in candidate:
            data = candidate
            break
        if fallback is None:
            fallback = candidate
    if data is None:
        data = fallback
    if data is None or not data.get("valuable"):
        return None

    scene = str(data.get("scene") or "assistant").strip().lower()
    if scene not in ALLOWED_SCENES:
        scene = "assistant"

    pattern = normalize_query_pattern(data.get("query_pattern") or "")
    decision = data.get("decision")
    if isinstance(decision, str):
        decision = {"steps": decision}
    if not isinstance(decision, dict) or not decision:
        return None

    # 只保留标量/列表值，避免模型塞进嵌套对象把 JSON 列撑爆
    cleaned_decision: dict[str, Any] = {}
    for key, value in decision.items():
        if isinstance(value, (str, int, float, bool)):
            cleaned_decision[str(key)] = str(value)[:MAX_DECISION_CHARS]
        elif isinstance(value, list):
            cleaned_decision[str(key)] = [str(item)[:200] for item in value[:10]]
    if not cleaned_decision:
        return None

    return {
        "scene": scene,
        "intent": str(data.get("intent") or "")[:128],
        "query_pattern": pattern,
        "decision": cleaned_decision,
        "outcome": str(data.get("outcome") or "")[:1000],
    }


async def load_trace_snapshot(trace_id: str) -> Optional[dict[str, Any]]:
    """组装一轮轨迹，供反思使用。

    取三样东西：问题与回答（历史表）、工具调用序列（轨迹表）、本轮是否注入过经验
    （Redis 标记，只读不消费——消费是信用分配的事，这里不能抢）。
    轨迹表可能很大，工具步骤只取前 50 条、每条截断，反思不需要完整输入。
    """
    from sqlalchemy import select

    from app.core.orm import AsyncSessionLocal
    from app.models.audit import AgentExecutionHistory, AgentExecutionTrace

    async with AsyncSessionLocal() as session:
        history = (
            await session.execute(
                select(AgentExecutionHistory).where(AgentExecutionHistory.trace_id == trace_id)
            )
        ).scalars().first()
        if history is None:
            return None

        steps = (
            await session.execute(
                select(AgentExecutionTrace)
                .where(AgentExecutionTrace.trace_id == trace_id)
                .order_by(AgentExecutionTrace.step_number)
                .limit(50)
            )
        ).scalars().all()

    tool_steps = []
    for step in steps:
        tool_name = getattr(step, "tool_name", None)
        if not tool_name:
            continue
        payload = str(getattr(step, "tool_input", "") or "")[:200]
        tool_steps.append(f"{tool_name}({payload})")

    from app.services.ai.experience_service import has_injection_record

    return {
        "trace_id": trace_id,
        "query": getattr(history, "query", "") or "",
        "summary": getattr(history, "summary", "") or "",
        "feedback": getattr(history, "feedback", None),
        "status": getattr(history, "status", "success") or "success",
        "scene": "assistant",
        "tool_steps": tool_steps,
        "injected": await has_injection_record(trace_id),
    }


async def reflect_trace(trace_id: str, *, force: bool = False) -> dict[str, Any]:
    """对某个 trace 执行一次反思（供手动接口与后续调度复用）。

    ``force=True`` 可绕过策略判定，用于人工验证或补提炼，但**绕不过反回声室**的
    数据事实——注入过经验的轨迹即使强制也会被 LLM 读到被污染的内容，所以 force
    只跳过「无反馈/无工具」这类保守门槛，不跳过注入检查。
    """
    snapshot = await load_trace_snapshot(trace_id)
    if snapshot is None:
        return {"stored": False, "reason": "trace_not_found", "experience_id": None}

    if snapshot["injected"]:
        return {"stored": False, "reason": "skipped_injected_trace", "experience_id": None}

    if not force and not should_reflect(
        has_feedback=bool(snapshot["feedback"]),
        tool_call_count=len(snapshot["tool_steps"]),
        experience_injected=snapshot["injected"],
        status=snapshot["status"],
    ):
        return {"stored": False, "reason": "skipped_by_policy", "experience_id": None}

    return await reflect_and_store(snapshot)


async def reflect_and_store(
    trace: dict[str, Any],
    *,
    db: Any = None,
    tenant_scope: str = "default",
) -> dict[str, Any]:
    """对一轮轨迹做反思，值则落库为草稿。

    返回 ``{"stored": bool, "reason": str, "experience_id": str | None}``。
    任何异常都不抛出：这是后台增益任务，失败只意味着少一条经验。
    """
    from app.core.llm.client import get_llm_async
    from app.services.ai.runtime.agentscope.chat import chat_client_from_handle

    if not trace or not str(trace.get("query") or "").strip():
        return {"stored": False, "reason": "empty_trace", "experience_id": None}

    # 成本预算（P4-T4）：调用前查门禁，成功后记账。超限跳过是正常路径而非
    # 错误——本轮少沉淀一条经验，预算恢复后自然继续。
    from app.services.ai.evolution_budget_service import check_llm_budget, record_llm_spend

    budget = await check_llm_budget()
    if not budget.get("allowed"):
        logger.info(
            "[Reflection] LLM budget exhausted (%s), skip reflection", budget.get("reason")
        )
        return {"stored": False, "reason": "budget_exhausted", "experience_id": None}

    try:
        llm = await get_llm_async(streaming=False, temperature=0.2)
        if not llm:
            return {"stored": False, "reason": "llm_unavailable", "experience_id": None}
        chat_client = chat_client_from_handle(llm)
        raw = await chat_client.generate_text(build_reflection_messages(trace))
        await record_llm_spend()
    except Exception as exc:
        logger.warning("[Reflection] llm call failed: %s", exc)
        return {"stored": False, "reason": f"llm_error: {exc}", "experience_id": None}

    payload = parse_reflection_payload(raw)
    if not payload:
        return {"stored": False, "reason": "not_valuable", "experience_id": None}
    if not payload["query_pattern"]:
        return {"stored": False, "reason": "empty_pattern", "experience_id": None}

    try:
        return await _store_experience(payload, db=db, tenant_scope=tenant_scope)
    except Exception as exc:
        logger.warning("[Reflection] store failed: %s", exc)
        return {"stored": False, "reason": f"store_error: {exc}", "experience_id": None}


async def _store_experience(
    payload: dict[str, Any],
    *,
    db: Any,
    tenant_scope: str,
) -> dict[str, Any]:
    import uuid

    from sqlalchemy import select

    from app.models.experience import Experience
    from app.services.ai.experience_service import compute_confidence

    async def _run(session: Any) -> dict[str, Any]:
        from sqlalchemy import or_, select

        from app.models.experience import Experience
        from app.services.ai.experience_service import compute_confidence

        fingerprint = compute_fingerprint(payload["scene"], payload["query_pattern"])
        # 新行按指纹匹配；存量行没有指纹，仍用原文兜底（指纹不回填，因为归一化
        # 规则在 Python 侧，SQL 复现不了）。
        match_conditions = [
            Experience.scene == payload["scene"],
            Experience.tenant_scope == tenant_scope,
        ]
        if fingerprint:
            match_conditions.append(
                or_(
                    Experience.fingerprint == fingerprint,
                    Experience.query_pattern == payload["query_pattern"],
                )
            )
        else:
            match_conditions.append(Experience.query_pattern == payload["query_pattern"])

        existing = (
            await session.execute(select(Experience).where(*match_conditions))
        ).scalars().first()
        if existing is not None:
            if existing.decision == payload["decision"]:
                return {"stored": False, "reason": "duplicate", "experience_id": str(existing.id)}
            # 同模式但做法不同：静默判重会丢掉可能更好的做法，直接覆盖又会抹掉已审核
            # 的结论。标为 conflict 交人工判断，不自动写入。
            return {"stored": False, "reason": "conflict", "experience_id": str(existing.id)}

        row = Experience(
            id=str(uuid.uuid4()),
            scene=payload["scene"],
            intent=payload["intent"],
            query_pattern=payload["query_pattern"],
            fingerprint=fingerprint or None,
            decision=payload["decision"],
            outcome=payload["outcome"],
            feedback_type="up",
            confidence=compute_confidence(0, 0),
            status="draft",
            tenant_scope=tenant_scope,
            created_by="system:auto",
        )
        session.add(row)
        await session.commit()
        return {"stored": True, "reason": "ok", "experience_id": row.id}

    if db is not None:
        return await _run(db)
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        return await _run(session)
