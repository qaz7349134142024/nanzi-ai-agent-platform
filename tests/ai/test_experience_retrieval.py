"""经验检索：词法重合度与排序契约。

这些断言锁的是「什么算同一类问题」。中文没有空格，若按整段切分，「查一下上月的
销售额」与「上月销售额统计」会被判成零相关——而业务上它们显然是同一类。所以
2-gram 切片是这条链路正确性的基础，必须有测试盯着。
"""
from app.services.ai.experience_service import (
    resolve_experience_scene,
    extract_terms,
    rank_experiences,
    score_experience,
)


def test_terms_use_bigrams_for_chinese():
    terms = extract_terms("上月销售额")
    assert "上月" in terms
    assert "月销" in terms
    # 单字不成词，否则「额」这类字会把无关问题连起来
    assert "额" not in terms


def test_same_intent_different_wording_still_overlaps():
    """整段切分会判这两句无关，2-gram 才抓得到。"""
    score = score_experience(
        "查一下上月的销售额",
        query_pattern="上月销售额统计",
        confidence=0.9,
    )
    assert score > 0.15


def test_unrelated_query_scores_zero():
    """零词面重合直接判不匹配，不能靠高置信度加权拿到及格分。"""
    score = score_experience(
        "帮我写一份周报",
        query_pattern="上月销售额统计",
        intent="data_query",
        confidence=1.0,
    )
    assert score == 0.0


def test_confidence_contributes_but_cannot_dominate():
    base = {"query_pattern": "上月销售额统计"}
    low = score_experience("上月销售额", confidence=0.2, **base)
    high = score_experience("上月销售额", confidence=0.95, **base)
    assert high > low
    assert high - low < 0.25


def test_blank_query_or_pattern_scores_zero():
    assert score_experience("", query_pattern="上月销售额") == 0.0
    assert score_experience("上月销售额", query_pattern="") == 0.0


def test_rank_filters_unrelated_and_truncates():
    rows = [
        {"id": "a", "query_pattern": "上月销售额统计", "intent": "data_query", "confidence": 0.9},
        {"id": "b", "query_pattern": "上月销售额统计", "intent": "data_query", "confidence": 0.7},
        {"id": "c", "query_pattern": "写周报模板", "intent": "general", "confidence": 0.9},
    ]
    ranked = rank_experiences("上月销售额怎么算", rows, top_k=2)
    assert [item["id"] for item in ranked] == ["a", "b"]
    assert all(item["score"] > 0 for item in ranked)


def test_rank_tie_breaks_by_confidence():
    rows = [
        {"id": "low", "query_pattern": "月度销售", "intent": "", "confidence": 0.6},
        {"id": "high", "query_pattern": "月度销售", "intent": "", "confidence": 0.95},
    ]
    ranked = rank_experiences("月度销售", rows, top_k=2)
    assert [item["id"] for item in ranked] == ["high", "low"]


def test_rank_returns_empty_for_blank_query():
    assert rank_experiences("", [{"id": "a", "query_pattern": "x"}]) == []


def test_audit_business_scenes_are_recognized():
    """审计人员的三类高频工作必须各自成场景，做法不能互相迁移。"""
    from types import SimpleNamespace

    decision = SimpleNamespace(turn_kind="knowledge")
    assert resolve_experience_scene(decision, user_query="某条例第几条怎么规定的") == "law"
    assert resolve_experience_scene(decision, user_query="帮我起草整改报告") == "report"
    assert resolve_experience_scene(decision, user_query="这批数据有什么疑点") == "issue"


def test_business_keywords_beat_route_kind():
    """路由判成 knowledge，但问题本身是法规查询时，场景应取 law。"""
    from types import SimpleNamespace

    decision = SimpleNamespace(turn_kind="knowledge")
    assert resolve_experience_scene(decision, user_query="审计准则对函证有什么要求") == "law"


def test_plain_question_falls_back_to_route_kind():
    from types import SimpleNamespace

    assert resolve_experience_scene(
        SimpleNamespace(turn_kind="data_query"), user_query="上月销售额是多少"
    ) == "data"
    assert resolve_experience_scene(SimpleNamespace(turn_kind="general"), user_query="你好") == "assistant"


def test_data_and_knowledge_keywords_work_without_route_help():
    """路由判成 general 时，数据与知识问题仍要落到正确场景。

    这是实测发现的缺口：只给 law/report/issue 配关键词时，数据类问题会掉进
    assistant，库里的数据经验永远检索不到。
    """
    from types import SimpleNamespace

    general = SimpleNamespace(turn_kind="general")
    assert resolve_experience_scene(general, user_query="上月销售额是多少") == "data"
    assert resolve_experience_scene(general, user_query="这个项目的背景资料") == "knowledge"
    assert resolve_experience_scene(general, user_query="供应商台账明细") == "data"


def test_audit_bigdata_domains_map_to_data_scene():
    """审计大数据分析的典型领域（财政/财务/医保/公积金/社保）都属于 data。"""
    from types import SimpleNamespace

    general = SimpleNamespace(turn_kind="general")
    for query in (
        "财政数据分析",
        "医保基金支出异常分析",
        "公积金缴存情况统计",
        "三公经费超标的单位有哪些",
        "专项资金拨付到哪些单位了",
        "社保参保人数比对",
        "凭证抽查结果汇总",
        "财务往来款余额",
    ):
        assert resolve_experience_scene(general, user_query=query) == "data", query


def test_regulation_wording_wins_over_domain_keywords():
    """含「财政/医保」但同时是条款查询时，仍应判 law。"""
    from types import SimpleNamespace

    general = SimpleNamespace(turn_kind="general")
    assert resolve_experience_scene(general, user_query="财政资金管理办法第几条") == "law"
    assert resolve_experience_scene(general, user_query="医保条例对报销有哪些规定") == "law"


def test_anomaly_belongs_to_data_while_suspicion_belongs_to_issue():
    """「异常」是看指标异动，「疑点/问题线索」才是找问题。"""
    from types import SimpleNamespace

    general = SimpleNamespace(turn_kind="general")
    assert resolve_experience_scene(general, user_query="医保基金支出异常分析") == "data"
    assert resolve_experience_scene(general, user_query="这批数据有哪些疑点") == "issue"
    assert resolve_experience_scene(general, user_query="有没有围标串标的问题线索") == "issue"


def test_real_audit_questions_from_live_fiscal_db():
    """这些问句取自真实财政库（株洲市 2022 年非税收入）的探索过程。

    两条都曾判错：「土地出让金…」当时没进 data 词表判成 assistant；
    「交警罚款…有什么问题」因缺「有什么问题」判成 assistant。真实问句是校准
    关键词的唯一可靠来源。
    """
    from types import SimpleNamespace

    general = SimpleNamespace(turn_kind="general")
    assert resolve_experience_scene(general, user_query="2022年株洲非税收入一共多少") == "data"
    assert resolve_experience_scene(general, user_query="土地出让金是哪个单位收的") == "data"
    assert resolve_experience_scene(general, user_query="非税收入里土地出让金占比") == "data"
    assert resolve_experience_scene(general, user_query="交警罚款数据有什么问题") == "issue"


def test_placeholders_are_stripped_before_matching():
    """反思产出的模式常把具体值抽象成占位符，检索必须先剥掉它们。

    实测：`<年份><地区>非税收入总额` 与真实问句几乎无词面重合，提炼出的经验
    永远检索不到——泛化反而成了不可见。
    """
    from app.services.ai.experience_service import score_experience, strip_placeholders

    assert strip_placeholders("<年份><地区>非税收入总额") == "非税收入总额"
    query = "2022年株洲市非税收入总额是多少"
    assert score_experience(query, query_pattern="<年份><地区>非税收入总额", confidence=0.75) > 0.15
