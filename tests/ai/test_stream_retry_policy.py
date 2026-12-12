"""流式重试策略：只重试网络/传输层瞬时故障。

背景：此前的判定把 ``ValueError`` / ``KeyError`` / ``IndexError`` /
``RuntimeError`` 一并视为可重试，而这几类在当前代码里绝大多数是**确定性失败**
（上游输出解析失败、联邦计划生成失败、SQL 重复/门禁拦截、缺少 API Key）。
``stream_with_retry`` 是整流重发，意味着这些错误会先 ``sleep(1)``、再整轮
prefill、再 ``sleep(2)``、再整轮 prefill，最后把同一个错误抛出来。
"""
import pytest

from app.services.ai.executors.common import (
    MODEL_STREAM_MAX_RETRIES,
    is_retryable_stream_error,
    stream_with_retry,
)


@pytest.mark.parametrize(
    "exc",
    [
        ConnectionError("connection reset by peer"),
        TimeoutError("read operation timed out"),
    ],
)
def test_transport_errors_are_retryable(exc):
    assert is_retryable_stream_error(exc) is True


def test_idle_guard_timeout_remains_retryable():
    """流空闲超时必须可重试，否则会话只能等生产者看门狗兜底。"""
    from app.services.ai.runtime.agentscope.stream_idle_guard import (
        ModelStreamIdleTimeoutError,
    )

    error = ModelStreamIdleTimeoutError("model stream idle timeout: no chunk for 180s")
    assert is_retryable_stream_error(error) is True


@pytest.mark.parametrize(
    "exc",
    [
        ValueError("联邦计划生成失败：未能成功提取到有效的子查询节点。"),
        ValueError("LLM API Key is missing for model 'DeepSeek-V3.2'"),
        KeyError("choices"),
        IndexError("frame offset mismatch"),
        RuntimeError("当前模型适配器未提供 AgentScope native_model，无法恢复挂起执行。"),
        RuntimeError("Repair budget exhausted"),
    ],
)
def test_deterministic_errors_are_not_retryable(exc):
    assert is_retryable_stream_error(exc) is False


def test_transient_keyword_still_wins():
    """上游帧错位/网关抖动的措辞仍按原意图重试。"""
    assert is_retryable_stream_error(IndexError("list index out of range")) is True
    assert is_retryable_stream_error(RuntimeError("temporarily unavailable")) is True
    assert is_retryable_stream_error(ValueError("upstream returned 503")) is True


@pytest.mark.asyncio
async def test_deterministic_failure_is_not_resent():
    """确定性失败只调用一次 factory，不整流重发。"""
    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        raise ValueError("联邦计划生成失败：未能成功提取到有效的 <memory_join> 逻辑。")
        yield  # pragma: no cover - 仅为构成 async generator

    with pytest.raises(ValueError):
        async for _ in stream_with_retry(factory):
            pass

    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_transport_failure_is_resent_with_backoff(monkeypatch):
    """传输层失败仍按 2^n 退避重试，预算用尽后抛出最后一次错误。"""
    from app.services.ai.executors import common

    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(common.asyncio, "sleep", fake_sleep)

    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        raise ConnectionError("connection reset by peer")
        yield  # pragma: no cover

    with pytest.raises(ConnectionError):
        async for _ in stream_with_retry(factory):
            pass

    assert calls["n"] == MODEL_STREAM_MAX_RETRIES
    assert sleeps == [2 ** attempt for attempt in range(MODEL_STREAM_MAX_RETRIES - 1)]
