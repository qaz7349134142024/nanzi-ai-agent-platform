"""经验效果度量（P4-T1 看板的数据层）。

对照组已经埋好（会话哈希分流、确定性可重算），但没有统计就永远回答不了
「注入到底有没有让回答变好」。这里把四个数一次算齐：

- **注入率**：注入了经验的轮次占比。低于预期先查沉淀链路（反思任务、审核队列），
  不要调阈值；
- **处理组 vs 对照组正反馈率**：注入是否有效的直接判据。只有处理组显著高于对照组
  才算有效；两者接近说明经验没起作用，先怀疑提炼质量；
- **经验库健康度**：各状态计数 + 过期条数，反映沉淀与退场是否平衡；
- **反思抽检不合格率**：反思自动产出的经验被人工驳回的比例——这是反思提示词
  调优的唯一客观依据（§9-2），没有它反思质量就是盲飞。

样本上限 5000 行：按时间窗取最近数据足够代表，也避免看板把大表扫穿。
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_LIMIT = 5000

_FEEDBACK_VALUES = ("up", "down")


def _up_rate(rows: list[Any]) -> Optional[float]:
    """正反馈率；无样本返回 None（不返回 0，避免「没数据」被画成 0%）。"""
    feedback_rows = [r for r in rows if r.feedback in _FEEDBACK_VALUES]
    if not feedback_rows:
        return None
    ups = sum(1 for r in feedback_rows if r.feedback == "up")
    return round(ups / len(feedback_rows), 4)


async def get_experience_metrics(
    db: Any,
    *,
    start: datetime,
    end: datetime,
    username: Optional[str] = None,
    sample_limit: int = DEFAULT_SAMPLE_LIMIT,
) -> dict[str, Any]:
    """一次算齐看板需要的全部指标。"""
    from sqlalchemy import desc, select

    from app.models.audit import AgentExecutionHistory
    from app.models.experience import Experience
    from app.services.ai.ab_judgment_service import judge_ab
    from app.services.ai.experience_service import (
        is_control_group,
        is_stale,
        load_injection_config,
    )

    config = await load_injection_config()
    control_ratio = float(config.get("control_ratio", 0.0) or 0.0)

    filters = [
        AgentExecutionHistory.created_at >= start,
        AgentExecutionHistory.created_at <= end,
    ]
    if username:
        filters.append(AgentExecutionHistory.username == username)

    rows = (
        await db.execute(
            select(
                AgentExecutionHistory.trace_id,
                AgentExecutionHistory.conversation_id,
                AgentExecutionHistory.feedback,
                AgentExecutionHistory.injected_experience_ids,
                AgentExecutionHistory.feedback_source,
                AgentExecutionHistory.feedback_reason_codes,
            )
            .where(*filters)
            .order_by(desc(AgentExecutionHistory.created_at))
            .limit(max(1, int(sample_limit or DEFAULT_SAMPLE_LIMIT)))
        )
    ).all()

    total = len(rows)
    injected = [r for r in rows if r.injected_experience_ids]
    # 对照组 = 未注入 + 按会话哈希落在对照组。两者都不满足的（开关关闭期间或
    # 旧数据）不计入任何一组，否则会把「从未参与实验」的轮次混进对照基线。
    control_feedback = [
        r
        for r in rows
        if r.feedback in _FEEDBACK_VALUES
        and not r.injected_experience_ids
        and is_control_group(r.conversation_id, ratio=control_ratio)
    ]
    injected_feedback = [r for r in injected if r.feedback in _FEEDBACK_VALUES]

    treatment_rate = _up_rate(injected_feedback)
    control_rate = _up_rate(control_feedback)
    uplift = (
        round(treatment_rate - control_rate, 4)
        if treatment_rate is not None and control_rate is not None
        else None
    )

    # --- 经验库健康度 ---
    exp_rows = (
        await db.execute(
            select(
                Experience.status,
                Experience.use_count,
                Experience.updated_at,
                Experience.created_by,
            )
        )
    ).all()

    status_counts = Counter(str(r.status or "") for r in exp_rows)
    stale_count = sum(
        1
        for r in exp_rows
        if r.status == "approved"
        and is_stale(use_count=r.use_count or 0.0, updated_at=r.updated_at)
    )
    auto_rows = [r for r in exp_rows if str(r.created_by or "") == "system:auto"]
    auto_reviewed = sum(1 for r in auto_rows if str(r.status or "") in ("approved", "rejected", "archived"))
    auto_rejected = sum(1 for r in auto_rows if str(r.status or "") == "rejected")

    # --- 信号构成（A4）：显式/隐式推断/纯系统三档，加系统信号按原因码分解 ---
    # 口径：explicit 含 source 为空的老数据（source 列上线前的反馈都是用户点的）；
    # implicit = 用户动作触发的自动归因；system = 离线扫表推断的纯系统信号。
    feedback_rows_all = [r for r in rows if r.feedback in _FEEDBACK_VALUES]
    source_counts = Counter(
        "explicit"
        if not (r.feedback_source or "").strip()
        else str(r.feedback_source).strip().lower()
        for r in feedback_rows_all
    )
    system_by_code = Counter()
    for r in feedback_rows_all:
        if str(r.feedback_source or "").strip().lower() != "system":
            continue
        codes = r.feedback_reason_codes
        if isinstance(codes, str):
            try:
                codes = json.loads(codes)
            except Exception:
                codes = []
        if isinstance(codes, list):
            for code in codes:
                if isinstance(code, str) and code:
                    system_by_code[code] += 1

    return {
        "window": {"start": start.isoformat(), "end": end.isoformat(), "sampled": total},
        "injection": {
            "injection_rate": round(len(injected) / total, 4) if total else 0.0,
            "injected_turns": len(injected),
            "total_turns": total,
        },
        "effect": {
            "treatment_up_rate": treatment_rate,
            "control_up_rate": control_rate,
            "uplift": uplift,
            "treatment_feedback_turns": len(injected_feedback),
            "control_feedback_turns": len(control_feedback),
            "control_ratio": control_ratio,
            "verdict": _verdict(treatment_rate, control_rate),
            # P3-T3 判定自动化：带样本量门槛与 95% CI 的统计判定 + 运营建议。
            # 老前端不认识 judgment 字段会自动忽略，向后兼容。
            "judgment": judge_ab(
                treatment_rate=treatment_rate,
                control_rate=control_rate,
                treatment_n=len(injected_feedback),
                control_n=len(control_feedback),
            ),
        },
        "health": {
            "draft": status_counts.get("draft", 0),
            "approved": status_counts.get("approved", 0),
            "rejected": status_counts.get("rejected", 0),
            "archived": status_counts.get("archived", 0),
            "stale": stale_count,
            "total": len(exp_rows),
        },
        "reflection_quality": {
            "auto_total": len(auto_rows),
            "auto_reviewed": auto_reviewed,
            "auto_rejected": auto_rejected,
            "reject_rate": round(auto_rejected / auto_reviewed, 4) if auto_reviewed else None,
        },
        "signals": {
            "coverage": (
                round(len(feedback_rows_all) / total, 4) if total else 0.0
            ),
            "explicit_count": source_counts.get("explicit", 0),
            "implicit_count": source_counts.get("implicit", 0),
            "system_count": source_counts.get("system", 0),
            "system_by_code": dict(system_by_code),
        },
    }


def _verdict(treatment_rate: Optional[float], control_rate: Optional[float]) -> str:
    """给一个可直接展示的结论，避免看板只给两个百分比还要人工心算。"""
    if treatment_rate is None or control_rate is None:
        return "insufficient_data"
    if treatment_rate - control_rate >= 0.05:
        return "effective"
    if treatment_rate < control_rate:
        return "worse"
    return "no_effect_yet"
