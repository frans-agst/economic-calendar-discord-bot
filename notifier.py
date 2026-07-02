"""Discord webhook delivery and de-duplication state.

:class:`Notifier` posts embed payloads to the configured Discord webhook with
retry and Discord rate-limit handling. :class:`StateStore` persists which
notifications have already been sent so restarts never spam a channel.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

from config import Config

logger = logging.getLogger(__name__)


class NotifyError(RuntimeError):
    """Raised when a notification could not be delivered."""


class StateStore:
    """Thread-safe JSON-backed store of already-sent notification keys.

    Keys are opaque strings (e.g. ``reminder:<uid>`` or ``daily:2026-07-02``).
    Entries older than the retention window are pruned automatically to keep the
    file small.
    """

    def __init__(self, path: Path, retention_days: int = 30) -> None:
        self.path = path
        self.retention = timedelta(days=retention_days)
        self._lock = threading.Lock()
        self._data: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._data = {str(k): str(v) for k, v in raw.items()}
        except (OSError, ValueError) as exc:
            logger.warning("Could not read state file %s: %s", self.path, exc)
            self._data = {}
        self._prune()

    def _prune(self) -> None:
        cutoff = datetime.now(UTC) - self.retention
        fresh: dict[str, str] = {}
        for key, ts in self._data.items():
            try:
                if datetime.fromisoformat(ts) >= cutoff:
                    fresh[key] = ts
            except ValueError:
                continue
        self._data = fresh

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:  # pragma: no cover - disk issues
            logger.warning("Could not write state file %s: %s", self.path, exc)

    def seen(self, key: str) -> bool:
        with self._lock:
            return key in self._data

    def mark(self, key: str) -> None:
        with self._lock:
            self._data[key] = datetime.now(UTC).isoformat()
            self._flush()

    def mark_if_new(self, key: str) -> bool:
        """Atomically mark ``key`` and return True only if it was new."""
        with self._lock:
            if key in self._data:
                return False
            self._data[key] = datetime.now(UTC).isoformat()
            self._flush()
            return True


class Notifier:
    """Posts payloads to a Discord webhook with retry + rate-limit handling."""

    def __init__(self, config: Config, session: requests.Session | None = None) -> None:
        self.config = config
        self.webhook_url = config.discord_webhook_url
        self._session = session or requests.Session()
        self._session.headers.setdefault("User-Agent", config.user_agent)

    def send(self, payload: dict) -> bool:
        """Send a webhook payload. Returns True on success.

        Handles HTTP 429 (rate limit) by honouring the ``retry_after`` field and
        retries transient network/server errors with exponential backoff.
        """
        attempts = max(1, self.config.max_retries)
        last_error: str | None = None
        for attempt in range(1, attempts + 1):
            try:
                response = self._session.post(
                    self.webhook_url,
                    json=payload,
                    timeout=self.config.http_timeout_seconds,
                )
                if response.status_code == 429:
                    delay = self._rate_limit_delay(response)
                    logger.warning("Discord rate limited; retrying in %.2fs", delay)
                    time.sleep(delay)
                    continue
                if response.status_code in (500, 502, 503, 504):
                    raise requests.HTTPError(
                        f"Discord server error {response.status_code}"
                    )
                response.raise_for_status()
                logger.debug("Notification delivered (HTTP %s)", response.status_code)
                return True
            except requests.RequestException as exc:
                last_error = str(exc)
                if attempt >= attempts:
                    break
                delay = self.config.retry_backoff_seconds * (2 ** (attempt - 1))
                logger.warning(
                    "Webhook send failed (attempt %d/%d): %s — retrying in %.1fs",
                    attempt,
                    attempts,
                    exc,
                    delay,
                )
                time.sleep(delay)
        logger.error("Failed to deliver notification: %s", last_error)
        return False

    def send_or_raise(self, payload: dict) -> None:
        if not self.send(payload):
            raise NotifyError("Notification delivery failed after retries")

    @staticmethod
    def _rate_limit_delay(response: requests.Response) -> float:
        # Discord returns retry_after in the JSON body (seconds) and/or headers.
        try:
            body = response.json()
            if isinstance(body, dict) and "retry_after" in body:
                return min(float(body["retry_after"]) + 0.25, 60.0)
        except ValueError:
            pass
        header = response.headers.get("Retry-After")
        if header:
            try:
                return min(float(header) + 0.25, 60.0)
            except ValueError:
                pass
        return 2.0
