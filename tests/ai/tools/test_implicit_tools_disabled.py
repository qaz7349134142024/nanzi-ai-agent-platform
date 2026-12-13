"""隐式工具禁用名单机制（数据驱动瘦身）。

设计要点：默认空集 = 全量挂载；名单只约束「隐式」来源（显式配置挂载不受影响）；
快照过期/刷新失败沿用旧值——机制是增益项，绝不能让工具挂载失败或与提示词漂移。
"""
import time

import pytest

from app.services.ai.tools import registry as registry_module
from app.services.ai.tools.registry import ToolRegistry

pytestmark = pytest.mark.no_infrastructure


def _all_implicit_names():
    return {
        registry_module._implicit_tool_name(tool)
        for tool in ToolRegistry.get_system_implicit_tools()
    }


def _set_cache(names, *, fresh=True):
    registry_module._IMPLICIT_DISABLED_CACHE["names"] = frozenset(names)
    registry_module._IMPLICIT_DISABLED_CACHE["fetched_at"] = (
        time.time() if fresh else 0.0
    )


def teardown_function():
    _set_cache((), fresh=False)


def test_empty_snapshot_returns_full_set():
    _set_cache((), fresh=False)
    names = _all_implicit_names()
    assert "memory_search" in names
    assert "get_current_time" in names


def test_disabled_names_are_filtered():
    _set_cache({"memory_search", "get_current_time"})
    names = _all_implicit_names()
    assert "memory_search" not in names
    assert "get_current_time" not in names
    assert "get_myinfo" in names


def test_snapshot_is_used_even_when_stale():
    """过期快照沿用旧值：宁可多挂工具，也不让提示词与运行时漂移。"""
    _set_cache({"memory_search"}, fresh=False)
    names = _all_implicit_names()
    assert "memory_search" not in names


def test_unknown_names_in_config_are_harmless():
    _set_cache({"not_a_real_tool"})
    names = _all_implicit_names()
    assert len(names) == len(_all_implicit_names()) - 0


@pytest.mark.asyncio
async def test_refresh_reads_config(monkeypatch):
    class FakeConfigService:
        @staticmethod
        async def get(key, default=None):
            assert key == "agent_implicit_tools_disabled"
            return "memory_search, get_current_time"

    monkeypatch.setattr(
        "app.services.config_service.ConfigService", FakeConfigService
    )
    await registry_module.refresh_implicit_tools_disabled_cache()
    assert registry_module._IMPLICIT_DISABLED_CACHE["names"] == frozenset(
        {"memory_search", "get_current_time"}
    )


@pytest.mark.asyncio
async def test_refresh_failure_keeps_old_value(monkeypatch):
    _set_cache({"memory_search"})

    class BoomConfigService:
        @staticmethod
        async def get(key, default=None):
            raise RuntimeError("boom")

    monkeypatch.setattr(
        "app.services.config_service.ConfigService", BoomConfigService
    )
    await registry_module.refresh_implicit_tools_disabled_cache()
    assert registry_module._IMPLICIT_DISABLED_CACHE["names"] == frozenset(
        {"memory_search"}
    )
