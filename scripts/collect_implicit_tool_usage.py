"""隐式工具真实调用频率统计（为 agent_implicit_tools_disabled 名单决策提供数据）。

背景见 app/services/ai/tools/registry.py 隐式工具禁用名单段注释：隐式工具
schema 每轮全量进模型请求，供应商 function-calling 路径对大 tools 列表显著变慢
（实测 glm-5.3-flash TTFT x4.4）。瘦身名单应基于线上 trace 的真实调用频率决策
——本脚本统计近 N 天 ai_agent_execution_traces 里每个工具的调用次数、失败
次数与最近使用时间，把名单决策变成一条只读查询。

用法（只读统计，建议避开业务高峰）：

    python scripts/collect_implicit_tool_usage.py --days 30
    python scripts/collect_implicit_tool_usage.py --days 90 --out tool_usage.md

输出为 Markdown：低频在前，含名单内零调用成员；末尾附零调用候选名单（可填
agent_implicit_tools_disabled，写入 system_configs 后 60s 生效）。注意：低数据
环境的全零候选没有决策意义，名单决策必须基于线上真实分布。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime, timedelta
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import case, func, select  # noqa: E402

from app.core.database import init_db
from app.core.orm import AsyncSessionLocal
from app.models.audit import AgentExecutionTrace  # noqa: E402

# 静态名单快照。条目名按 _implicit_tool_name 的命名链（tool.name -> __name__）
# 整理：函数对象取 __name__；两个 registry 类方法按 Python 方法名填写。
# trace 观察名才是名单决策的权威数据；观察名与本名单不符时以观察名为准。
# 来源：registry.py:1194-1217 与 system_tools.py:172-182，代码变更时同步。
IMPLICIT_TOOL_NAMES = [
    # --- system_tools.py:172 SYSTEM_IMPLICIT_TOOLS ---
    "get_current_model",
    "get_current_time",
    "resolve_relative_dates",
    "create_recurring_task",
    "get_my_tasks",
    "cancel_task",
    "start_task",
    "pause_task",
    "run_task_manually",
    # --- registry.py:1194-1217 隐式条目 ---
    "update_user_preference",
    "fetch_user_long_term_memory",
    "delete_user_preference",
    "memory_search",
    "list_accessible_datasets",
    "list_accessible_directories",
    "list_accessible_knowledge_bases",
    "list_available_agents",
    "list_my_credentials",
    "get_myinfo",
    "request_user_confirmation",
    "ask_user_question",
    "session_status",
    "get_runtime_capabilities",
    "publish_generated_file",
    "create_skills",
    "write_skill_file",
    "import_skill_from_sandbox",
    "list_available_skills",
    "read_skill_instruction",
    # --- registry 类方法，按 Python 方法名填写（trace 观察名为权威）---
    "_list_notification_channels_tool",
    "_portal_notification_tool",
]


def _fmt(value: Optional[object], digits: int = 1, unit: str = "") -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}{unit}"


async def _collect(days: int) -> dict:
    """按 tool_name 分组统计近 N 天 traces；任何失败降级为 error 段。"""
    try:
        await init_db()
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}

    since = datetime.now() - timedelta(days=days)
    try:
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(
                    AgentExecutionTrace.tool_name,
                    func.count(),
                    func.sum(case((AgentExecutionTrace.status != "success", 1), else_=0)),
                    func.max(AgentExecutionTrace.created_at),
                )
                .where(AgentExecutionTrace.created_at >= since)
                .group_by(AgentExecutionTrace.tool_name)
            )
            rows = result.all()
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}

    observed = {}
    for name, total, failed, last_used in rows:
        if not name:
            continue
        observed[str(name)] = (int(total or 0), int(failed or 0), last_used)

    listed = {n: observed.get(n, (0, 0, None)) for n in IMPLICIT_TOOL_NAMES}
    others = {k: v for k, v in observed.items() if k not in set(IMPLICIT_TOOL_NAMES)}
    return {"days": days, "listed": listed, "others": others}


def _render(data: dict) -> str:
    days = data["days"]
    listed = data["listed"]
    others = data.get("others") or {}
    lines = [
        "# 隐式工具调用频率统计",
        "",
        f"统计窗口：近 {days} 天；数据源：ai_agent_execution_traces（只读统计）。",
        "",
        "## 名单内工具（低频在前，含零调用）",
        "",
        "| 工具名 | 调用次数 | 失败次数 | 最近使用 |",
        "|---|---:|---:|---|",
    ]

    rows = sorted(listed.items(), key=lambda kv: (kv[1][0], kv[0]))
    for name, (total, failed, last_used) in rows:
        last = last_used.strftime("%Y-%m-%d %H:%M") if last_used else "-"
        lines.append(f"| {name} | {total} | {failed} | {last} |")

    zero_call = [n for n, (total, _, _) in rows if total == 0]
    lines += [
        "",
        "## 名单外观察到的工具（供对照，可能为显式工具或 bound method 实际注册名）",
        "",
    ]
    if others:
        lines.append("| 工具名 | 调用次数 | 失败次数 | 最近使用 |")
        lines.append("|---|---:|---:|---|")
        for name in sorted(others, key=lambda k: (others[k][0], k)):
            total, failed, last_used = others[name]
            last = last_used.strftime("%Y-%m-%d %H:%M") if last_used else "-"
            lines.append(f"| {name} | {total} | {failed} | {last} |")
    else:
        lines.append("（窗口内无名单外工具调用记录）")

    lines += [
        "",
        "## 零调用候选名单",
        "",
    ]
    if zero_call:
        lines.append("```")
        lines.append(",".join(zero_call))
        lines.append("```")
        lines.append(
            "以上名单内零调用工具可作为 `agent_implicit_tools_disabled` 的候选值，"
        )
        lines.append(
            "写入 system_configs 后 60s 快照刷新生效。若为全零环境（候选=全集），"
        )
        lines.append("该候选无决策意义，请改用线上真实分布的数据。")
    else:
        lines.append("（窗口内名单内工具均有调用，无零调用候选）")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="隐式工具调用频率统计（只读，为禁用名单决策供数）"
    )
    parser.add_argument("--days", type=int, default=30, help="统计窗口天数，默认 30")
    parser.add_argument("--out", default="", help="可选：报告输出文件路径")
    args = parser.parse_args()

    data = asyncio.run(_collect(args.days))
    if "error" in data:
        print(f"采集失败：{data['error']}")
        raise SystemExit(1)

    report = _render(data)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(report + "\n")
        print(f"报告已写入 {args.out}")
    else:
        print(report)


if __name__ == "__main__":
    # Windows 默认的 ProactorEventLoop 不支持 psycopg 异步模式。本脚本不创建子进程，
    # 因此可以安全切到 Selector（与服务端不同——服务端要跑 docker/k8s 子进程，不能切）。
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    main()
