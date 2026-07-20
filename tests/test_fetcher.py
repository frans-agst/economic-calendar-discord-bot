"""Tests for the fetcher's fallback chain and caching."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
import requests

from fetcher import Fetcher, FetchError
from parser import Event


def _events():
    return [
        Event(
            title="NFP",
            currency="USD",
            impact="high",
            when=datetime(2026, 7, 3, 12, 30, tzinfo=UTC),
        )
    ]


def test_first_source_wins(config, monkeypatch):
    fetcher = Fetcher(config)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json", _events)
    called = {"alt": False}

    def _alt():
        called["alt"] = True
        return []

    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json_alt", _alt)
    events = fetcher.get_events()
    assert len(events) == 1
    assert called["alt"] is False  # fallback not reached


def test_falls_back_to_next_source(config, monkeypatch):
    fetcher = Fetcher(config)

    def _boom():
        raise requests.RequestException("primary down")

    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json", _boom)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json_alt", _events)
    events = fetcher.get_events()
    assert len(events) == 1


def test_falls_back_to_cache(config, monkeypatch):
    # Prime the cache via a successful fetch.
    fetcher = Fetcher(config)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json", _events)
    fetcher.get_events()

    # Now make every live source fail; cache should be used.
    def _boom():
        raise requests.RequestException("down")

    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json", _boom)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json_alt", _boom)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_html", _boom)
    object.__setattr__(config, "cache_ttl_seconds", 0)
    events = fetcher.get_events()
    assert len(events) == 1
    assert events[0].title == "NFP"


def test_fresh_cache_avoids_repeated_live_fetches(config, monkeypatch):
    fetcher = Fetcher(config)
    calls = 0

    def _live_events():
        nonlocal calls
        calls += 1
        return _events()

    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json", _live_events)

    assert fetcher.get_events()[0].title == "NFP"
    assert fetcher.get_events()[0].title == "NFP"
    assert calls == 1


def test_raises_when_all_fail_and_no_cache(config, monkeypatch):
    fetcher = Fetcher(config)

    def _boom():
        raise requests.RequestException("down")

    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json", _boom)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json_alt", _boom)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_html", _boom)
    with pytest.raises(FetchError):
        fetcher.get_events()


def test_cache_roundtrip_file(config, monkeypatch):
    fetcher = Fetcher(config)
    monkeypatch.setattr(fetcher, "_fetch_forexfactory_json", _events)
    fetcher.get_events()
    cache_files = list(config.cache_dir.glob("calendar_*.json"))
    assert cache_files
    data = json.loads(cache_files[0].read_text(encoding="utf-8"))
    assert data["events"][0]["title"] == "NFP"
