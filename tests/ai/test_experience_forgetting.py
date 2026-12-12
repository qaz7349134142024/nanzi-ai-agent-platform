"""经验遗忘：过期判定。

核心不是「时间到了就淘汰」，而是「**生效过**、后来没人再用」才算过期。
没被检索到过的经验可能只是场景稀疏或刚建立，用时间判它过期是错的。
"""
from datetime import datetime, timedelta

from app.services.ai.experience_service import STALE_TTL_DAYS, is_stale, stale_cutoff

NOW = datetime(2026, 12, 12, 12, 0, 0)


def test_never_used_is_not_stale():
    """从没被检索到的经验不算过期。"""
    old = NOW - timedelta(days=365)
    assert is_stale(use_count=0, updated_at=old, now=NOW) is False


def test_used_but_long_idle_is_stale():
    old = NOW - timedelta(days=STALE_TTL_DAYS + 1)
    assert is_stale(use_count=3, updated_at=old, now=NOW) is True


def test_recently_used_is_fresh():
    recent = NOW - timedelta(days=1)
    assert is_stale(use_count=3, updated_at=recent, now=NOW) is False


def test_boundary_of_ttl_still_counts_as_fresh():
    exact = NOW - timedelta(days=STALE_TTL_DAYS)
    assert is_stale(use_count=1, updated_at=exact, now=NOW) is False


def test_missing_timestamp_is_not_stale():
    """缺时间戳时宁可保留：误判过期会让好经验消失，误判新鲜只是多注入一次。"""
    assert is_stale(use_count=5, updated_at=None, now=NOW) is False


def test_cutoff_reflects_ttl_and_never_goes_zero():
    assert stale_cutoff(ttl_days=30, now=NOW) == NOW - timedelta(days=30)
    # ttl 传 0 或负数时至少按 1 天算，避免把「刚刚更新」也判成过期
    assert stale_cutoff(ttl_days=0, now=NOW) == NOW - timedelta(days=1)
