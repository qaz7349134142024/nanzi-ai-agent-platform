"""技能草稿提案：源经验筛选门槛、解析容错、markdown 渲染。

不测 LLM 调用本身（本地无模型），但把「喂什么给模型」「模型答歪了怎么办」
这两段纯逻辑钉住——它们决定了提案是否可用。
"""
from app.services.ai.skill_draft_service import (
    MIN_SOURCE_EXPERIENCES,
    build_skill_draft_messages,
    parse_skill_draft,
    render_skill_markdown,
)


def test_two_experiences_are_minimum():
    """一条只能叫「一次经历」，不构成技能。"""
    assert MIN_SOURCE_EXPERIENCES == 2


def test_prompt_lists_each_experience_pattern_and_decision():
    messages = build_skill_draft_messages(
        [
            {"query_pattern": "上月销售额统计", "decision": {"steps": "先确认口径"}},
            {"query_pattern": "月度毛利", "decision": {"steps": "按科目汇总"}},
        ],
        scene="data",
        intent="查询",
    )
    body = messages[1].content[0].text
    assert "上月销售额统计" in body
    assert "先确认口径" in body
    assert "月度毛利" in body
    assert "场景：data" in body


def test_prompt_handles_string_decision_and_missing_fields():
    messages = build_skill_draft_messages([{"decision": "直接查汇总表"}])
    body = messages[1].content[0].text
    assert "直接查汇总表" in body
    assert "—" in body  # 缺失的 query_pattern 用占位符


def test_parse_accepts_fenced_json():
    raw = '```json\n{"name": "月度销售查询", "description": "查月度销售额", "when_to_use": ["月度汇报"], "steps": ["确认口径", "查事实表"], "notes": ""}\n```'
    draft = parse_skill_draft(raw)
    assert draft is not None
    assert draft["name"] == "月度销售查询"
    assert draft["steps"] == ["确认口径", "查事实表"]


def test_parse_requires_name_and_steps():
    assert parse_skill_draft('{"description": "缺名字"}') is None
    assert parse_skill_draft('{"name": "只有名字"}') is None
    assert parse_skill_draft("没有 JSON") is None
    assert parse_skill_draft("") is None


def test_parse_normalizes_scalar_fields():
    """模型偶尔把数组写成字符串，不能让下游拿到非列表。"""
    draft = parse_skill_draft('{"name": "X", "when_to_use": "单一场景", "steps": "单步做法"}')
    assert draft is not None
    assert draft["when_to_use"] == ["单一场景"]
    assert draft["steps"] == ["单步做法"]


def test_render_markdown_is_pasteable():
    markdown = render_skill_markdown(
        {
            "name": "月度销售查询",
            "description": "查月度销售额",
            "when_to_use": ["月度汇报"],
            "steps": ["确认口径", "查事实表"],
            "notes": "是否含税需确认",
        }
    )
    assert markdown.startswith("# 月度销售查询")
    assert "## 何时使用" in markdown
    assert "1. 确认口径" in markdown
    assert "## 注意" in markdown
    assert markdown.endswith("\n")


def test_render_markdown_omits_empty_sections():
    markdown = render_skill_markdown({"name": "X", "steps": ["做一件事"]})
    assert "## 何时使用" not in markdown
    assert "## 注意" not in markdown
    assert "1. 做一件事" in markdown
