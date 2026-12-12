"""模型调用统计：流式工具调用去重。

`_stream_with_stats` 会从**每个 chunk** 里提取工具调用。流式协议下同一个调用的
参数可能分多个 chunk 抵达（完整帧与增量帧并存），旧实现用「对已收集列表线性
any() 比较」去重，既容易漏判又是 O(n^2)。这里锁定行为：同名且同参数的调用
只记一条，且不因判重实现换成 set 而改变语义。
"""
import asyncio
from types import SimpleNamespace

import pytest

from app.services.ai.runtime.agentscope.middleware import _stream_with_stats


def _tool_call_chunk(name: str, arguments: str) -> SimpleNamespace:
    block = SimpleNamespace(type="tool_call", name=name, arguments=arguments)
    return SimpleNamespace(
        content=[block],
        text="",
        reasoning_content="",
        is_last=False,
        usage=None,
    )


async def _collect_records(monkeypatch, chunks) -> dict:
    captured: dict = {}

    async def fake_append(key, record):
        captured.update(record)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.middleware._append_stat_to_redis",
        fake_append,
    )

    async def gen():
        for chunk in chunks:
            yield chunk

    async for _ in _stream_with_stats(
        gen(),
        redis_keys=["stats-key"],
        record_base={"conversation_id": "conv-1"},
        start_ts=0.0,
    ):
        pass

    # 统计写 Redis 是 fire-and-forget，让出一次事件循环等它落地。
    await asyncio.sleep(0)
    return captured


@pytest.mark.asyncio
async def test_identical_tool_calls_recorded_once(monkeypatch):
    record = await _collect_records(
        monkeypatch,
        [
            _tool_call_chunk("search_text", '{"q": "报表"}'),
            _tool_call_chunk("search_text", '{"q": "报表"}'),
        ],
    )

    assert record["has_tool_calls"] is True
    assert record["tool_names"] == ["search_text"]
    assert len(record["tool_calls"]) == 1


@pytest.mark.asyncio
async def test_same_tool_with_different_arguments_are_kept_apart(monkeypatch):
    """参数不同是两次独立调用，不能被判重合并掉。"""
    record = await _collect_records(
        monkeypatch,
        [
            _tool_call_chunk("search_text", '{"q": "报表"}'),
            _tool_call_chunk("search_text", '{"q": "库存"}'),
        ],
    )

    assert record["tool_names"] == ["search_text"]
    assert len(record["tool_calls"]) == 2


@pytest.mark.asyncio
async def test_argument_key_order_does_not_duplicate(monkeypatch):
    """同一组参数换了键序仍应视为同一次调用。"""
    record = await _collect_records(
        monkeypatch,
        [
            _tool_call_chunk("query", '{"a": 1, "b": 2}'),
            _tool_call_chunk("query", '{"b": 2, "a": 1}'),
        ],
    )

    assert len(record["tool_calls"]) == 1
