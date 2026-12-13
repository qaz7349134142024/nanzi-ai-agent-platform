"""心跳复盘（P3-T2）：定时聚合负反馈与工具失败，产出可读复盘报告。

- 聚合口径：负反馈按原因码分布（explicit/implicit/system 三档分列），工具失败
  按工具名聚 TOP，正反馈率环比上一窗口；
- 产物：JSON 报告写入 system_configs KV（heartbeat_review_report），看板接口
  直接读 KV，不重复扫描大表；报告附一段确定性生成的可读摘要（不用 LLM，
  可审计、可复算）；
- 节奏：搭反思调度器的便车（同一周期任务，不新增调度器），自带两层门禁：
  开关（heartbeat_review_enabled，默认关）+ 周节奏（最近报告不足 7 天跳过）。
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 报告与开关的 system_configs KV 键。
REPORT_KEY = "heartbeat_review_report"
ENABLED_KEY = "heartbeat_review_enabled"

#: 周节奏与采样上限：报告窗口 7 天；数据超限按最近优先截断。
REPORT_INTERVAL_DAYS = 7
SAMPLE_LIMIT = 5000
TOP_N = 10

#: 展示用原因码中文文案（单点复用 turn_feedback 的口径）。
_CODE_LABELS_EXPORTED: dict[str, str] = {}


def _code_labels() -> dict[str, str]:
    """延迟取原因码文案映射（避免模块加载期耦合）。"""
    global _CODE_LABELS_EXPORTED
    if not _CODE_LABELS_EXPORTED:
        from app.utils.turn_feedback import REASON_CODE_LABELS

        _CODE_LABELS_EXPORTED = dict(REASON_CODE_LABELS)
    cached = _CODE_LABELS_EXPORTED
    return cached


def _parse_codes(raw: Any) -> list[str]:
    """feedback_reason_codes 列兼容解析（JSON 数组或裸字符串，脏值容错）。"""
    if isinstance(raw, (list, tuple)):
        return [str(c).strip() for c in raw if isinstance(c, str) and c.strip()]
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return []
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return [stripped]
        if isinstance(parsed, list):
            return [str(c).strip() for c in parsed if isinstance(c, str) and c.strip()]
        return [stripped]
    return []


def _normalize_source(raw: Any) -> str:
    """来源三档归一：空值归 explicit（与经验看板同一口径）。"""
    value = str(raw or "").strip().lower()
    return value if value in ("explicit", "implicit", "system") else "explicit"


def aggregate_codes(
    codes_by_source: dict[str, Counter],
    labels: Optional[dict[str, str]] = None,
) -> list[dict[str, Any]]:
    """把「来源 → 原因码计数」聚合成白名单顺序 + 未知追加的展示结构。"""
    labels = labels if labels is not None else _code_labels()
    total: Counter = Counter()
    for counter in codes_by_source.values():
        total.update(counter)
    breakdown = [
        {"code": code, "label": labels.get(code, code), "count": total.get(code, 0)}
        for code in labels
    ]
    for code in total:
        if code not in labels:
            breakdown.append({"code": code, "label": code, "count": total[code]})
    return breakdown


async def aggregate_window(
    db: Any,
    *,
    start: datetime,
    end: datetime,
    sample_limit: int = SAMPLE_LIMIT,
) -> dict[str, Any]:
    """聚合一个时间窗：反馈构成、原因码分布、工具失败 TOP、正反馈率。"""
    from sqlalchemy import case, desc, func, or_, select

    from app.models.audit import AgentExecutionHistory, AgentExecutionTrace

    rows = (
        await db.execute(
            select(
                AgentExecutionHistory.feedback,
                AgentExecutionHistory.feedback_source,
                AgentExecutionHistory.feedback_reason_codes,
                AgentExecutionHistory.agent_id,
            )
            .where(
                AgentExecutionHistory.feedback.in_(("up", "down")),
                AgentExecutionHistory.created_at >= start,
                AgentExecutionHistory.created_at <= end,
            )
            .order_by(desc(AgentExecutionHistory.created_at))
            .limit(max(1, int(sample_limit)))
        )
    ).all()

    up = 0
    down = 0
    source_counts: Counter = Counter()
    codes_by_source: dict[str, Counter] = {"explicit": Counter(), "implicit": Counter(), "system": Counter()}
    down_by_agent: Counter = Counter()
    for row in rows:
        if row.feedback == "up":
            up += 1
            source_counts[_normalize_source(row.feedback_source)] += 1
            continue
        down += 1
        source = _normalize_source(row.feedback_source)
        source_counts[source] += 1
        codes = _parse_codes(row.feedback_reason_codes)
        if not codes:
            codes = ["unlabeled"]
        for code in codes:
            codes_by_source[source][code] += 1
        down_by_agent[str(getattr(row, "agent_id", "") or "unknown")] += 1

    tool_rows = (
        await db.execute(
            select(
                AgentExecutionTrace.tool_name,
                func.count().label("calls"),
                func.sum(
                    case(
                        (or_(AgentExecutionTrace.status != "success", AgentExecutionTrace.status.is_(None)), 1),
                        else_=0,
                    )
                ).label("failures"),
            )
            .where(
                AgentExecutionTrace.tool_name.isnot(None),
                AgentExecutionTrace.created_at >= start,
                AgentExecutionTrace.created_at <= end,
            )
            .group_by(AgentExecutionTrace.tool_name)
            .order_by(desc("failures"), desc("calls"))
        )
    ).all()

    feedback_total = up + down
    up_rate = round(up / feedback_total, 4) if feedback_total else None
    return {
        "feedback_total": feedback_total,
        "up": up,
        "up_rate": up_rate,
        "source_counts": dict(source_counts),
        "codes_by_source": {src: dict(cnt) for src, cnt in codes_by_source.items()},
        "down_by_agent": dict(down_by_agent.most_common(TOP_N)),
        "top_failing_tools": [
            {
                "tool": str(row.tool_name or ""),
                "calls": int(row.calls or 0),
                "failures": int(row.failures or 0),
                "failure_rate": round(float(row.failures or 0) / max(1, int(row.calls or 1)), 4),
            }
            for row in tool_rows
            if int(row.failures or 0) > 0
        ][:TOP_N],
        "sampled": len(rows),
    }


def compute_delta(current: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    """环比：正反馈率变化（pp）与反馈量变化。"""
    cur_rate = current.get("up_rate")
    prev_rate = previous.get("up_rate")
    rate_delta = (
        round(cur_rate - prev_rate, 4)
        if cur_rate is not None and prev_rate is not None
        else None
    )
    return {
        "up_rate_delta": rate_delta,
        "feedback_total_delta": int(current.get("feedback_total", 0))
        - int(previous.get("feedback_total", 0)),
    }


def render_report_summary(report: dict[str, Any]) -> str:
    """确定性可读摘要（不用 LLM）：让人 30 秒读完本周结论。

    换行用 chr(10) 构造，避免转义反斜杠在本环境下的传输风险。
    """
    newline = chr(10)
    current = report.get("current") or {}
    delta = report.get("delta") or {}
    codes = report.get("failure_codes") or []
    tools = report.get("top_failing_tools") or []
    labels_map = _code_labels()

    window = report.get("window") or {}
    lines = [
        "复盘窗口：%s ~ %s" % (str(window.get("start", ""))[:10], str(window.get("end", ""))[:10])
    ]
    up_rate = current.get("up_rate")
    if up_rate is None:
        lines.append("本窗内没有带反馈的轮次，趋势无法计算。")
    else:
        rate_line = "正反馈率 %s%%" % (round(up_rate * 100, 1))
        rate_delta = delta.get("up_rate_delta")
        if rate_delta is not None:
            arrow = "↑" if rate_delta > 0 else ("↓" if rate_delta < 0 else "→")
            rate_line += "（环比 %s %spp）" % (arrow, abs(round(rate_delta * 100, 1)))
        lines.append(rate_line)

    if codes:
        top = codes[0]
        label = labels_map.get(str(top.get("code")), str(top.get("code")))
        lines.append("最主要的失败原因：%s（%s 次）" % (label, top.get("count", 0)))
    else:
        lines.append("本窗内没有带标签的负反馈。")
    if tools:
        tool = tools[0]
        lines.append(
            "失败最集中的工具：%s（失败 %s/%s 次）"
            % (tool.get("tool"), tool.get("failures"), tool.get("calls"))
        )
    else:
        lines.append("本窗内没有工具失败记录。")
    for alert in report.get("drift_alerts") or []:
        lines.append("⚠ %s" % alert.get("message", ""))
    return newline.join(lines)


async def _load_stored_report() -> Optional[dict[str, Any]]:
    """读取已存储的最新报告（KV），解析失败视为无报告。"""
    from app.services.config_service import ConfigService

    raw = await ConfigService.get(REPORT_KEY, "")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


async def run_heartbeat_review(
    *, now: Optional[datetime] = None, force: bool = False
) -> dict[str, Any]:
    """复盘入口：两层门禁 → 双窗聚合 → 落 KV → 返回结果。

    - 开关关闭 → skipped=disabled（零 DB 往返）；
    - 非强制且最近报告不足 7 天 → skipped=fresh_report；
    - 生成成功返回 generated=True；落存失败返回 error。
    """
    from app.core.orm import AsyncSessionLocal
    from app.services.config_service import ConfigService

    flag = str(await ConfigService.get(ENABLED_KEY, "false") or "").strip().lower()
    if flag not in ("1", "true", "yes", "on"):
        return {"skipped": "disabled"}

    if not force:
        existing = await _load_stored_report()
        generated_at_raw = str((existing or {}).get("generated_at") or "")
        if generated_at_raw:
            try:
                generated_at = datetime.fromisoformat(generated_at_raw)
            except ValueError:
                generated_at = None
            if generated_at and (now or datetime.now()) - generated_at < timedelta(
                days=REPORT_INTERVAL_DAYS
            ):
                return {"skipped": "fresh_report"}

    end = now or datetime.now()
    window_start = end - timedelta(days=REPORT_INTERVAL_DAYS)
    previous_start = window_start - timedelta(days=REPORT_INTERVAL_DAYS)

    async with AsyncSessionLocal() as session:
        current = await aggregate_window(session, start=window_start, end=end)
        previous = await aggregate_window(session, start=previous_start, end=window_start)
        stale_experiences = await count_stale_experiences(session)

    report = {
        "generated_at": end.isoformat(),
        "interval_days": REPORT_INTERVAL_DAYS,
        "window": {"start": window_start.isoformat(), "end": end.isoformat()},
        "current": current,
        "previous": previous,
        "delta": compute_delta(current, previous),
        "failure_codes": aggregate_codes(current["codes_by_source"]),
        "previous_failure_codes": aggregate_codes(previous["codes_by_source"]),
        "stale_experiences": stale_experiences,
        "drift_alerts": [],
        "summary": "",
    }
    report["drift_alerts"] = compute_drift_alerts(
        current, previous, stale_experiences=stale_experiences
    )
    report["summary"] = render_report_summary(report)
    try:
        await ConfigService.set_config(
            REPORT_KEY,
            json.dumps(report, ensure_ascii=False),
            changed_by="system:heartbeat",
        )
    except Exception as exc:
        logger.warning("[Heartbeat] report persist failed: %s", exc)
        return {"error": "persist_failed"}

    logger.info(
        "[Heartbeat] review report generated window=%s~%s feedback=%s up_rate=%s",
        window_start.date(),
        end.date(),
        current.get("feedback_total"),
        current.get("up_rate"),
    )
    return {
        "generated": True,
        "feedback_total": current.get("feedback_total"),
        "up_rate": current.get("up_rate"),
    }


# --------------------------------------------------------------------------- #
# 漂移告警（P3-T4 首片）：确定性阈值判定，告警只是报告的附加段
# --------------------------------------------------------------------------- #

#: 阈值取向「宁可漏报不误报」：告警要人去查，误报会消耗信任。
UP_RATE_DROP_PP = 0.10
TOOL_FAILURE_RATE = 0.30
TOOL_FAILURE_MIN_COUNT = 5
STALE_EXPERIENCE_COUNT = 20


def compute_drift_alerts(
    current: dict[str, Any],
    previous: dict[str, Any],
    *,
    stale_experiences: int = 0,
) -> list[dict[str, Any]]:
    """按固定阈值产出漂移告警（纯函数，无 IO）。

    覆盖三类漂移：正反馈率环比大跌、单工具失败率异常、过期经验堆积。
    SQL 口径失效与工具 schema 变更探测需要外部信号源，本片不覆盖。
    """
    alerts: list[dict[str, Any]] = []

    delta = compute_delta(current, previous).get("up_rate_delta")
    if delta is not None and delta <= -UP_RATE_DROP_PP:
        alerts.append({
            "code": "up_rate_drop",
            "level": "warn",
            "message": "正反馈率环比下跌 %spp，先查最近的经验提炼质量与注入配置"
            % abs(round(delta * 100, 1)),
        })

    for tool in current.get("top_failing_tools") or []:
        rate = float(tool.get("failure_rate") or 0.0)
        failures = int(tool.get("failures") or 0)
        if rate >= TOOL_FAILURE_RATE and failures >= TOOL_FAILURE_MIN_COUNT:
            alerts.append({
                "code": "tool_failure_rate",
                "level": "warn",
                "tool": str(tool.get("tool") or ""),
                "message": "工具 %s 失败率 %s%%（%s/%s 次），检查凭据/参数模板/远端可用性"
                % (
                    tool.get("tool"),
                    round(rate * 100, 1),
                    failures,
                    tool.get("calls"),
                ),
            })

    if int(stale_experiences or 0) >= STALE_EXPERIENCE_COUNT:
        alerts.append({
            "code": "stale_experiences",
            "level": "info",
            "message": "已批准经验中 %s 条已过期（stale），考虑审核归档或等遗忘清扫处理"
            % stale_experiences,
        })

    return alerts


async def count_stale_experiences(db: Any) -> int:
    """统计已批准但已过期（stale）的经验条数（告警数据源，轻量查询）。"""
    from sqlalchemy import select

    from app.models.experience import Experience
    from app.services.ai.experience_service import is_stale

    rows = (
        await db.execute(
            select(Experience.updated_at, Experience.use_count).where(
                Experience.status == "approved"
            )
        )
    ).all()
    return sum(
        1
        for updated_at, use_count in rows
        if is_stale(use_count=float(use_count or 0.0), updated_at=updated_at)
    )
