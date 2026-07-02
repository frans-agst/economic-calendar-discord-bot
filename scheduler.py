"""Scheduling of weekly/daily summaries and pre-event reminders.

The scheduler wires together the fetcher, parser filters, formatter and
notifier. It uses APScheduler cron triggers for the summaries (evaluated in the
secondary/WIB timezone) and an interval job that polls upcoming events to fire
30-minute reminders. De-duplication is enforced via :class:`StateStore`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import Config
from fetcher import Fetcher
from formatter import Formatter
from notifier import Notifier, StateStore
from parser import Event, filter_events

logger = logging.getLogger(__name__)


class CalendarScheduler:
    """Coordinates recurring calendar notifications."""

    def __init__(
        self,
        config: Config,
        fetcher: Fetcher,
        formatter: Formatter,
        notifier: Notifier,
        state: StateStore,
    ) -> None:
        self.config = config
        self.fetcher = fetcher
        self.formatter = formatter
        self.notifier = notifier
        self.state = state
        self._scheduler = BackgroundScheduler(timezone=config.timezone_secondary)

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        """Register jobs and start the background scheduler."""
        self._scheduler.add_job(
            self.run_weekly_summary,
            CronTrigger.from_crontab(
                self.config.weekly_summary_cron, timezone=self.config.timezone_secondary
            ),
            id="weekly_summary",
            name="Weekly summary",
            misfire_grace_time=3600,
            coalesce=True,
        )
        self._scheduler.add_job(
            self.run_daily_summary,
            CronTrigger.from_crontab(
                self.config.daily_summary_cron, timezone=self.config.timezone_secondary
            ),
            id="daily_summary",
            name="Daily summary",
            misfire_grace_time=3600,
            coalesce=True,
        )
        self._scheduler.add_job(
            self.run_reminders,
            IntervalTrigger(seconds=self.config.reminder_poll_seconds),
            id="reminders",
            name="Reminder poller",
            misfire_grace_time=self.config.reminder_poll_seconds,
            coalesce=True,
            max_instances=1,
        )
        self._scheduler.start()
        logger.info(
            "Scheduler started — weekly='%s' daily='%s' (tz=%s), reminders every %ds",
            self.config.weekly_summary_cron,
            self.config.daily_summary_cron,
            self.config.timezone_secondary_name,
            self.config.reminder_poll_seconds,
        )

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            logger.info("Scheduler stopped")

    # ------------------------------------------------------------------ #
    # Job bodies
    # ------------------------------------------------------------------ #
    def _load_filtered(self) -> list[Event]:
        events = self.fetcher.get_events()
        return filter_events(
            events,
            currencies=self.config.currencies,
            high_impact_only=self.config.high_impact_only,
        )

    def run_weekly_summary(self) -> None:
        """Send the Monday weekly summary for the current WIB week."""
        try:
            now = datetime.now(self.config.timezone_secondary)
            week_start = (now - timedelta(days=now.weekday())).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            week_end = week_start + timedelta(days=7)
            key = f"weekly:{week_start.date().isoformat()}"
            if self.state.seen(key):
                logger.info("Weekly summary already sent for %s", key)
                return

            events = [
                e
                for e in self._load_filtered()
                if week_start
                <= e.when.astimezone(self.config.timezone_secondary)
                < week_end
            ]
            payload = self.formatter.weekly_summary(events, week_start.astimezone(UTC))
            if self.notifier.send(payload):
                self.state.mark(key)
                logger.info("Weekly summary sent (%d events)", len(events))
        except Exception:  # noqa: BLE001 - never let a job kill the scheduler
            logger.exception("Weekly summary job failed")

    def run_daily_summary(self) -> None:
        """Send today's summary (WIB day boundaries)."""
        try:
            now = datetime.now(self.config.timezone_secondary)
            day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            day_end = day_start + timedelta(days=1)
            key = f"daily:{day_start.date().isoformat()}"
            if self.state.seen(key):
                logger.info("Daily summary already sent for %s", key)
                return

            events = [
                e
                for e in self._load_filtered()
                if day_start
                <= e.when.astimezone(self.config.timezone_secondary)
                < day_end
            ]
            payload = self.formatter.daily_summary(events, day_start.astimezone(UTC))
            if self.notifier.send(payload):
                self.state.mark(key)
                logger.info("Daily summary sent (%d events)", len(events))
        except Exception:  # noqa: BLE001
            logger.exception("Daily summary job failed")

    def run_reminders(self) -> None:
        """Fire reminders for events whose start is within the lead window.

        A reminder is sent once the event is between 0 and ``lead`` minutes away.
        De-duplication guarantees exactly one reminder per event.
        """
        try:
            now = datetime.now(UTC)
            lead = timedelta(minutes=self.config.reminder_lead_minutes)
            window_end = now + lead
            for event in self._load_filtered():
                if event.all_day:
                    continue
                if now <= event.when <= window_end:
                    key = f"reminder:{event.uid}"
                    # The reminder job runs with max_instances=1, so polls never
                    # overlap; checking then marking after a successful send lets
                    # a failed delivery retry on the next poll without duplicates.
                    if self.state.seen(key):
                        continue
                    payload = self.formatter.reminder(event, now=now)
                    if self.notifier.send(payload):
                        self.state.mark(key)
                        logger.info(
                            "Reminder sent for %s %s at %s",
                            event.currency,
                            event.title,
                            event.when.isoformat(),
                        )
                    else:
                        # Delivery failed — leave unmarked to retry next poll.
                        logger.warning(
                            "Reminder delivery failed for %s; will retry", key
                        )
        except Exception:  # noqa: BLE001
            logger.exception("Reminder job failed")
