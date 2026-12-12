"""经验检索：词法重合度与排序契约。

这些断言锁的是「什么算同一类问题」。中文没有空格，若按整段切分，「查一下上月的
销售额」与「上月销售额统计」会被判成零相关——而业务上它们显然是同一类。所以
2-gram 切片是这条链路正确性的基础，必须有测试盯着。
"""
from app.services.ai.experience_service import (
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
