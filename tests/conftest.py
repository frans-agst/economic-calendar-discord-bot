"""Shared pytest fixtures.

Adds the project root to ``sys.path`` so the flat module layout (``config``,
``parser``, ...) is importable, and provides a ready-to-use Config fixture.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def config(tmp_path, monkeypatch):
    """A valid Config pointing at temporary cache/log directories."""
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.test/webhook/abc")
    monkeypatch.setenv("TIMEZONE_PRIMARY", "America/New_York")
    monkeypatch.setenv("TIMEZONE_SECONDARY", "Asia/Jakarta")
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("STATE_FILE", str(tmp_path / "cache" / "state.json"))

    from config import load_config

    return load_config()
