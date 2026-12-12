"""技能扫描必须离开事件循环执行。

`scan_relevant_skills` 是纯同步链路（扫技能目录读文件 + 逐条词法打分 + 同源折叠）。
在事件循环里直接调用会阻塞**所有**并发会话的 SSE 推送——某个用户的技能扫描会让
别人的流式输出同时卡住。这里锁定两点：确实换了线程、参数与返回原样透传。
"""
import threading

import pytest

from app.services.ai.skills.injector import _scan_relevant_skills_async


@pytest.mark.asyncio
async def test_scan_runs_off_the_event_loop_thread(monkeypatch):
    loop_thread = threading.current_thread()
    seen = {}

    def fake_scan(**kwargs):
        seen["thread"] = threading.current_thread()
        seen["kwargs"] = kwargs
        return [{"id": "s1"}]

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.scan_relevant_skills", fake_scan
    )

    result = await _scan_relevant_skills_async(user_query="查一下报表", max_results=1)

    assert result == [{"id": "s1"}]
    assert seen["kwargs"] == {"user_query": "查一下报表", "max_results": 1}
    assert seen["thread"] is not loop_thread


@pytest.mark.asyncio
async def test_scan_exceptions_propagate_to_caller(monkeypatch):
    """扫描异常仍要抛给调用方，由调用处的 try/except 决定降级。"""

    def boom(**kwargs):
        raise RuntimeError("scan failed")

    monkeypatch.setattr("app.services.ai.skill_resolver.scan_relevant_skills", boom)

    with pytest.raises(RuntimeError):
        await _scan_relevant_skills_async(user_query="x")
