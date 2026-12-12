"""对话级反馈的原因标签与来源归一化。

白名单单点定义在这里：接口层只负责归一化，后续的统计看板与经验沉淀都按这份
定义解释，避免「接口接受什么」与「看板怎么归类」出现两份口径。
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

#: 负反馈原因标签。字典顺序即前端展示顺序。
REASON_CODE_LABELS: dict[str, str] = {
    "inaccurate": "答案不准",
    "incomplete": "信息不全",
    "off_topic": "答非所问",
    "too_slow": "响应太慢",
    "tool_failed": "工具失败",
    "unsafe": "内容不合适",
}

ALLOWED_REASON_CODES = frozenset(REASON_CODE_LABELS)

#: 反馈来源：用户显式点赞/点踩，或系统推断的隐式采纳。
ALLOWED_FEEDBACK_SOURCES = frozenset({"explicit", "implicit"})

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
