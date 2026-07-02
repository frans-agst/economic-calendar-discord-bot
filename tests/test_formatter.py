"""Tests for Discord embed formatting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from formatter import Formatter
from parser import Event


def _event(minutes_from_now: int = 30, **kwargs) -> Event:
    when = datetime.now(UTC) + timedelta(minutes=minutes_from_now)
    defaults = {
        "title": "Non-Farm Employment Change",
        "currency": "USD",
        "impact": "high",
        "when": when,
    }
    defaults.update(kwargs)
    return Event(**defaults)


def test_reminder_has_both_timezones_and_countdown(config):
    fmt = Formatter(config)
    event = _event(minutes_from_now=30)
    payload = fmt.reminder(event)

    assert payload["content"] == "@everyone"
    assert payload["allowed_mentions"] == {"parse": ["everyone"]}
    embed = payload["embeds"][0]
    field_names = [f["name"] for f in embed["fields"]]
    assert any("New York" in n for n in field_names)
    assert any("WIB" in n for n in field_names)
    countdown = next(f["value"] for f in embed["fields"] if f["name"] == "Countdown")
    assert "m" in countdown  # e.g. "⏳ 29m"


def test_daily_summary_includes_events(config):
    fmt = Formatter(config)
    events = [_event(60), _event(120, title="ECB Rate Decision", currency="EUR")]
    payload = fmt.daily_summary(events, datetime.now(UTC))
    embed = payload["embeds"][0]
    text = embed["description"]
    assert "Non-Farm Employment Change" in text
    assert "ECB Rate Decision" in text
    assert "New York" in text and "WIB" in text


def test_weekly_summary_empty(config):
    fmt = Formatter(config)
    payload = fmt.weekly_summary([], datetime.now(UTC))
    embed = payload["embeds"][0]
    assert "No high-impact events" in embed["description"]


def test_mention_toggle_off(config):
    object.__setattr__(config, "mention_everyone", False)
    fmt = Formatter(config)
    payload = fmt.reminder(_event())
    assert "content" not in payload
    assert payload["allowed_mentions"] == {"parse": []}


def test_all_day_event_renders_all_day(config):
    fmt = Formatter(config)
    event = _event(120, all_day=True, title="Bank Holiday")
    payload = fmt.daily_summary([event], datetime.now(UTC))
    assert "All day" in payload["embeds"][0]["description"]
