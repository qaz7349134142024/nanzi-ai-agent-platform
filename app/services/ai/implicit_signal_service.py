"""隐式信号：从行为里读出「用户没说出口的不满」。

最有价值的隐式负信号是**同义重问**：用户把同一个问题换个说法再问一遍，说明上一轮
没答好，但绝大多数人不会专门去点「踩」。这条信号能让归因覆盖率明显提升。

只做离线使用（反思扫描与归因），不插到对话主链路：主链路上的额外查询与判断会
直接吃首 token 延迟，而这类信号晚几分钟被消费没有任何损失。
"""
from __future__ import annotations

import re
from typing import Optional

#: 包含度阈值。取 0.7 是「宁可漏判，不可误判」：误判会拿掉一条好经验的信用，
#: 而漏判只是少一份证据。
REPHRASE_THRESHOLD = 0.7

#: 两个提问的长度比允许范围。长度差太大的几乎不可能是同一问题的重述
#: （「上月销售额」vs「上月销售额，另外把华东的也拆出来」）。
MAX_LENGTH_RATIO = 2.0

_SPLIT = re.compile(r"[^\w\u4e00-\u9fff]+")


def _bigrams(text: str) -> set[str]:
    """中文按 2-gram 切片，英文按单词。与检索侧同一套思路。"""
    terms: set[str] = set()
    for chunk in _SPLIT.split(str(text or "").lower()):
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


def overlap_ratio(previous: str, current: str) -> float:
    """交集占较短一方的比例（包含度）。

    不用 Jaccard：中文 2-gram 下同一问题换个措辞的 Jaccard 只有 0.3~0.45，会把
    真正的重问全部漏掉。包含度对「一方基本覆盖另一方」更敏感；短问题被长问题
    吞掉的风险由 :func:`detect_rephrase` 的长度约束挡住。
    """
    left = _bigrams(previous)
    right = _bigrams(current)
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def detect_rephrase(
    previous: Optional[str],
    current: Optional[str],
    *,
    threshold: float = REPHRASE_THRESHOLD,
) -> bool:
    """当前提问是否是对上一个提问的重述。

    同时要求「词面高度重合」与「长度相近」：
    - 只看重合：追问「再补充一下华东的数据」会因含大量相同词而被误判；
    - 只看长度：无关的短问题会互相误判。
    """
    prev = str(previous or "").strip()
    cur = str(current or "").strip()
    if len(prev) < 2 or len(cur) < 2:
        return False

    longer = max(len(prev), len(cur))
    shorter = min(len(prev), len(cur))
    if longer / max(1, shorter) > MAX_LENGTH_RATIO:
        return False

    return overlap_ratio(prev, cur) >= threshold
