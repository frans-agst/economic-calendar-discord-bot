"""Tests for configuration loading and validation."""

from __future__ import annotations

import pytest

from config import ConfigError, load_config


def test_missing_webhook_raises(monkeypatch, tmp_path):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    # Point at a non-existent env file so no real .env is loaded.
    with pytest.raises(ConfigError, match="DISCORD_WEBHOOK_URL"):
        load_config(env_file=str(tmp_path / "nope.env"))


def test_invalid_webhook_scheme(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "http://insecure.example")
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    with pytest.raises(ConfigError, match="https"):
        load_config(env_file=str(tmp_path / "nope.env"))


def test_invalid_timezone(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/webhook/x")
    monkeypatch.setenv("TIMEZONE_PRIMARY", "Mars/Phobos")
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    with pytest.raises(ConfigError, match="timezone"):
        load_config(env_file=str(tmp_path / "nope.env"))


def test_defaults(config):
    assert config.currencies == ("USD", "EUR", "GBP")
    assert config.reminder_lead_minutes == 30
    assert config.high_impact_only is True
    assert config.timezone_secondary_name == "Asia/Jakarta"
    assert config.mention_everyone is True


def test_custom_currencies(monkeypatch, tmp_path):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/webhook/x")
    monkeypatch.setenv("CURRENCIES", "usd, jpy , aud")
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    cfg = load_config(env_file=str(tmp_path / "nope.env"))
    assert cfg.currencies == ("USD", "JPY", "AUD")
