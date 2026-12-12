"""对话链路性能基线采集。

把 architech/design/chat/SELF_EVOLUTION_PLAN.md §2.3 里标着「待采集」的指标
变成真实数字。没有基线，后续所有优化都无法证明有效，也无法判断一次策略调整
到底是模型变好了还是样本波动。

数据源（两者独立，可只跑其一）：
1. DB   —— ai_agent_execution_history 的整轮耗时、token、成功率、反馈覆盖率。
           走索引、只读、安全，默认启用。
2. Redis —— nanzi:{uid}:{conv}:model_call_stats 的单次模型调用耗时、前缀缓存
           命中、上下文占用。需要 SCAN 键空间，**必须显式加 --redis**，且避免
           在高峰期运行（SCAN 会占 Redis 单线程）。

用法：
    python scripts/collect_chat_baseline.py --days 7
    python scripts/collect_chat_baseline.py --days 7 --redis --max-keys 2000
    python scripts/collect_chat_baseline.py --days 7 --rows 20000 --out baseline.md

输出为 Markdown 表格，可直接贴回方案文档 §2.3。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta
from typing import Any, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import desc, select  # noqa: E402


def _percentile(sorted_values: list[float], ratio: float) -> Optional[float]:
    """已排序序列的线性插值分位数；空序列返回 None。"""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * ratio
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _fmt(value: Optional[float], digits: int = 1, unit: str = "") -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}{unit}"


async def _collect_db(days: int, rows: int) -> dict[str, Any]:
    try:
        from app.core import database
        from app.core.orm import AsyncSessionLocal
        from app.models.audit import AgentExecutionHistory

        await database.init_db()
    except Exception as exc:
        # 单段失败不拖垮整份报告：DB 不可用时仍应能采 Redis 那一半。
        return {"error": f"{type(exc).__name__}: {exc}"}

    since = datetime.now() - timedelta(days=days)

    try:
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(
                    AgentExecutionHistory.execution_time_ms,
                    AgentExecutionHistory.prompt_tokens,
                    AgentExecutionHistory.completion_tokens,
                    AgentExecutionHistory.status,
                    AgentExecutionHistory.feedback,
                )
                .where(AgentExecutionHistory.created_at >= since)
                .order_by(desc(AgentExecutionHistory.created_at))
                .limit(rows)
            )
            data = result.all()
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}

    durations: list[float] = []
    prompt_tokens: list[float] = []
    completion_tokens: list[float] = []
    success = failed = feedback = 0

    for duration, prompt, completion, status, feedback_value in data:
        if duration is not None:
            durations.append(float(duration))
        if prompt:
            prompt_tokens.append(float(prompt))
        if completion:
            completion_tokens.append(float(completion))
        if str(status or "").lower() == "success":
            success += 1
        else:
            failed += 1
        if feedback_value:
            feedback += 1

    durations.sort()
    total = len(data)
    return {
        "window_days": days,
        "sampled_turns": total,
        "success_rate": (success / total) if total else None,
        "failed_turns": failed,
        "duration_p50_ms": _percentile(durations, 0.50),
        "duration_p95_ms": _percentile(durations, 0.95),
        "avg_prompt_tokens": (sum(prompt_tokens) / len(prompt_tokens)) if prompt_tokens else None,
        "avg_completion_tokens": (
            sum(completion_tokens) / len(completion_tokens) if completion_tokens else None
        ),
        "feedback_coverage": (feedback / total) if total else None,
    }


async def _collect_redis(max_keys: int, per_key: int) -> dict[str, Any]:
    """采集 Redis 明细；连接或命令失败都降级成 error 段，不中断整份报告。"""
    try:
        return await _collect_redis_impl(max_keys, per_key)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


async def _collect_redis_impl(max_keys: int, per_key: int) -> dict[str, Any]:
    from app.core.redis import get_redis

    redis = await get_redis()
    if not redis:
        return {"error": "Redis 不可用"}

    keys: list[str] = []
    async for key in redis.scan_iter(match="nanzi:*:model_call_stats", count=500):
        keys.append(str(key))
        if len(keys) >= max_keys:
            break

    elapsed: list[float] = []
    input_tokens = cache_tokens = 0
    context_usage: list[float] = []
    scanned_records = 0

    for key in keys:
        try:
            # 只看每个会话最近 per_key 条：统计窗口足够，又不会把长会话全量拉回。
            items = await redis.lrange(key, -per_key, -1)
        except Exception:
            continue
        for raw in items:
            try:
                record = json.loads(raw)
            except (TypeError, ValueError):
                continue
            scanned_records += 1
            value = record.get("elapsed_ms")
            if isinstance(value, (int, float)):
                elapsed.append(float(value))
            input_tokens += int(record.get("input_tokens") or 0)
            cache_tokens += int(record.get("cache_input_tokens") or 0)
            breakdown = record.get("context_breakdown") or {}
            total_tokens = breakdown.get("total_tokens")
            if isinstance(total_tokens, (int, float)):
                context_usage.append(float(total_tokens))

    elapsed.sort()
    context_usage.sort()
    near_budget = (
        sum(1 for value in context_usage if value >= 60000) / len(context_usage)
        if context_usage
        else None
    )
    return {
        "scanned_keys": len(keys),
        "scanned_records": scanned_records,
        "call_p50_ms": _percentile(elapsed, 0.50),
        "call_p95_ms": _percentile(elapsed, 0.95),
        "cache_hit_rate": (cache_tokens / input_tokens) if input_tokens else None,
        "context_p95_tokens": _percentile(context_usage, 0.95),
        "context_near_64k_ratio": near_budget,
    }


def _render(db_stats: dict[str, Any], redis_stats: Optional[dict[str, Any]]) -> str:
    lines = [
        "# 对话链路性能基线",
        "",
        f"采集时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 整轮指标（DB · ai_agent_execution_history）",
        "",
    ]

    if db_stats.get("error"):
        # 单段失败仍要出报告：否则 DB 短暂不可用会让 Redis 那半边的数据也拿不到。
        lines.extend([f"> 采集失败：{db_stats['error']}", ""])
    else:
        lines.extend(
            [
                "| 指标 | 数值 | 说明 |",
                "| :--- | :--- | :--- |",
                f"| 采样轮次 | {db_stats['sampled_turns']} | 近 {db_stats['window_days']} 天 |",
                f"| 成功率 | {_fmt((db_stats['success_rate'] or 0) * 100, 1, '%')} | 失败 {db_stats['failed_turns']} 轮 |",
                f"| 整轮耗时 p50 | {_fmt(db_stats['duration_p50_ms'], 1, ' ms')} | execution_time_ms |",
                f"| 整轮耗时 p95 | {_fmt(db_stats['duration_p95_ms'], 1, ' ms')} | 优化目标 −20% |",
                f"| 平均输入 token | {_fmt(db_stats['avg_prompt_tokens'], 0)} | 含 system + 工具 schema |",
                f"| 平均输出 token | {_fmt(db_stats['avg_completion_tokens'], 0)} | 思考模式下会显著偏高 |",
                f"| 反馈覆盖率 | {_fmt((db_stats['feedback_coverage'] or 0) * 100, 1, '%')} | 阶段门槛 ≥ 30% |",
            ]
        )

    if redis_stats is not None:
        lines.extend(
            [
                "",
                "## 单次模型调用（Redis · model_call_stats）",
                "",
            ]
        )
        if redis_stats.get("error"):
            lines.append(f"> 采集失败：{redis_stats['error']}")
        else:
            lines.extend(
                [
                    "| 指标 | 数值 | 说明 |",
                    "| :--- | :--- | :--- |",
                    f"| 扫描会话数 / 调用记录 | {redis_stats['scanned_keys']} / {redis_stats['scanned_records']} | SCAN + LRANGE 尾部 |",
                    f"| 单次调用耗时 p50 | {_fmt(redis_stats['call_p50_ms'], 1, ' ms')} | elapsed_ms |",
                    f"| 单次调用耗时 p95 | {_fmt(redis_stats['call_p95_ms'], 1, ' ms')} | 与整轮 p95 对比可判断重试/多轮占比 |",
                    f"| 前缀缓存命中率 | {_fmt((redis_stats['cache_hit_rate'] or 0) * 100, 1, '%')} | 恒为 0 说明网关未启用前缀缓存 |",
                    f"| 上下文占用 p95 | {_fmt(redis_stats['context_p95_tokens'], 0)} | 贴近 65536 说明历史常被截断 |",
                    f"| 上下文 ≥ 60k 占比 | {_fmt((redis_stats['context_near_64k_ratio'] or 0) * 100, 1, '%')} | 偏高则需抬高 agent_context_max_tokens |",
                ]
            )
    return "\n".join(lines) + "\n"


async def main() -> int:
    parser = argparse.ArgumentParser(description="对话链路性能基线采集")
    parser.add_argument("--days", type=int, default=7, help="统计窗口天数，默认 7")
    parser.add_argument("--rows", type=int, default=5000, help="最多采样的整轮记录数，默认 5000")
    parser.add_argument("--redis", action="store_true", help="同时采集 model_call_stats（会 SCAN 键空间）")
    parser.add_argument("--max-keys", type=int, default=2000, help="最多扫描的会话键数，默认 2000")
    parser.add_argument("--per-key", type=int, default=200, help="每个会话只取最近 N 条记录，默认 200")
    parser.add_argument("--out", default="", help="输出文件路径；缺省打印到标准输出")
    args = parser.parse_args()

    db_stats = await _collect_db(days=args.days, rows=args.rows)
    redis_stats = None
    if args.redis:
        redis_stats = await _collect_redis(max_keys=args.max_keys, per_key=args.per_key)

    report = _render(db_stats, redis_stats)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(report)
        print(f"已写入 {args.out}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    # Windows 默认的 ProactorEventLoop 不支持 psycopg 的异步模式。本脚本不创建子进程，
    # 因此可以安全切到 Selector；服务端不做这个切换——它要跑 docker/k8s 子进程，而
    # Selector 在 Windows 上不支持 create_subprocess_*，切了会把沙箱能力弄坏。
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
