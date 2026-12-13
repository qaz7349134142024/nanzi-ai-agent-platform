"""问候轮隐式工具裁剪（P0-工具裁剪）。

实测依据（2026-12-13，glm-5.3-flash 直调对照）：18.7k prompt 带 15 个工具
schema 时 TTFT≈4.6s，不带 tools 时≈1.0s（×4.4）。纯问候轮不会调用工具，
全量隐式 schema 是纯延迟税。

测试要点：裁剪条件必须全部满足才生效，任何复合信号都要保守跳过——
误裁的代价（模型在需要工具的轮次拿不到工具）远高于省下的 3 秒。
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.schemas.agent import ChatConfig
from app.services.ai.runners.assistant_agent_runner import AssistantAgentRunner
from app.services.ai.turn_decision import TurnDecision

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture
def chat_config():
    return ChatConfig(
        agent_id="sys-agent-chat",
        agent_name="main",
        agent_version=None,
        model_name="glm-5.3-flash",
        temperature=0.0,
        system_prompt="You are a test agent.",
        tools=[],
    )


def _runner(chat_config, *, turn_kind="general", user_query="你好", **kwargs):
    runner = AssistantAgentRunner(
        config=chat_config,
        trace_id="test-tool-pruning",
        trace_buffer=[],
        user_info={"role": "admin", "user_id": "1"},
        **kwargs,
    )
    decision = TurnDecision.for_direct_agent_selection(chat_config)
    runner.turn_decision = decision.model_copy(update={"turn_kind": turn_kind})
    runner._current_user_query = lambda history: user_query  # type: ignore[method-assign]
    return runner


def _fake_tools(names):
    return [SimpleNamespace(name=n) for n in names]


_IMPLICIT = [
    "get_current_model",
    "get_current_time",
    "memory_search",
    "list_accessible_datasets",
    "get_myinfo",
]
_EXPLICIT = ["search_knowledge_base", "execute_sql_query"]


def _patch_config(enabled: str = "true"):
    return patch(
        "app.services.config_service.ConfigService.get",
        new=AsyncMock(return_value=enabled),
    )


@pytest.mark.asyncio
async def test_greeting_turn_prunes_implicit_tools(chat_config):
    runner = _runner(chat_config, user_query="你好")
    tools = _fake_tools(_IMPLICIT + _EXPLICIT)
    with _patch_config("true"):
        pruned = await runner._apply_chat_tool_pruning(tools, configured_tools=[], user_query="你好")
    assert [t.name for t in pruned] == _EXPLICIT


@pytest.mark.asyncio
async def test_non_general_turn_is_not_pruned(chat_config):
    runner = _runner(chat_config, turn_kind="knowledge", user_query="你好")
    tools = _fake_tools(_IMPLICIT)
    with _patch_config("true"):
        pruned = await runner._apply_chat_tool_pruning(tools, configured_tools=[], user_query="你好")
    assert len(pruned) == len(_IMPLICIT)


@pytest.mark.asyncio
async def test_non_greeting_query_is_not_pruned(chat_config):
    runner = _runner(chat_config, user_query="帮我查一下上月销售额")
    tools = _fake_tools(_IMPLICIT)
    with _patch_config("true"):
        pruned = await runner._apply_chat_tool_pruning(tools, configured_tools=[], user_query="帮我查一下上月销售额")
    assert len(pruned) == len(_IMPLICIT)


@pytest.mark.asyncio
async def test_explicit_configured_tools_block_pruning(chat_config):
    """管理员显式绑定了工具的智能体不裁：能力契约由配置决定。"""
    runner = _runner(chat_config, user_query="你好")
    tools = _fake_tools(_IMPLICIT + _EXPLICIT)
    with _patch_config("true"):
        pruned = await runner._apply_chat_tool_pruning(
            tools, configured_tools=["some_tool"], user_query="你好"
        )
    assert len(pruned) == len(_IMPLICIT) + len(_EXPLICIT)


@pytest.mark.asyncio
async def test_tool_meta_query_is_not_pruned(chat_config):
    runner = _runner(chat_config, user_query="你有什么工具")
    tools = _fake_tools(_IMPLICIT)
    with _patch_config("true"):
        pruned = await runner._apply_chat_tool_pruning(tools, configured_tools=[], user_query="你有什么工具")
    assert len(pruned) == len(_IMPLICIT)


@pytest.mark.asyncio
async def test_grounding_action_blocks_pruning(chat_config):
    runner = _runner(chat_config, user_query="你好")
    runner.execution_options = {"grounding_action": {"mode": "retry"}}
    tools = _fake_tools(_IMPLICIT)
    with _patch_config("true"):
        pruned = await runner._apply_chat_tool_pruning(tools, configured_tools=[], user_query="你好")
    assert len(pruned) == len(_IMPLICIT)


@pytest.mark.asyncio
async def test_disabled_config_keeps_tools(chat_config):
    runner = _runner(chat_config, user_query="你好")
    tools = _fake_tools(_IMPLICIT)
    with _patch_config("false"):
        pruned = await runner._apply_chat_tool_pruning(tools, configured_tools=[], user_query="你好")
    assert len(pruned) == len(_IMPLICIT)


@pytest.mark.asyncio
async def test_pruning_failure_degrades_to_unpruned(chat_config):
    """任何异常都降级为不裁剪——裁剪是增益项，绝不能让问候轮失败。"""
    runner = _runner(chat_config, user_query="你好")
    tools = _fake_tools(_IMPLICIT)
    with patch(
        "app.services.config_service.ConfigService.get",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        pruned = await runner._apply_chat_tool_pruning(tools, configured_tools=[], user_query="你好")
    assert len(pruned) == len(_IMPLICIT)
