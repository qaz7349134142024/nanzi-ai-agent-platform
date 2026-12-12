import asyncio

import pytest
from unittest.mock import AsyncMock

from app.services.ai.agent_service import AgentService


pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_date_memory_preload_reads_daily_sources_concurrently(monkeypatch):
    active = 0
    max_active = 0

    async def delayed_read(value):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0)
        active -= 1
        return value

    monkeypatch.setattr(
        "app.services.ai.memory_service.ltm_service.fetch_memory",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.services.memory_config_service.MemoryConfigService.get_bool",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "app.services.ai.tools.memory_search_tool.parse_date_from_query",
        lambda _query: "2026-08-25",
    )
    monkeypatch.setattr(
        "app.services.ai.daily_summary_service.DailySummaryService.get_daily_summary",
        lambda _user_id, _target_day: delayed_read(
            {"summary": "昨日总结"}
        ),
    )
    monkeypatch.setattr(
        "app.services.ai.memory_index_service.MemoryIndexService.list_session_summaries_for_day",
        lambda _user_id, _target_day: delayed_read(
            [{"title": "昨日会话", "summary": "昨日内容"}]
        ),
    )

    result = await AgentService()._load_memory_context(
        user_info={"user_id": 1},
        early_turn_kind="general",
        execution_options=None,
        user_query="昨天发生了什么",
    )

    assert max_active == 2
    assert result[3] is not None
    assert "昨日总结" in result[3]
    assert "昨日会话" in result[3]


@pytest.mark.asyncio
async def test_ltm_and_active_preload_run_concurrently(monkeypatch):
    """LTM 画像与主动记忆预加载是两次独立往返，必须并发而非串行。

    串行实现时 max_active 只能是 1（前一段跑完才轮到后一段）；并发后两者会同时
    挂起在 await 上。这两段都在首 token 之前，串行等于凭空多付一次 Redis RTT。
    """
    active = 0
    max_active = 0

    def _track(factory):
        async def run(*args, **kwargs):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0)
            active -= 1
            return factory()

        return run

    monkeypatch.setattr(
        "app.services.ai.memory_service.ltm_service.fetch_memory",
        _track(lambda: {"preference": "偏好简洁回答"}),
    )
    monkeypatch.setattr(
        "app.services.memory_config_service.MemoryConfigService.get_bool",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "app.services.ai.tools.memory_search_tool.parse_date_from_query",
        lambda _query: None,
    )
    monkeypatch.setattr(
        "app.services.ai.memory_index_service.MemoryIndexService.list_summaries",
        _track(lambda: [{"title": "上次讨论", "summary": "聊了部署方案"}]),
    )

    ltm_profile, ltm_data, _hint, preloaded_text = await AgentService()._load_memory_context(
        user_info={"user_id": 1},
        early_turn_kind="general",
        execution_options=None,
        user_query="帮我回忆一下上次的部署讨论",
    )

    assert max_active == 2, "LTM 与主动记忆预加载必须并发，串行时该值只能是 1"
    assert ltm_profile is not None
    assert ltm_data == {"preference": "偏好简洁回答"}
    assert preloaded_text is not None
