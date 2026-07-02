"""Tests for the StateStore de-duplication and Notifier retry logic."""

from __future__ import annotations

import requests

from notifier import Notifier, StateStore


def test_state_store_mark_and_seen(tmp_path):
    store = StateStore(tmp_path / "state.json")
    assert not store.seen("reminder:abc")
    assert store.mark_if_new("reminder:abc") is True
    assert store.seen("reminder:abc")
    # Second attempt is a no-op.
    assert store.mark_if_new("reminder:abc") is False


def test_state_store_persists_across_instances(tmp_path):
    path = tmp_path / "state.json"
    StateStore(path).mark("daily:2026-07-02")
    reopened = StateStore(path)
    assert reopened.seen("daily:2026-07-02")


class _FakeResponse:
    def __init__(self, status_code, json_body=None, headers=None):
        self.status_code = status_code
        self._json = json_body or {}
        self.headers = headers or {}

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"status {self.status_code}")


class _FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0
        self.headers = {}

    def post(self, url, json=None, timeout=None):
        self.calls += 1
        return self._responses.pop(0)


def test_notifier_success(config):
    session = _FakeSession([_FakeResponse(204)])
    notifier = Notifier(config, session=session)
    assert notifier.send({"content": "hi"}) is True
    assert session.calls == 1


def test_notifier_retries_on_rate_limit(config, monkeypatch):
    # First a 429 with a tiny retry_after, then success.
    session = _FakeSession(
        [
            _FakeResponse(429, json_body={"retry_after": 0.0}),
            _FakeResponse(204),
        ]
    )
    monkeypatch.setattr("notifier.time.sleep", lambda *_: None)
    notifier = Notifier(config, session=session)
    assert notifier.send({"content": "hi"}) is True
    assert session.calls == 2


def test_notifier_gives_up_after_retries(config, monkeypatch):
    responses = [_FakeResponse(500) for _ in range(config.max_retries)]
    session = _FakeSession(responses)
    monkeypatch.setattr("notifier.time.sleep", lambda *_: None)
    notifier = Notifier(config, session=session)
    assert notifier.send({"content": "hi"}) is False
    assert session.calls == config.max_retries
