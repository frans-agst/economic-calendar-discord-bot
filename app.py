"""Application entrypoint.

Wires configuration, logging, the fetcher, formatter, notifier and scheduler
together, then runs until interrupted. Also exposes a small CLI for one-off
operations useful during setup and debugging.

Usage:
    python app.py                 # run the scheduler (default)
    python app.py run             # same as above
    python app.py daily           # send today's summary once and exit
    python app.py weekly          # send this week's summary once and exit
    python app.py test            # send a test notification and exit
    python app.py preview         # print the next events to stdout (no send)
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import signal
import sys
import threading
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler

from config import Config, ConfigError, load_config
from fetcher import Fetcher, FetchError
from formatter import Formatter
from notifier import Notifier, StateStore
from parser import filter_events
from scheduler import CalendarScheduler

logger = logging.getLogger("forexfactory")


def setup_logging(config: Config) -> None:
    """Configure rotating file logging plus console output."""
    level = getattr(logging, config.log_level, logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)

    # Clear any pre-existing handlers (e.g. when re-run in tests).
    for handler in list(root.handlers):
        root.removeHandler(handler)

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S%z",
    )

    file_handler = RotatingFileHandler(
        config.log_dir / "app.log",
        maxBytes=config.log_max_bytes,
        backupCount=config.log_backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    # Ensure Unicode (em dashes, emoji) prints on Windows consoles too.
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)

    # APScheduler is chatty at INFO; keep it at WARNING unless debugging.
    logging.getLogger("apscheduler").setLevel(
        logging.DEBUG if level <= logging.DEBUG else logging.WARNING
    )


class Application:
    """Owns the wired components and the run loop."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.fetcher = Fetcher(config)
        self.formatter = Formatter(config)
        self.notifier = Notifier(config)
        self.state = StateStore(config.state_file)
        self.scheduler = CalendarScheduler(
            config, self.fetcher, self.formatter, self.notifier, self.state
        )
        self._stop = threading.Event()

    # ------------------------------------------------------------------ #
    # Commands
    # ------------------------------------------------------------------ #
    def run(self) -> int:
        """Start the scheduler and block until a stop signal is received."""
        self._install_signal_handlers()
        self.scheduler.start()
        if self.config.run_on_start:
            logger.info("RUN_ON_START enabled — sending daily summary now")
            self.scheduler.run_daily_summary()
        logger.info("Application running. Press Ctrl+C to stop.")
        try:
            while not self._stop.is_set():
                self._stop.wait(1.0)
        finally:
            self.scheduler.shutdown()
        logger.info("Shutdown complete.")
        return 0

    def send_daily(self) -> int:
        self.scheduler.run_daily_summary()
        return 0

    def send_weekly(self) -> int:
        self.scheduler.run_weekly_summary()
        return 0

    def send_test(self) -> int:
        payload = {
            "content": "@everyone" if self.config.mention_everyone else None,
            "allowed_mentions": {
                "parse": ["everyone"] if self.config.mention_everyone else []
            },
            "embeds": [
                {
                    "title": "✅ ForexFactory Calendar Bot — Test",
                    "description": (
                        "If you can read this, your webhook and configuration "
                        "are working correctly."
                    ),
                    "color": 0x2ECC71,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "footer": {
                        "text": (
                            f"{self.config.labels['primary']} & "
                            f"{self.config.labels['secondary']} timezones active"
                        )
                    },
                }
            ],
        }
        ok = self.notifier.send(payload)
        logger.info("Test notification %s", "sent" if ok else "FAILED")
        return 0 if ok else 1

    def preview(self) -> int:
        """Print upcoming filtered events to stdout without sending anything."""
        try:
            events = filter_events(
                self.fetcher.get_events(),
                currencies=self.config.currencies,
                high_impact_only=self.config.high_impact_only,
            )
        except FetchError as exc:
            logger.error("Could not fetch events: %s", exc)
            return 1

        tz_p = self.config.timezone_primary
        tz_s = self.config.timezone_secondary
        print(
            f"\n{len(events)} high-impact event(s) for "
            f"{', '.join(self.config.currencies)}:\n"
        )
        for event in events:
            print(
                f"  {event.when_in(tz_s):%a %d %b %H:%M} "
                f"{self.config.labels['secondary']}  |  "
                f"{event.when_in(tz_p):%H:%M} {self.config.labels['primary']}  |  "
                f"{event.currency}  |  {event.title}"
            )
        print()
        return 0

    # ------------------------------------------------------------------ #
    # Signals
    # ------------------------------------------------------------------ #
    def _install_signal_handlers(self) -> None:
        def handler(signum, _frame):
            logger.info("Received signal %s — shutting down", signum)
            self._stop.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            # signal.signal only works on the main thread; ignore failures when
            # running under a thread or a platform without SIGTERM.
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, handler)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="discord-forexfactory-calendar",
        description="Send ForexFactory economic-calendar alerts to Discord.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=["run", "daily", "weekly", "test", "preview"],
        help="Action to perform (default: run the scheduler).",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to a .env file (defaults to ./.env if present).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.env_file)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    setup_logging(config)
    logger.info(
        "Loaded config — currencies=%s, primary=%s, secondary=%s",
        ",".join(config.currencies),
        config.timezone_primary_name,
        config.timezone_secondary_name,
    )

    app = Application(config)
    dispatch = {
        "run": app.run,
        "daily": app.send_daily,
        "weekly": app.send_weekly,
        "test": app.send_test,
        "preview": app.preview,
    }
    try:
        return dispatch[args.command]()
    except KeyboardInterrupt:  # pragma: no cover
        return 0
    except Exception:  # noqa: BLE001
        logger.exception("Fatal error running command '%s'", args.command)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
