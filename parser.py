"""Parsing and normalization of economic-calendar data.

This module defines the canonical :class:`Event` model and the logic to turn
raw payloads from various sources (ForexFactory JSON, a fallback JSON feed, and
an HTML scrape) into a list of normalized, timezone-aware events.

Keeping every source funnel into one model means the rest of the application
(formatter, notifier, scheduler) never needs to know where the data came from.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# Words ForexFactory / other feeds use to denote high impact.
_HIGH_IMPACT_TOKENS = {"high", "red", "3", "high impact expected"}

# Impact colour classes seen in ForexFactory HTML (icon--ff-impact-red, etc.).
_HTML_IMPACT_RE = re.compile(r"impact-(\w+)")
_HTML_TIMEZONE_RE = re.compile(r"\btimezone_name\s*:\s*['\"]([^'\"]+)['\"]")


class ParseError(RuntimeError):
    """Raised when a payload cannot be parsed into events."""


@dataclass(frozen=True, slots=True)
class Event:
    """A single economic-calendar event, normalized and timezone-aware.

    ``when`` is always stored as an aware UTC datetime. ``all_day`` marks events
    that have a date but no meaningful clock time (e.g. bank holidays or
    "Tentative"/"All Day" entries), so formatters can render them sensibly.
    """

    title: str
    currency: str
    impact: str
    when: datetime  # aware, UTC
    all_day: bool = False
    forecast: str | None = None
    previous: str | None = None
    actual: str | None = None
    source: str = "unknown"

    @property
    def uid(self) -> str:
        """Stable identifier used for de-duplication across runs and sources.

        Based on the day, currency and normalized title rather than the exact
        timestamp, so that a small time correction from a fallback source does
        not resurface an already-notified event.
        """
        key = f"{self.when.date().isoformat()}|{self.currency}|{_norm(self.title)}"
        return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]

    def when_in(self, tz: ZoneInfo) -> datetime:
        """Return this event's time converted to ``tz``."""
        return self.when.astimezone(tz)

    def is_high_impact(self) -> bool:
        return self.impact.strip().lower() in {"high", "red"}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _normalize_impact(raw: Any) -> str:
    """Map assorted impact encodings to one of high/medium/low/holiday."""
    if raw is None:
        return "unknown"
    token = str(raw).strip().lower()
    if token in {"high", "red", "3", "high impact expected"}:
        return "high"
    if token in {"medium", "orange", "ora", "2", "medium impact expected"}:
        return "medium"
    if token in {"low", "yellow", "yel", "1", "low impact expected"}:
        return "low"
    if token in {
        "holiday",
        "grey",
        "gray",
        "gra",
        "gry",
        "0",
        "non-economic",
    }:
        return "holiday"
    return token or "unknown"


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def is_high_impact_token(raw: Any) -> bool:
    return str(raw).strip().lower() in _HIGH_IMPACT_TOKENS


# --------------------------------------------------------------------------- #
# ForexFactory JSON (nfs.faireconomy.media / ff calendar json feed)
# --------------------------------------------------------------------------- #
def parse_forexfactory_json(payload: Any) -> list[Event]:
    """Parse the ForexFactory weekly JSON feed.

    The feed is a list of objects with keys such as ``title``, ``country``,
    ``date`` (ISO 8601 with offset), ``impact``, ``forecast``, ``previous``.
    """
    if not isinstance(payload, list):
        raise ParseError("ForexFactory JSON payload is not a list")

    events: list[Event] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        title = _clean(row.get("title"))
        currency = _clean(row.get("country")) or _clean(row.get("currency"))
        date_raw = row.get("date")
        if not title or not currency or not date_raw:
            continue

        when, all_day = _parse_iso_datetime(str(date_raw))
        if when is None:
            continue

        events.append(
            Event(
                title=title,
                currency=currency.upper(),
                impact=_normalize_impact(row.get("impact")),
                when=when,
                all_day=all_day,
                forecast=_clean(row.get("forecast")),
                previous=_clean(row.get("previous")),
                actual=_clean(row.get("actual")),
                source="forexfactory",
            )
        )
    logger.debug("Parsed %d events from ForexFactory JSON", len(events))
    return events


# --------------------------------------------------------------------------- #
# Generic JSON fallback (same shape as FF, tolerant of alternative keys)
# --------------------------------------------------------------------------- #
def parse_generic_json(payload: Any, source: str = "fallback-json") -> list[Event]:
    """Parse a generic JSON economic-calendar feed.

    Accepts either a bare list or an object wrapping the list under common keys
    (``events``, ``data``, ``result``). Key names are matched leniently.
    """
    rows = _extract_rows(payload)
    events: list[Event] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = _first(row, ("title", "event", "name", "eventName"))
        currency = _first(row, ("currency", "country", "countryCode", "symbol"))
        # Fetch the raw date value (may be int epoch) without stringifying it.
        date_raw = _first_raw(
            row, ("date", "datetime", "dateUtc", "timestamp", "time", "start")
        )
        if not title or not currency or date_raw is None:
            continue

        when, all_day = _parse_any_datetime(date_raw)
        if when is None:
            continue

        impact = _first(row, ("impact", "importance", "volatility", "impact_level"))
        events.append(
            Event(
                title=title,
                currency=str(currency).upper()[:3]
                if len(str(currency)) <= 3
                else str(currency).upper(),
                impact=_normalize_impact(impact),
                when=when,
                all_day=all_day,
                forecast=_first(row, ("forecast", "estimate", "consensus")),
                previous=_first(row, ("previous", "prior", "prev")),
                actual=_first(row, ("actual", "actualValue")),
                source=source,
            )
        )
    logger.debug("Parsed %d events from %s", len(events), source)
    return events


# --------------------------------------------------------------------------- #
# HTML fallback (last resort — scrape the ForexFactory calendar table)
# --------------------------------------------------------------------------- #
def parse_forexfactory_html(html: str, day: datetime) -> list[Event]:
    """Best-effort scrape of the ForexFactory HTML calendar page.

    ``day`` supplies the date context (the HTML table only carries clock times
    within rows once a date header is seen). Requires ``beautifulsoup4``.

    This is intentionally defensive: HTML structure changes often, so failures
    here should degrade gracefully to an empty list rather than raise.
    """
    try:
        from bs4 import BeautifulSoup
    except ImportError:  # pragma: no cover - optional dependency
        logger.warning("beautifulsoup4 not installed; cannot parse HTML fallback")
        return []

    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception as exc:  # pragma: no cover - parser robustness
        logger.warning("Failed to build HTML parser: %s", exc)
        return []

    page_timezone = _extract_html_timezone(html)
    events: list[Event] = []
    current_date = day.date()
    last_time: str | None = None

    rows = soup.select("tr.calendar__row, tr.calendar_row")
    for row in rows:
        try:
            date_cell = row.select_one(".calendar__date, .date")
            if date_cell and date_cell.get_text(strip=True):
                parsed = _parse_html_date(date_cell.get_text(strip=True), day)
                if parsed is not None:
                    current_date = parsed

            currency_cell = row.select_one(".calendar__currency, .currency")
            title_cell = row.select_one(".calendar__event, .event")
            time_cell = row.select_one(".calendar__time, .time")
            # Select the nested icon first. A combined selector that also
            # includes the outer cell returns the parent in document order,
            # hiding classes such as ``icon--ff-impact-red`` on the span.
            impact_cell = row.select_one(".calendar__impact span, .impact span")
            if impact_cell is None:
                impact_cell = row.select_one(".calendar__impact, .impact")
            if not currency_cell or not title_cell:
                continue

            title = title_cell.get_text(strip=True)
            currency = currency_cell.get_text(strip=True).upper()
            if not title or not currency:
                continue

            time_text = time_cell.get_text(strip=True) if time_cell else ""
            if time_text:
                last_time = time_text

            impact = "unknown"
            if impact_cell is not None:
                raw_class = impact_cell.get("class")
                if isinstance(raw_class, str):
                    class_list = [raw_class]
                elif isinstance(raw_class, list):
                    class_list = [str(c) for c in raw_class]
                else:
                    class_list = []
                match = _HTML_IMPACT_RE.search(" ".join(class_list))
                title_attr = impact_cell.get("title")
                if match:
                    impact = _normalize_impact(match.group(1))
                elif title_attr:
                    impact = _normalize_impact(title_attr)

            when, all_day = _combine_html_datetime(
                current_date, last_time, page_timezone
            )
            if when is None:
                continue

            events.append(
                Event(
                    title=title,
                    currency=currency,
                    impact=impact,
                    when=when,
                    all_day=all_day,
                    source="forexfactory-html",
                )
            )
        except Exception as exc:  # pragma: no cover - per-row robustness
            logger.debug("Skipping malformed HTML row: %s", exc)
            continue

    logger.debug("Parsed %d events from ForexFactory HTML", len(events))
    return events


# --------------------------------------------------------------------------- #
# Filtering
# --------------------------------------------------------------------------- #
def filter_events(
    events: Iterable[Event],
    *,
    currencies: Iterable[str],
    high_impact_only: bool = True,
) -> list[Event]:
    """Return events matching the configured currencies and impact.

    Results are de-duplicated by :attr:`Event.uid` and sorted chronologically.
    """
    wanted = {c.upper() for c in currencies}
    seen: set[str] = set()
    out: list[Event] = []
    for event in events:
        if event.currency.upper() not in wanted:
            continue
        if high_impact_only and not event.is_high_impact():
            continue
        if event.uid in seen:
            continue
        seen.add(event.uid)
        out.append(event)
    out.sort(key=lambda e: e.when)
    return out


# --------------------------------------------------------------------------- #
# Datetime helpers
# --------------------------------------------------------------------------- #
def _parse_iso_datetime(raw: str) -> tuple[datetime | None, bool]:
    """Parse an ISO 8601 string into an aware UTC datetime.

    Returns ``(datetime, all_day)``. Naive datetimes are assumed to be UTC.
    """
    text = raw.strip()
    if not text:
        return None, False
    # Python's fromisoformat handles trailing 'Z' from 3.11+.
    candidates = [text, text.replace("Z", "+00:00")]
    for candidate in candidates:
        try:
            dt = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        all_day = dt.hour == 0 and dt.minute == 0 and dt.second == 0
        return dt.astimezone(UTC), all_day
    return None, False


def _parse_any_datetime(raw: Any) -> tuple[datetime | None, bool]:
    """Parse ISO strings or epoch seconds/milliseconds into aware UTC."""
    if isinstance(raw, (int, float)):
        # Heuristic: values beyond ~year 2286 in seconds are actually millis.
        seconds = float(raw)
        if seconds > 10_000_000_000:
            seconds /= 1000.0
        dt = datetime.fromtimestamp(seconds, tz=UTC)
        return dt, dt.hour == 0 and dt.minute == 0
    return _parse_iso_datetime(str(raw))


def _combine_html_datetime(
    date_obj, time_text: str | None, timezone: ZoneInfo
) -> tuple[datetime | None, bool]:
    """Combine an HTML date with a fuzzy time in the page's own timezone."""
    if date_obj is None:
        return None, False
    if not time_text or time_text.strip().lower() in {
        "all day",
        "tentative",
        "",
        "day 1",
        "day 2",
    }:
        dt = datetime(date_obj.year, date_obj.month, date_obj.day, tzinfo=timezone)
        return dt.astimezone(UTC), True

    match = re.match(r"(\d{1,2}):(\d{2})\s*(am|pm)?", time_text.strip().lower())
    if not match:
        dt = datetime(date_obj.year, date_obj.month, date_obj.day, tzinfo=timezone)
        return dt.astimezone(UTC), True
    hour = int(match.group(1))
    minute = int(match.group(2))
    meridiem = match.group(3)
    if meridiem == "pm" and hour != 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0
    dt = datetime(
        date_obj.year, date_obj.month, date_obj.day, hour, minute, tzinfo=timezone
    )
    return dt.astimezone(UTC), False


def _extract_html_timezone(html: str) -> ZoneInfo:
    """Read the timezone ForexFactory used when rendering calendar times."""
    match = _HTML_TIMEZONE_RE.search(html)
    if match:
        try:
            return ZoneInfo(match.group(1))
        except (KeyError, ValueError):
            logger.debug("Unknown ForexFactory HTML timezone %r", match.group(1))
    # Older pages did not expose timezone_name and historically rendered ET.
    return ZoneInfo("America/New_York")


def _parse_html_date(text: str, ref: datetime):
    """Parse a ForexFactory date header like 'MonJan 1' into a date object."""
    # The leading weekday abbreviation is ignored; we match the month + day.
    match = re.search(r"([A-Za-z]{3})\s*(\d{1,2})", text)
    if not match:
        return None
    months = {
        m: i
        for i, m in enumerate(
            [
                "jan",
                "feb",
                "mar",
                "apr",
                "may",
                "jun",
                "jul",
                "aug",
                "sep",
                "oct",
                "nov",
                "dec",
            ],
            start=1,
        )
    }
    month = months.get(match.group(1).lower())
    if not month:
        return None
    day = int(match.group(2))
    try:
        return datetime(ref.year, month, day).date()
    except ValueError:
        return None


def _extract_rows(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("events", "data", "result", "results", "calendar", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def _first(row: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return _clean(row[key])
    return None


def _first_raw(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """Like :func:`_first` but returns the value unmodified (preserves ints)."""
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return None
