"""场景判定：缓存（AI 判过的）优先，未命中用关键词，对话路径绝不调模型。

为什么不在这里调模型：实测真实模型判一次场景要 1~14 秒，放在对话路径上等于
每轮多几秒首 token 延迟。学习必须在后台发生，用户不该为「变聪明」付延迟成本。

测试用内存字典替掉 Redis：Redis 客户端绑定创建它的事件循环，而每个
``asyncio.run`` 都新建循环，跨测试复用会让读写静默失败（异常被降级分支吞掉），
表现为「缓存时灵时不灵」。这类外部依赖不该出现在单测里。
"""
import asyncio

import pytest

import app.services.ai.experience_service as svc


class _Decision:
    turn_kind = "general"


@pytest.fixture
def fake_cache(monkeypatch):
    """把场景缓存替换成进程内字典。"""
    store: dict[str, str] = {}

    async def _get(query: str) -> str:
        return store.get(query, "")

    async def _set(query: str, scene: str) -> None:
        store[query] = scene

    monkeypatch.setattr(svc, "_get_cached_scene", _get)
    monkeypatch.setattr(svc, "_cache_scene", _set)
    return store


def test_uncached_query_uses_keywords_without_calling_model(monkeypatch, fake_cache):
    """守住零延迟：未命中缓存时立即用关键词返回，且不触发模型调用。"""
    called = {"n": 0}

    async def spy(_query: str) -> str:
        called["n"] += 1
        return "data"

    monkeypatch.setattr(svc, "classify_scene_with_llm", spy)
    scene = asyncio.run(
        svc.resolve_experience_scene_async(_Decision(), user_query="那张单子是谁收的")
    )
    assert scene == "assistant"  # 关键词判不出，落到 assistant
    assert called["n"] == 0


def test_cached_scene_overrides_keywords(fake_cache):
    """缓存里有 AI 判定时，即使关键词判得不一样也以缓存为准。"""
    query = "那张单子是谁收的"
    fake_cache[query] = "data"

    assert svc.resolve_experience_scene(_Decision(), user_query=query) == "assistant"
    assert (
        asyncio.run(svc.resolve_experience_scene_async(_Decision(), user_query=query))
        == "data"
    )


def test_offline_calibration_takes_effect_on_next_lookup(monkeypatch, fake_cache):
    """离线校准写缓存后，下一次同类问题直接命中 AI 判定。"""
    query = "这个项目按办法应该怎么处理"

    async def fake_classify(_query: str) -> str:
        return "issue"

    monkeypatch.setattr(svc, "classify_scene_with_llm", fake_classify)

    async def run() -> tuple[str, str]:
        before = await svc.resolve_experience_scene_async(_Decision(), user_query=query)
        await svc.calibrate_scene_offline(query)
        after = await svc.resolve_experience_scene_async(_Decision(), user_query=query)
        return before, after

    before, after = asyncio.run(run())
    assert before == "law"  # 关键词命中「办法」
    assert after == "issue"  # 模型校准后接管


def test_calibration_is_idempotent(monkeypatch, fake_cache):
    """已校准过的问题不再重复问模型，否则日频任务会反复烧配额。"""
    calls = {"n": 0}

    async def counting(_query: str) -> str:
        calls["n"] += 1
        return "data"

    monkeypatch.setattr(svc, "classify_scene_with_llm", counting)

    async def run() -> None:
        await svc.calibrate_scene_offline("凭证抽查结果汇总")
        await svc.calibrate_scene_offline("凭证抽查结果汇总")

    asyncio.run(run())
    assert calls["n"] == 1


def test_llm_failure_keeps_keyword_result(monkeypatch, fake_cache):
    """模型不可用时校准不写脏值，检索仍按关键词走。"""

    async def empty(_query: str) -> str:
        return ""

    monkeypatch.setattr(svc, "classify_scene_with_llm", empty)
    query = "上月销售额是多少"

    async def run() -> str:
        await svc.calibrate_scene_offline(query)
        return await svc.resolve_experience_scene_async(_Decision(), user_query=query)

    assert asyncio.run(run()) == "data"
    assert fake_cache.get(query, "") == ""
