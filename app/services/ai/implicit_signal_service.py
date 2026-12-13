"""隐式信号：从行为里读出「用户没说出口的不满」。

最有价值的隐式负信号是**同义重问**：用户把同一个问题换个说法再问一遍，说明上一轮
没答好，但绝大多数人不会专门去点「踩」。这条信号能让归因覆盖率明显提升。

只做离线使用（反思扫描与归因），不插到对话主链路：主链路上的额外查询与判断会
直接吃首 token 延迟，而这类信号晚几分钟被消费没有任何损失。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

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


#: 隐式负信号的合法原因码（本服务落库时校验）。语义：这三个码都是「用户没有
#: 点踩，但行为表达了不满」的自动归因，区别在来源档位：
#: - rephrased_query / tool_failed：离线扫表推断（feedback_source='system'），
#:   只进统计与看板，不作为「用户表达过」的证据参与反思候选；
#: - aborted：用户点「停止生成」的直接动作（feedback_source='implicit'），
#:   属于「用户表达过」的档位，参与反思候选。
ALLOWED_IMPLICIT_REASON_CODES = frozenset({"rephrased_query", "tool_failed", "aborted"})

#: record_implicit_negative 允许的来源档位。explicit 必须走 /chat/feedback 接口
#: （用户点出来的），离线/运行时自动归因只收这两档。
_ALLOWED_IMPLICIT_SOURCES = frozenset({"system", "implicit"})


async def record_implicit_negative(
    session: Any,
    trace_id: str,
    reason_code: str,
    *,
    source: str = "system",
    feedback_at: datetime,
) -> bool:
    """把一条隐式负信号落到执行历史的反馈三列（扫表与运行时收尾共用）。

    口径红线：
    - 只写 ``feedback IS NULL`` 的行——显式反馈永远不被覆盖，后到的显式反馈
      也总能覆盖先到的隐式信号（chat_feedback 直接 setattr 覆盖）；
    - ``feedback_source='system'`` 与用户动作触发的 ``implicit`` 区分：纯系统
      信号只进统计与看板，不作为「用户表达过」的证据参与反思候选；
    - 直接写库，不走 /chat/feedback 接口——不触发经验沉淀与信用记账，对齐
      架构文档「隐式信号只记录，不单独触发沉淀」的红线。

    Args:
        source: ``system``（离线扫表推断，默认）或 ``implicit``（用户动作触发的
            直接归因，如点「停止生成」）。显式反馈不属于这里，必须走反馈接口。
    返回是否真的写入（行不存在、码/来源非法或已有反馈时不写，返回 False）。
    """
    from sqlalchemy import update

    from app.models.audit import AgentExecutionHistory

    if reason_code not in ALLOWED_IMPLICIT_REASON_CODES:
        return False
    if source not in _ALLOWED_IMPLICIT_SOURCES:
        return False
    if not trace_id:
        return False
    try:
        result = await session.execute(
            update(AgentExecutionHistory)
            .where(
                AgentExecutionHistory.trace_id == trace_id,
                AgentExecutionHistory.feedback.is_(None),
            )
            .values(
                feedback="down",
                feedback_reason_codes=[reason_code],
                feedback_source=source,
                feedback_at=feedback_at,
            )
        )
        await session.commit()
        return bool(result.rowcount)
    except Exception:
        await session.rollback()
        return False


async def record_user_abort_signal(trace_id: str, *, feedback_at: datetime) -> bool:
    """用户点「停止生成」→ 隐式负信号（source='implicit'）。

    与离线扫表的 system 信号不同：点停止是用户的直接动作，归 implicit——
    「用户表达过」的档位，参与反思候选。自带独立 DB session：调用点在
    finalize 的审计链里，审计刚用自己内部 session 提交完历史行，这里不能
    依赖任何调用方事务。
    """
    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        return await record_implicit_negative(
            session,
            trace_id,
            "aborted",
            source="implicit",
            feedback_at=feedback_at,
        )
