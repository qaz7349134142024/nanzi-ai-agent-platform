"""经验闭环 golden set：策略变更必跑的代表性回归。

锁定范围是检索侧三条契约：场景判定、检索命中排序、去重指纹。经验注入一旦
放量（experience_inject_config.enabled=true），这三处的任何规则调整都可能
改变「哪条经验进提示词」——golden 的作用就是把这种影响显式化：每条数据代表
一类真实问句，翻红时先判断是「规则改对了、golden 该更新」还是「规则改坏了」，
更新 golden 必须在 PR 里说明原因。

golden 判的是「正确行为」而不是「实现」：断言写的是业务语义（问句 → 场景 /
同义问题 → 命中同一条），不是内部函数的数值细节。

规模从种子集渐进扩充（目标 100~200 条，SELF_EVOLUTION_PLAN P4-T3）。本文件
纯函数层、不依赖 DB 与 Redis，本地与 CI 均可直接跑。
"""
from dataclasses import dataclass

import pytest

from app.services.ai.experience_service import (
    compute_fingerprint,
    normalize_query_pattern,
    resolve_experience_scene,
    rank_experiences,
)


# --------------------------------------------------------------------------- #
# 组 1：场景判定（关键词降级路径）
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class GoldenScene:
    query: str
    expected_scene: str
    reason: str  # 为什么期望这个场景——策略调整时先读这里再改断言


SCENE_GOLDEN = [
    # --- data：问数据本身（多少、哪些单位、分布、排名）---
    GoldenScene("土地出让金是哪个单位收的", "data", "非税口径真实问句，缺了会把整类判成通用助手"),
    GoldenScene("2022年株洲市非税收入总额是多少", "data", "财政非税 + 取数问法"),
    GoldenScene("医保基金支出异常的单位有哪些", "data", "「异常」归 data：审计语境多指指标异动而非找问题"),
    GoldenScene("三公经费占比多少", "data", "通用取数词「占比」+ 财政领域词"),
    GoldenScene("看下各科室的报销明细", "data", "通用取数词「明细」"),
    # --- law：问条文规定（第几条、怎么规定、依据）---
    GoldenScene("土地出让金管理办法第几条", "law", "同一业务领域可问成两类：问条文是 law，「办法/第几条」优先于领域词"),
    # 已知局限（golden 锁现状并留痕）：「是怎么规定的」类问法在 law 关键词表中
    # 无覆盖（词表只有法规/条例/办法/准则/第几条/处罚/依据），问句里的「非税收入」
    # 会被 data 词表先命中 → 降级路径判 data。这条由 LLM 判定路径纠正；若后续
    # 把「规定」加入 law 词表，需连带更新此条期望。
    GoldenScene("非税收入是怎么规定的", "data", "关键词降级已知局限：'怎么规定'类问法无 law 词覆盖，由 LLM 判定纠正"),
    GoldenScene("这种行为的处罚依据是什么", "law", "「处罚/依据」"),
    # --- report：报告与材料撰写 ---
    GoldenScene("帮我起草一份审计报告", "report", "「起草/审计报告」"),
    GoldenScene("给局里写一份整改汇报材料", "report", "「整改/汇报/材料」"),
    # --- issue：找问题与风险 ---
    GoldenScene("这批付款有没有什么问题", "issue", "「有什么问题」类问法才是找问题"),
    GoldenScene("社保基金有没有违规的情况", "issue", "「违规」优先于领域词「社保」（issue 排在 data 前）"),
    # --- knowledge：查文档资料 ---
    GoldenScene("翻一下上次的项目档案", "knowledge", "「档案」"),
    # --- assistant：兜底 ---
    GoldenScene("你好呀", "assistant", "无关键词、无 turn_kind 时兜底"),
    GoldenScene("今天天气怎么样", "assistant", "闲聊不该被领域词误伤"),
]


@pytest.mark.parametrize("case", SCENE_GOLDEN, ids=[c.query for c in SCENE_GOLDEN])
def test_scene_golden(case: GoldenScene) -> None:
    scene = resolve_experience_scene(None, user_query=case.query)
    assert scene == case.expected_scene, f"{case.query}: {case.reason}"


def test_scene_falls_back_to_turn_kind() -> None:
    """问句无关键词时按 turn_kind 映射兜底（general/未知 → assistant）。"""

    class _Td:
        turn_kind = "data_query"

    assert resolve_experience_scene(_Td(), user_query="那个事情咋样了") == "data"

    class _TdGeneral:
        turn_kind = "general"

    assert resolve_experience_scene(_TdGeneral(), user_query="那个事情咋样了") == "assistant"


# --------------------------------------------------------------------------- #
# 组 2：检索命中（词面重合 + 排序 + 预算截断）
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class GoldenHit:
    query: str
    candidates: tuple[dict, ...]
    expected_top_id: str | None  # None = 期望无人命中（全部低于 MIN_SCORE）


HIT_GOLDEN = [
    GoldenHit(
        query="查一下上月的销售额",
        candidates=(
            {"id": "exp_sales", "query_pattern": "上月销售额统计", "intent": "data_query", "confidence": 0.75},
            {"id": "exp_report", "query_pattern": "写周报的格式要求", "intent": "report", "confidence": 0.95},
        ),
        expected_top_id="exp_sales",
    ),
    GoldenHit(
        query="2022年株洲市非税收入总额",
        candidates=(
            {"id": "exp_non_tax", "query_pattern": "<年份><地区>非税收入总额怎么查", "intent": "data", "confidence": 0.8},
            {"id": "exp_other", "query_pattern": "医保参保人数统计", "intent": "data", "confidence": 0.9},
        ),
        expected_top_id="exp_non_tax",
    ),
]


@pytest.mark.parametrize("case", HIT_GOLDEN, ids=[c.query for c in HIT_GOLDEN])
def test_hit_golden(case: GoldenHit) -> None:
    ranked = rank_experiences(case.query, list(case.candidates))
    if case.expected_top_id is None:
        assert ranked == []
    else:
        assert ranked[0]["id"] == case.expected_top_id


def test_unrelated_query_hits_nothing() -> None:
    """零词面重合的全部出局，高置信度也不能把它们捞回来。"""
    ranked = rank_experiences(
        "帮我写一份周报",
        [{"id": "exp_sales", "query_pattern": "上月销售额统计", "intent": "data_query", "confidence": 1.0}],
    )
    assert ranked == []


def test_placeholder_pattern_still_matches_real_query() -> None:
    """反思产出的占位符模式必须能被真实问句命中（4849e788 修复的回归）。"""
    ranked = rank_experiences(
        "2022年株洲市非税收入总额",
        [{"id": "exp_ph", "query_pattern": "<年份><地区>非税收入总额", "intent": "data", "confidence": 0.8}],
    )
    assert ranked and ranked[0]["id"] == "exp_ph"


def test_same_score_higher_confidence_wins() -> None:
    rows = [
        {"id": "low_conf", "query_pattern": "上月销售额", "intent": "", "confidence": 0.6},
        {"id": "high_conf", "query_pattern": "上月销售额", "intent": "", "confidence": 0.9},
    ]
    ranked = rank_experiences("上月销售额", rows)
    assert ranked[0]["id"] == "high_conf"


# --------------------------------------------------------------------------- #
# 组 3：去重指纹（同一做法不该被反复入库）
# --------------------------------------------------------------------------- #

def test_fingerprint_same_after_punctuation_and_whitespace() -> None:
    """同义表述（多个逗号/空格）必须命中同一条经验。"""
    a = compute_fingerprint("data", "上月销售额统计")
    b = compute_fingerprint("data", "上月销售额统计。 ")
    c = compute_fingerprint("data", "上月销售额统计，")
    assert a == b == c


def test_fingerprint_separates_scenes() -> None:
    assert compute_fingerprint("data", "上月销售额") != compute_fingerprint("law", "上月销售额")


def test_fingerprint_empty_pattern_is_empty() -> None:
    assert compute_fingerprint("data", "，。！") == ""
    assert compute_fingerprint("data", "") == ""


def test_normalize_truncates_long_pattern() -> None:
    from app.services.ai.experience_service import MAX_PATTERN_CHARS

    long_text = "问" * (MAX_PATTERN_CHARS + 50)
    assert len(normalize_query_pattern(long_text)) == MAX_PATTERN_CHARS
