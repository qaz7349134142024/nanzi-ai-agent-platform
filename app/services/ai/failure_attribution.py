"""点踩后从执行信号推断失败原因。

用户点踩但没选标签时补一个最可能的原因；**推断不出就留空**。

为什么不给默认值：默认填「答案不准」能让统计看起来更完整，但那是猜的。
大量没有证据的「不准」会盖过真正有信号的原因（慢、工具失败），让失败模式
看板比「未知」更误导。

为什么只给一个标签：多个原因的推断噪声会叠加，同时标注「又慢又不准又不全」
等于什么都没说。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

#: 超过该耗时视为「响应太慢」。取 30s：对话场景下用户能明显感知的阈值。
SLOW_THRESHOLD_MS = 30_000.0

#: 短于该长度的回答视为「信息不全」。10 字以下是「任务没做完」而不是「答得不细」。
MIN_ANSWER_CHARS = 10

#: 工具层面的失败标记。
_TOOL_FAILURE_STATUSES = frozenset({"failed", "error", "timeout", "cancelled"})
_TOOL_FAILURE_TYPES = frozenset({"tool_error", "tool_result"})


def _has_tool_failure(timeline: Any) -> bool:
    """时间线里是否出现过工具失败。"""
    if not isinstance(timeline, Iterable) or isinstance(timeline, (str, bytes, dict)):
        return False
    for event in timeline:
        if not isinstance(event, dict):
            continue
        status = str(event.get("status") or "").lower()
        if status not in _TOOL_FAILURE_STATUSES:
            continue
        event_type = str(event.get("type") or "").lower()
        if event_type in _TOOL_FAILURE_TYPES:
            return True
        if str(event.get("tool_name") or "").strip():
            return True
    return False


def infer_failure_codes(
    *,
    execution_time_ms: Optional[float] = None,
    answer_text: Optional[str] = None,
    timeline: Any = None,
    interrupted: bool = False,
) -> list[str]:
    """推断失败原因，返回 0 或 1 个标签。

    优先级：工具失败 > 被中断 > 回答为空 > 响应过慢。
    前面的信号更「硬」——工具报错时，慢和短都是它的结果而不是独立原因。
    """
    if _has_tool_failure(timeline):
        return ["tool_failed"]

    if interrupted:
        return ["incomplete"]

    text = str(answer_text or "").strip()
    if len(text) < MIN_ANSWER_CHARS:
        return ["incomplete"]

    try:
        elapsed = float(execution_time_ms or 0.0)
    except (TypeError, ValueError):
        elapsed = 0.0
    if elapsed >= SLOW_THRESHOLD_MS:
        return ["too_slow"]

    # 已完整回答、工具没报错、速度正常 —— 没有可推断的失败原因，留空。
    return []
