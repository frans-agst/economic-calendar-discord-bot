"""Rendering of events into Discord embed payloads.

Each notification type (weekly summary, daily summary, reminder) has its own
builder that returns a ready-to-send Discord webhook payload dict. Times are
always rendered in both the primary (New York) and secondary (WIB) timezones.
"""

from __future__ import annotations

from datetime import UTC, datetime

from config import Config
from parser import Event

# Discord embed colours (decimal). Red-ish for reminders, blue for summaries.
COLOR_WEEKLY = 0x2ECC71  # green
COLOR_DAILY = 0x3498DB  # blue
COLOR_REMINDER = 0xE74C3C  # red

# Discord hard limits we defensively respect.
_MAX_EMBED_FIELDS = 25
_MAX_DESCRIPTION = 4096
_EVERYONE = "@everyone"

_IMPACT_EMOJI = {
    "high": "🔴",
    "medium": "🟠",
    "low": "🟡",
    "holiday": "⚪",
}

_CURRENCY_FLAG = {
    "USD": "🇺🇸",
    "EUR": "🇪🇺",
    "GBP": "🇬🇧",
    "JPY": "🇯🇵",
    "AUD": "🇦🇺",
    "CAD": "🇨🇦",
    "CHF": "🇨🇭",
    "NZD": "🇳🇿",
    "CNY": "🇨🇳",
}


class Formatter:
    """Builds Discord webhook payloads for each notification type."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.tz_primary = config.timezone_primary
        self.tz_secondary = config.timezone_secondary
        self.label_primary = config.labels.get("primary", "New York")
        self.label_secondary = config.labels.get("secondary", "WIB")

    # ------------------------------------------------------------------ #
    # Public builders
    # ------------------------------------------------------------------ #
    def weekly_summary(self, events: list[Event], week_start: datetime) -> dict:
        """Build the Monday weekly summary embed.

        Includes Date, Event, Currency, New York time and WIB time.
        """
        title = "🗓️ Weekly High-Impact Economic Calendar"
        week_end = week_start.astimezone(self.tz_secondary)
        subtitle = (
            f"Week of {week_end.strftime('%A, %d %B %Y')} • "
            f"{len(events)} high-impact event(s)"
        )

        if not events:
            description = subtitle + "\n\nNo high-impact events this week. 🎉"
            embed = self._base_embed(title, COLOR_WEEKLY, description)
            return self._payload([embed])

        lines: list[str] = []
        current_day: str | None = None
        for event in events:
            secondary = event.when_in(self.tz_secondary)
            day_label = secondary.strftime("%a, %d %b")
            if day_label != current_day:
                current_day = day_label
                lines.append(f"\n**__{day_label}__**")
            lines.append(self._event_line(event, include_date=False))

        return self._payload(self._chunked_embeds(title, subtitle, lines, COLOR_WEEKLY))

    def daily_summary(self, events: list[Event], day: datetime) -> dict:
        """Build the daily summary embed (Event, Currency, NY time, WIB time)."""
        local_day = day.astimezone(self.tz_secondary)
        title = "📅 Today's High-Impact Economic Events"
        subtitle = (
            f"{local_day.strftime('%A, %d %B %Y')} • {len(events)} high-impact event(s)"
        )

        if not events:
            embed = self._base_embed(
                title,
                COLOR_DAILY,
                subtitle + "\n\nNo high-impact events today. Enjoy the calm. 😌",
            )
            return self._payload([embed])

        lines = [self._event_line(event, include_date=False) for event in events]
        return self._payload(self._chunked_embeds(title, subtitle, lines, COLOR_DAILY))

    def reminder(self, event: Event, now: datetime | None = None) -> dict:
        """Build a 30-minutes-before reminder embed with a live countdown."""
        now = now or datetime.now(UTC)
        primary = event.when_in(self.tz_primary)
        secondary = event.when_in(self.tz_secondary)
        countdown = self._countdown(event.when, now)
        flag = _CURRENCY_FLAG.get(event.currency, "")
        emoji = _IMPACT_EMOJI.get(event.impact, "🔴")

        title = f"⏰ Upcoming: {event.title}"
        description = (
            f"{emoji} **High-impact {event.currency} {flag} event in {countdown}**"
        )
        embed = {
            "title": title,
            "description": description,
            "color": COLOR_REMINDER,
            "fields": [
                {"name": "Event", "value": event.title, "inline": False},
                {
                    "name": "Currency",
                    "value": f"{flag} {event.currency}".strip(),
                    "inline": True,
                },
                {
                    "name": "Impact",
                    "value": f"{emoji} {event.impact.title()}",
                    "inline": True,
                },
                {
                    "name": "Countdown",
                    "value": f"⏳ {countdown}",
                    "inline": True,
                },
                {
                    "name": f"🗽 {self.label_primary} time",
                    "value": self._fmt_time(primary, event.all_day),
                    "inline": True,
                },
                {
                    "name": f"🌏 {self.label_secondary} time",
                    "value": self._fmt_time(secondary, event.all_day),
                    "inline": True,
                },
            ],
            "footer": {"text": f"Source: {event.source}"},
            "timestamp": event.when.astimezone(UTC).isoformat(),
        }
        self._maybe_add_values(embed, event)
        return self._payload([embed])

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _event_line(self, event: Event, *, include_date: bool) -> str:
        primary = event.when_in(self.tz_primary)
        secondary = event.when_in(self.tz_secondary)
        flag = _CURRENCY_FLAG.get(event.currency, "")
        emoji = _IMPACT_EMOJI.get(event.impact, "🔴")
        prefix = ""
        if include_date:
            prefix = f"`{secondary.strftime('%a %d %b')}` "
        ny = self._fmt_time(primary, event.all_day)
        wib = self._fmt_time(secondary, event.all_day)
        return (
            f"{prefix}{emoji} **{event.currency}** {flag} — {event.title}\n"
            f"   🗽 {self.label_primary}: `{ny}`  •  "
            f"🌏 {self.label_secondary}: `{wib}`"
        )

    def _fmt_time(self, dt: datetime, all_day: bool) -> str:
        if all_day:
            return "All day"
        return dt.strftime("%H:%M (%Z)")

    def _countdown(self, target: datetime, now: datetime) -> str:
        delta = target - now
        total = int(delta.total_seconds())
        if total <= 0:
            return "now"
        hours, remainder = divmod(total, 3600)
        minutes = remainder // 60
        if hours and minutes:
            return f"{hours}h {minutes}m"
        if hours:
            return f"{hours}h"
        return f"{minutes}m"

    def _maybe_add_values(self, embed: dict, event: Event) -> None:
        extras = []
        if event.forecast:
            extras.append({"name": "Forecast", "value": event.forecast, "inline": True})
        if event.previous:
            extras.append({"name": "Previous", "value": event.previous, "inline": True})
        if extras and len(embed["fields"]) + len(extras) <= _MAX_EMBED_FIELDS:
            embed["fields"].extend(extras)

    def _base_embed(self, title: str, color: int, description: str) -> dict:
        return {
            "title": title,
            "description": description[:_MAX_DESCRIPTION],
            "color": color,
            "timestamp": datetime.now(UTC).isoformat(),
        }

    def _chunked_embeds(
        self, title: str, subtitle: str, lines: list[str], color: int
    ) -> list[dict]:
        """Split long summaries across multiple embeds under Discord's limits."""
        embeds: list[dict] = []
        buffer: list[str] = [subtitle, ""]
        length = len(subtitle)
        for line in lines:
            if length + len(line) + 1 > _MAX_DESCRIPTION - 100 and buffer:
                embeds.append(
                    self._base_embed(
                        title if not embeds else f"{title} (cont.)",
                        color,
                        "\n".join(buffer),
                    )
                )
                buffer = []
                length = 0
            buffer.append(line)
            length += len(line) + 1
        if buffer:
            embeds.append(
                self._base_embed(
                    title if not embeds else f"{title} (cont.)",
                    color,
                    "\n".join(buffer),
                )
            )
        return embeds

    def _payload(self, embeds: list[dict]) -> dict:
        payload: dict = {"embeds": embeds[:10]}  # Discord allows 10 embeds/msg
        if self.config.mention_everyone:
            payload["content"] = _EVERYONE
            # Explicitly allow the @everyone ping.
            payload["allowed_mentions"] = {"parse": ["everyone"]}
        else:
            payload["allowed_mentions"] = {"parse": []}
        return payload
