"""对话级反馈的原因标签与来源归一化。

白名单单点定义在这里：接口层只负责归一化，后续的统计看板与经验沉淀都按这份
定义解释，避免「接口接受什么」与「看板怎么归类」出现两份口径。
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Optional

#: 负反馈原因标签。字典顺序即前端展示顺序。
REASON_CODE_LABELS: dict[str, str] = {
    "inaccurate": "答案不准",
    "incomplete": "信息不全",
    "off_topic": "答非所问",
    "too_slow": "响应太慢",
    "tool_failed": "工具失败",
    "unsafe": "内容不合适",
    "rephrased_query": "换了问法重问",
    "aborted": "主动中断生成",
}

ALLOWED_REASON_CODES = frozenset(REASON_CODE_LABELS)

#: 用户点踩时**可手动选择**的标签。rephrased_query / aborted 是系统从行为推断的
#: （同义重问、点停止生成），用户不会也不该把它们选成点踩原因——选择列表按
#: 这份白名单过滤，统计与看板仍用全量 REASON_CODE_LABELS。
USER_SELECTABLE_REASON_CODES = frozenset(
    code for code in REASON_CODE_LABELS if code not in ("rephrased_query", "aborted")
)

#: 反馈来源：用户显式点赞/点踩、系统推断的隐式采纳，或纯系统离线信号。
#: system 与 implicit 的区别：implicit 仍由用户的显式动作触发（如点踩后自动
#: 归因补全），system 是没有任何用户动作、完全由离线扫描推断的信号（如同义
#: 重问、工具失败后放弃）。二者必须可区分——反思任务只把 explicit 与
#: implicit 当作「用户表达过」的候选，system 行只进信号统计、不进反思。
ALLOWED_FEEDBACK_SOURCES = frozenset({"explicit", "implicit", "system"})

#: 单条反馈最多保留的标签数，防止异常提交带来超长数组。
MAX_REASON_CODES = 5


def normalize_feedback_reason_codes(value: Any) -> list[str]:
    """把任意输入收敛成「去重 + 白名单 + 上限」的标签数组。

    非法项直接丢弃而不是抛错：反馈是低价值、高频的轻量写入，为一条脏标签
    拒掉整次反馈会让用户误以为没点上；保留合法部分更符合这个接口的语义。
    """
    if value is None:
        return []
    if isinstance(value, str):
        candidates: Iterable[Any] = [value]
    elif isinstance(value, (list, tuple, set)):
        candidates = value
    else:
        return []

    result: list[str] = []
    for item in candidates:
        if not isinstance(item, str):
            continue
        code = item.strip().lower()
        if code and code in ALLOWED_REASON_CODES and code not in result:
            result.append(code)
        if len(result) >= MAX_REASON_CODES:
            break
    return result


def normalize_feedback_source(value: Any) -> Optional[str]:
    """来源非法或缺失时返回 None，由调用方决定是否落默认值。"""
    if not isinstance(value, str):
        return None
    source = value.strip().lower()
    return source if source in ALLOWED_FEEDBACK_SOURCES else None


def summarize_reason_codes(value_groups: Iterable[Any]) -> list[dict[str, Any]]:
    """把多行标签数组聚合成「白名单顺序 + 未知标签追加」的分布。

    两条口径必须固定，否则看板会被质疑：
    1. 白名单项**即使计数为 0 也保留**——某周没人点过某个原因时若整行消失，
       图表的行数与顺序会随数据跳动，趋势变得不可比；
    2. 白名单之外的标签**追加在后面**——只报白名单会让各分项之和小于反馈
       总数，看起来像统计漏数。
    """
    counter: Counter = Counter()
    for codes in value_groups or []:
        if isinstance(codes, str):
            codes = [codes]
        if not isinstance(codes, (list, tuple, set)):
            continue
        for code in codes:
            if isinstance(code, str) and code:
                counter[code] += 1

    breakdown: list[dict[str, Any]] = [
        {"code": code, "label": label, "count": counter.get(code, 0)}
        for code, label in REASON_CODE_LABELS.items()
    ]
    for code, count in counter.items():
        if code not in REASON_CODE_LABELS:
            breakdown.append({"code": code, "label": code, "count": count})
    return breakdown
