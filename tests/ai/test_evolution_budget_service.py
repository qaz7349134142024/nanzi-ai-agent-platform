"""离线 LLM 成本预算（P4-T4）纯函数层测试：配置归一与计数键。"""
from datetime import datetime

from app.services.ai.evolution_budget_service import (
    DEFAULT_CONFIG,
    _counter_keys,
    normalize_budget_config,
)


def test_normalize_defaults_when_garbage():
    assert normalize_budget_config(None) == DEFAULT_CONFIG
    assert normalize_budget_config("") == DEFAULT_CONFIG
    assert normalize_budget_config("不是 JSON") == DEFAULT_CONFIG
    assert normalize_budget_config([1, 2]) == DEFAULT_CONFIG


def test_normalize_enabled_and_limits():
    config = normalize_budget_config('{"enabled": true, "daily_max_calls": 5, "monthly_max_calls": 50}')
    assert config["enabled"] is True
    assert config["daily_max_calls"] == 5
    assert config["monthly_max_calls"] == 50


def test_normalize_dirty_fields_fall_back_individually():
    config = normalize_budget_config({"enabled": True, "daily_max_calls": "abc", "monthly_max_calls": -3})
    assert config["enabled"] is True
    assert config["daily_max_calls"] == DEFAULT_CONFIG["daily_max_calls"]
    assert config["monthly_max_calls"] == DEFAULT_CONFIG["monthly_max_calls"]


def test_normalize_zero_means_unlimited():
    config = normalize_budget_config({"daily_max_calls": 0, "monthly_max_calls": 0})
    assert config["daily_max_calls"] == 0
    assert config["monthly_max_calls"] == 0


def test_counter_keys_daily_and_monthly_format():
    daily, monthly = _counter_keys(datetime(2026, 12, 13, 9, 30, 0))
    assert daily.endswith(":20261213")
    assert monthly.endswith(":202612")
