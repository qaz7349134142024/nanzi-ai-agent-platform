"""离线 LLM 成本预算护栏（P4-T4）。

反思、记忆抽取、技能草稿都是离线 LLM 调用：单次便宜，但没有总量护栏时，
一次坏配置（比如反思窗口误配成全量扫描）就可能把供应商账单打穿。这里用
Redis 计数器做日/月两级预算：门禁在调用前查，计数在调用成功后记。

设计取向：
- **fail-open**：配置读取失败或 Redis 不可用一律放行——预算是护栏不是闸门，
  护栏自身故障不该让功能瘫痪；
- 默认关闭（enabled=false 时 check 永远放行、record 是 no-op）——护栏的
  上线也要有人决定；
- 粒度是「调用次数」而不是 token：离线任务的 token 波动大、次数稳定，
  次数上限足以挡住坏配置，又不要求各调用点回传 token 用量。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: system_configs KV 键（JSON：{"enabled": bool, "daily_max_calls": int, "monthly_max_calls": int}）。
CONFIG_KEY = "evolution_llm_budget"

#: Redis 计数键模板（按日 / 按月）。
DAILY_KEY = "evolution:llm:budget:daily:{ymd}"
MONTHLY_KEY = "evolution:llm:budget:monthly:{ym}"

#: TTL：日键 48h（跨自然日余量）、月键 40 天。
_DAILY_TTL_SECONDS = 48 * 3600
_MONTHLY_TTL_SECONDS = 40 * 24 * 3600

DEFAULT_CONFIG = {
    "enabled": False,
    "daily_max_calls": 100,
    "monthly_max_calls": 1000,
}


def normalize_budget_config(raw: Any) -> dict[str, Any]:
    """配置归一：脏值逐字段回退默认（护栏配置坏了不能反过来放大用量）。"""
    result = dict(DEFAULT_CONFIG)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return result
    if not isinstance(raw, dict):
        return result
    for field in ("daily_max_calls", "monthly_max_calls"):
        try:
            value = int(raw.get(field, result[field]))
        except (TypeError, ValueError):
            continue
        if value >= 0:
            result[field] = value
    result["enabled"] = bool(raw.get("enabled", result["enabled"]))
    return result


async def load_budget_config() -> dict[str, Any]:
    """读预算配置；读取失败按默认（关闭）处理。"""
    from app.services.config_service import ConfigService

    try:
        raw = await ConfigService.get(CONFIG_KEY, "")
    except Exception:
        return dict(DEFAULT_CONFIG)
    return normalize_budget_config(raw)


def _counter_keys(now: Optional[datetime] = None) -> tuple[str, str]:
    now = now or datetime.now()
    return (
        DAILY_KEY.format(ymd=now.strftime("%Y%m%d")),
        MONTHLY_KEY.format(ym=now.strftime("%Y%m")),
    )


async def check_llm_budget(*, now: Optional[datetime] = None) -> dict[str, Any]:
    """预算门禁：调用前查。返回 {allowed, reason, daily_used, monthly_used}。

    fail-open 三条路径：配置读不到、Redis 不可用、检查过程异常——都放行，
    只在日志里留痕。预算挡的是「坏配置放大用量」，不是可用性。
    """
    config = await load_budget_config()
    if not config.get("enabled"):
        return {"allowed": True, "reason": "disabled", "daily_used": None, "monthly_used": None}
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return {
                "allowed": True,
                "reason": "no_redis",
                "daily_used": None,
                "monthly_used": None,
            }
        daily_key, monthly_key = _counter_keys(now)
        daily_used = int(await redis.get(daily_key) or 0)
        monthly_used = int(await redis.get(monthly_key) or 0)
    except Exception as exc:
        logger.warning("[EvolutionBudget] check failed (fail-open): %s", exc)
        return {
            "allowed": True,
            "reason": "budget_check_failed",
            "daily_used": None,
            "monthly_used": None,
        }

    if config["daily_max_calls"] > 0 and daily_used >= config["daily_max_calls"]:
        return {
            "allowed": False,
            "reason": "daily_budget_exhausted",
            "daily_used": daily_used,
            "monthly_used": monthly_used,
        }
    if config["monthly_max_calls"] > 0 and monthly_used >= config["monthly_max_calls"]:
        return {
            "allowed": False,
            "reason": "monthly_budget_exhausted",
            "daily_used": daily_used,
            "monthly_used": monthly_used,
        }
    return {
        "allowed": True,
        "reason": "ok",
        "daily_used": daily_used,
        "monthly_used": monthly_used,
    }


async def record_llm_spend(*, calls: int = 1, now: Optional[datetime] = None) -> None:
    """记账：LLM 调用成功后 INCR 日/月计数器。失败静默（计数丢失只意味着略超）。"""
    if calls <= 0:
        return
    try:
        from app.core.redis import get_redis

        redis = await get_redis()
        if not redis:
            return
        daily_key, monthly_key = _counter_keys(now)
        pipe = redis.pipeline(transaction=False)
        pipe.incrby(daily_key, calls)
        pipe.expire(daily_key, _DAILY_TTL_SECONDS)
        pipe.incrby(monthly_key, calls)
        pipe.expire(monthly_key, _MONTHLY_TTL_SECONDS)
        await pipe.execute()
    except Exception:
        return
