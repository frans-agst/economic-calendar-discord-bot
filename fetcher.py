"""Data fetching with retry, multi-source fallback and caching.

The fetcher tries a chain of economic-calendar sources in order and returns the
first one that yields events. Every successful response is cached to disk; if
*all* live sources fail (network outage, HTML changes, rate limiting) the most
recent cache is used so the application keeps working instead of crashing.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

import requests

from config import Config
from parser import (
    Event,
    ParseError,
    parse_forexfactory_html,
    parse_forexfactory_json,
    parse_generic_json,
)

logger = logging.getLogger(__name__)

# ForexFactory publishes a machine-readable weekly JSON feed. We prefer it over
# scraping HTML. The "thisweek" feed is refreshed continuously.
FOREXFACTORY_JSON_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
FOREXFACTORY_JSON_NEXT_URL = "https://nfs.faireconomy.media/ff_calendar_nextweek.json"
# Same publisher, alternative host used as a second attempt.
FOREXFACTORY_JSON_ALT_URL = (
    "https://cdn-nfs.faireconomy.media/ff_calendar_thisweek.json"
)
FOREXFACTORY_HTML_URL = "https://www.forexfactory.com/calendar"


class FetchError(RuntimeError):
    """Raised when no source (live or cached) could provide data."""


class Fetcher:
    """Fetches and caches economic-calendar events from multiple sources."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._session = requests.Session()
        self._session.headers.update(
            {
                "User-Agent": config.user_agent,
                "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        self.cache_dir = config.cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # Ordered fallback chain. First to yield events wins. Bound methods are
        # resolved lazily in get_events() so tests can monkeypatch them.
        self._source_specs: tuple[tuple[str, str], ...] = (
            ("forexfactory-json", "_fetch_forexfactory_json"),
            ("forexfactory-json-alt", "_fetch_forexfactory_json_alt"),
            ("forexfactory-html", "_fetch_forexfactory_html"),
        )

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def get_events(self, *, use_cache_on_failure: bool = True) -> list[Event]:
        """Fetch events, trying each source and falling back to cache.

        Returns:
            A list of parsed (unfiltered) events.

        Raises:
            FetchError: If every source fails and no usable cache exists.
        """
        if self.config.cache_ttl_seconds > 0:
            cached = self._read_latest_cache(
                max_age_seconds=self.config.cache_ttl_seconds
            )
            if cached:
                logger.debug("Using %d events from fresh calendar cache", len(cached))
                return cached

        errors: list[str] = []
        for name, method_name in self._source_specs:
            fetch = getattr(self, method_name)
            try:
                events = fetch()
                if events:
                    self._write_cache(name, events)
                    logger.info("Fetched %d events from source '%s'", len(events), name)
                    return events
                logger.warning("Source '%s' returned no events", name)
                errors.append(f"{name}: empty")
            except Exception as exc:  # noqa: BLE001 - resilience is the point
                logger.warning("Source '%s' failed: %s", name, exc)
                errors.append(f"{name}: {exc}")

        if use_cache_on_failure:
            cached = self._read_latest_cache()
            if cached:
                logger.warning(
                    "All live sources failed; serving %d events from cache",
                    len(cached),
                )
                return cached

        raise FetchError(
            "All calendar sources failed and no cache is available: "
            + "; ".join(errors)
        )

    # ------------------------------------------------------------------ #
    # Sources
    # ------------------------------------------------------------------ #
    def _fetch_forexfactory_json(self) -> list[Event]:
        events: list[Event] = []
        for url in (FOREXFACTORY_JSON_URL, FOREXFACTORY_JSON_NEXT_URL):
            try:
                payload = self._get_json(url)
                events.extend(parse_forexfactory_json(payload))
            except (ParseError, requests.RequestException) as exc:
                # thisweek is required; nextweek is best-effort.
                if url == FOREXFACTORY_JSON_URL:
                    raise
                logger.debug("Optional feed %s failed: %s", url, exc)
        return events

    def _fetch_forexfactory_json_alt(self) -> list[Event]:
        payload = self._get_json(FOREXFACTORY_JSON_ALT_URL)
        return parse_generic_json(payload, source="forexfactory-json-alt")

    def _fetch_forexfactory_html(self) -> list[Event]:
        html = self._get_text(FOREXFACTORY_HTML_URL)
        now = datetime.now(UTC)
        return parse_forexfactory_html(html, now)

    # ------------------------------------------------------------------ #
    # HTTP with retry / backoff
    # ------------------------------------------------------------------ #
    def _get_json(self, url: str):
        response = self._request(url)
        try:
            return response.json()
        except ValueError as exc:
            raise ParseError(f"Response from {url} is not valid JSON") from exc

    def _get_text(self, url: str) -> str:
        return self._request(url).text

    def _request(self, url: str) -> requests.Response:
        """GET ``url`` with exponential backoff on transient failures."""
        last_exc: Exception | None = None
        for attempt in range(1, self.config.max_retries + 1):
            try:
                response = self._session.get(
                    url, timeout=self.config.http_timeout_seconds
                )
                # Retry on server errors and rate limits; fail fast on 4xx.
                if response.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(
                        f"{response.status_code} for {url}", response=response
                    )
                response.raise_for_status()
                return response
            except requests.RequestException as exc:
                last_exc = exc
                if attempt >= self.config.max_retries:
                    break
                delay = self._backoff_delay(attempt, exc)
                logger.debug(
                    "Request to %s failed (attempt %d/%d): %s — retrying in %.1fs",
                    url,
                    attempt,
                    self.config.max_retries,
                    exc,
                    delay,
                )
                time.sleep(delay)
        raise requests.RequestException(
            f"Failed to GET {url} after {self.config.max_retries} attempts: {last_exc}"
        )

    def _backoff_delay(self, attempt: int, exc: Exception) -> float:
        # Honour Retry-After when the server provides it (rate limiting).
        retry_after = getattr(getattr(exc, "response", None), "headers", {})
        if retry_after:
            value = retry_after.get("Retry-After")
            if value:
                try:
                    return min(float(value), 60.0)
                except (TypeError, ValueError):
                    pass
        return self.config.retry_backoff_seconds * (2 ** (attempt - 1))

    # ------------------------------------------------------------------ #
    # Caching
    # ------------------------------------------------------------------ #
    def _cache_path(self, source: str) -> Path:
        return self.cache_dir / f"calendar_{source}.json"

    def _write_cache(self, source: str, events: list[Event]) -> None:
        payload = {
            "fetched_at": datetime.now(UTC).isoformat(),
            "source": source,
            "events": [_event_to_dict(e) for e in events],
        }
        path = self._cache_path(source)
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(path)  # atomic on POSIX and Windows
        except OSError as exc:  # pragma: no cover - disk issues
            logger.warning("Failed to write cache %s: %s", path, exc)

    def _read_latest_cache(self, *, max_age_seconds: int | None = None) -> list[Event]:
        """Return events from the most recently written cache file, if any."""
        candidates = sorted(
            self.cache_dir.glob("calendar_*.json"),
            key=lambda p: p.stat().st_mtime if p.exists() else 0,
            reverse=True,
        )
        for path in candidates:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if max_age_seconds is not None:
                    fetched_at = datetime.fromisoformat(str(data["fetched_at"]))
                    if fetched_at.tzinfo is None:
                        fetched_at = fetched_at.replace(tzinfo=UTC)
                    age = (
                        datetime.now(UTC) - fetched_at.astimezone(UTC)
                    ).total_seconds()
                    if age > max_age_seconds:
                        continue
                events = [_event_from_dict(d) for d in data.get("events", [])]
                if events:
                    return events
            except (OSError, TypeError, ValueError, KeyError) as exc:
                logger.debug("Ignoring unreadable cache %s: %s", path, exc)
        return []


def _event_to_dict(event: Event) -> dict:
    return {
        "title": event.title,
        "currency": event.currency,
        "impact": event.impact,
        "when": event.when.isoformat(),
        "all_day": event.all_day,
        "forecast": event.forecast,
        "previous": event.previous,
        "actual": event.actual,
        "source": event.source,
    }


def _event_from_dict(data: dict) -> Event:
    return Event(
        title=data["title"],
        currency=data["currency"],
        impact=data["impact"],
        when=datetime.fromisoformat(data["when"]),
        all_day=bool(data.get("all_day", False)),
        forecast=data.get("forecast"),
        previous=data.get("previous"),
        actual=data.get("actual"),
        source=data.get("source", "cache"),
    )
