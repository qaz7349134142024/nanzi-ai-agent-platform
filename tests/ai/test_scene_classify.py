"""场景判定：AI 优先、关键词只作降级。

关键断言是「AI 的判断必须压过关键词」——如果关键词先命中，AI 就形同虚设，
而真实问句里恰恰大量没有词表字眼的情况。
"""
import asyncio
import uuid

import app.services.ai.experience_service as svc


class _Decision:
    turn_kind = "general"


def _unique(text: str) -> str:
    """给问句加随机后缀，避开 Redis 场景缓存的干扰。"""
    return f"{text}-{uuid.uuid4().hex[:8]}"


def test_llm_judgement_beats_keywords(monkeypatch):
    """关键词判不出的问句，AI 判出后应直接采用 AI 结果。"""

    async def fake_classify(_query: str) -> str:
        return "data"

    monkeypatch.setattr(svc, "classify_scene_with_llm", fake_classify)
    scene = asyncio.run(
        svc.resolve_experience_scene_async(_Decision(), user_query=_unique("那张单子是谁收的"))
    )
    assert scene == "data"


def test_llm_result_overrides_keyword_hit(monkeypatch):
    """即使关键词能命中，也以 AI 为准——这是「不要固定」的核心。"""
    query = _unique("这个项目按办法应该怎么处理")

    async def fake_classify(_query: str) -> str:
        return "issue"

    monkeypatch.setattr(svc, "classify_scene_with_llm", fake_classify)
    # 关键词会命中 law（含「办法」），AI 说是 issue
    assert svc.resolve_experience_scene(_Decision(), user_query=query) == "law"
    assert (
        asyncio.run(svc.resolve_experience_scene_async(_Decision(), user_query=query))
        == "issue"
    )


def test_falls_back_to_keywords_when_llm_unavailable(monkeypatch):
    async def empty(_query: str) -> str:
        return ""

    monkeypatch.setattr(svc, "classify_scene_with_llm", empty)
    scene = asyncio.run(
        svc.resolve_experience_scene_async(_Decision(), user_query=_unique("上月销售额是多少"))
    )
    assert scene == "data"


def test_llm_result_is_cached(monkeypatch):
    """同一问句第二次不应再调模型，否则每轮对话都要多一次 LLM 调用。

    两次调用必须在**同一个事件循环**里：拆成两次 ``asyncio.run`` 会各建一个 loop，
    Redis 客户端绑定在旧 loop 上，缓存写入失败会被降级分支静默吞掉，
    看起来像「缓存没生效」。
    """
    query = _unique("凭证抽查结果汇总")
    calls = {"n": 0}

    async def counting(_query: str) -> str:
        calls["n"] += 1
        return "data"

    monkeypatch.setattr(svc, "classify_scene_with_llm", counting)

    async def both() -> tuple[str, str]:
        first = await svc.resolve_experience_scene_async(_Decision(), user_query=query)
        second = await svc.resolve_experience_scene_async(_Decision(), user_query=query)
        return first, second

    first, second = asyncio.run(both())
    assert first == second == "data"
    assert calls["n"] == 1


def test_unknown_llm_output_falls_back(monkeypatch):
    """模型答非枚举值时不能把脏值带进检索条件。"""

    async def garbage(_query: str) -> str:
        return ""

    monkeypatch.setattr(svc, "classify_scene_with_llm", garbage)
    scene = asyncio.run(
        svc.resolve_experience_scene_async(_Decision(), user_query=_unique("你好"))
    )
    assert scene in svc.ALLOWED_SCENES
