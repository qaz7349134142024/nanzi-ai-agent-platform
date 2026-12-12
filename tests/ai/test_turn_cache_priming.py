"""入口三段进程内缓存预热的并发契约。

这三段（禁用技能 / 团队空间 ACL / 平台技能管理权限）写的是互不相交的进程内缓存，
但都由**同步**工具读取，所以必须在会话开始前填好。两条契约必须锁住：

1. 三段并发执行——串行会让首 token 之前先付三次往返；
2. 任一段失败只影响自己，绝不向上抛——否则一次预热失败会变成一轮对话失败。
"""
import asyncio

import pytest

from app.services.ai.agent_service import _prime_turn_caches


@pytest.mark.asyncio
async def test_priming_starts_all_three_concurrently(monkeypatch):
    """串行实现会让第二段一直起不来（第一段卡在 gate 上），以此区分并发与串行。"""
    started = []
    gate = asyncio.Event()

    def gated(name):
        async def run(*args, **kwargs):
            started.append(name)
            await gate.wait()
            return True

        return run

    monkeypatch.setattr(
        "app.services.ai.skills.policy.prime_forbidden_skill_cache", gated("forbidden")
    )
    monkeypatch.setattr("app.services.fs_share_access.prime_acl_snapshot", gated("acl"))
    monkeypatch.setattr(
        "app.services.ai.skills.platform_admin.prime_platform_skill_admin", gated("admin")
    )

    task = asyncio.create_task(_prime_turn_caches({"user_id": 1}, 1))
    for _ in range(20):
        await asyncio.sleep(0)

    assert sorted(started) == ["acl", "admin", "forbidden"]

    gate.set()
    await task


@pytest.mark.asyncio
async def test_priming_swallows_individual_failures(monkeypatch):
    """一段炸掉不得影响另外两段，也不得让调用方拿到异常。"""
    called = set()

    async def boom(*args, **kwargs):
        called.add("forbidden")
        raise RuntimeError("prime failed")

    def record(name):
        async def run(*args, **kwargs):
            called.add(name)
            return True

        return run

    monkeypatch.setattr("app.services.ai.skills.policy.prime_forbidden_skill_cache", boom)
    monkeypatch.setattr("app.services.fs_share_access.prime_acl_snapshot", record("acl"))
    monkeypatch.setattr(
        "app.services.ai.skills.platform_admin.prime_platform_skill_admin", record("admin")
    )

    await _prime_turn_caches({"user_id": 1}, 1)

    assert called == {"forbidden", "acl", "admin"}


@pytest.mark.asyncio
async def test_priming_allows_multiple_failures(monkeypatch):
    """三段同时失败也必须安静退出，不能让异常冒泡到会话创建处。"""

    async def boom(*args, **kwargs):
        raise RuntimeError("prime failed")

    monkeypatch.setattr("app.services.ai.skills.policy.prime_forbidden_skill_cache", boom)
    monkeypatch.setattr("app.services.fs_share_access.prime_acl_snapshot", boom)
    monkeypatch.setattr(
        "app.services.ai.skills.platform_admin.prime_platform_skill_admin", boom
    )

    await _prime_turn_caches({"user_id": 1}, 1)
