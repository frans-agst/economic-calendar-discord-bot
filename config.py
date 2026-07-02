"""Configuration loading and validation.

All runtime configuration is sourced from environment variables (optionally
populated from a ``.env`` file). Secrets such as the Discord webhook URL are
never hardcoded — they must be provided by the environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

from dotenv import load_dotenv

# Project root — used to resolve default relative paths so the app behaves the
# same regardless of the current working directory it is launched from.
BASE_DIR: Path = Path(__file__).resolve().parent

# Currencies we care about. High-impact only is enforced separately.
DEFAULT_CURRENCIES: tuple[str, ...] = ("USD", "EUR", "GBP")


class ConfigError(RuntimeError):
    """Raised when configuration is missing or invalid."""


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "y"}


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _get_list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    items = tuple(item.strip().upper() for item in raw.split(",") if item.strip())
    return items or default


def _validate_timezone(name: str, value: str) -> ZoneInfo:
    if value not in available_timezones():
        raise ConfigError(
            f"{name}={value!r} is not a valid IANA timezone. "
            "See https://en.wikipedia.org/wiki/List_of_tz_database_time_zones"
        )
    return ZoneInfo(value)


@dataclass(frozen=True, slots=True)
class Config:
    """Immutable, validated application configuration."""

    discord_webhook_url: str
    timezone_primary: ZoneInfo
    timezone_secondary: ZoneInfo
    timezone_primary_name: str
    timezone_secondary_name: str
    currencies: tuple[str, ...]

    # Scheduling (local WIB / secondary-timezone clock is used for cron).
    weekly_summary_cron: str
    daily_summary_cron: str
    reminder_lead_minutes: int
    reminder_poll_seconds: int

    # Networking / resilience.
    http_timeout_seconds: int
    max_retries: int
    retry_backoff_seconds: float
    user_agent: str

    # Storage.
    cache_dir: Path
    log_dir: Path
    state_file: Path
    cache_ttl_seconds: int

    # Logging.
    log_level: str
    log_max_bytes: int
    log_backup_count: int

    # Behaviour toggles.
    mention_everyone: bool
    run_on_start: bool

    labels: dict[str, str] = field(default_factory=dict)

    @property
    def high_impact_only(self) -> bool:
        # The spec mandates high-impact-only; kept as a property for clarity and
        # future extensibility.
        return True


def load_config(env_file: str | os.PathLike[str] | None = None) -> Config:
    """Load and validate configuration from the environment.

    Args:
        env_file: Optional path to a ``.env`` file. When ``None`` the default
            ``.env`` in the project root is used if present.

    Returns:
        A validated, immutable :class:`Config` instance.

    Raises:
        ConfigError: If required values are missing or invalid.
    """
    if env_file is not None:
        load_dotenv(env_file, override=False)
    else:
        default_env = BASE_DIR / ".env"
        load_dotenv(default_env if default_env.exists() else None, override=False)

    webhook = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook:
        raise ConfigError(
            "DISCORD_WEBHOOK_URL is required. Copy .env.example to .env and set it."
        )
    if not webhook.startswith("https://"):
        raise ConfigError("DISCORD_WEBHOOK_URL must be an https:// URL.")

    tz_primary_name = os.getenv("TIMEZONE_PRIMARY", "America/New_York").strip()
    tz_secondary_name = os.getenv("TIMEZONE_SECONDARY", "Asia/Jakarta").strip()
    tz_primary = _validate_timezone("TIMEZONE_PRIMARY", tz_primary_name)
    tz_secondary = _validate_timezone("TIMEZONE_SECONDARY", tz_secondary_name)

    cache_dir = Path(os.getenv("CACHE_DIR", str(BASE_DIR / "cache"))).expanduser()
    log_dir = Path(os.getenv("LOG_DIR", str(BASE_DIR / "logs"))).expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    labels = {
        "primary": os.getenv("LABEL_PRIMARY", "New York").strip() or "New York",
        "secondary": os.getenv("LABEL_SECONDARY", "WIB").strip() or "WIB",
    }

    return Config(
        discord_webhook_url=webhook,
        timezone_primary=tz_primary,
        timezone_secondary=tz_secondary,
        timezone_primary_name=tz_primary_name,
        timezone_secondary_name=tz_secondary_name,
        currencies=_get_list("CURRENCIES", DEFAULT_CURRENCIES),
        weekly_summary_cron=os.getenv("WEEKLY_SUMMARY_CRON", "0 12 * * mon").strip(),
        daily_summary_cron=os.getenv("DAILY_SUMMARY_CRON", "0 12 * * *").strip(),
        reminder_lead_minutes=_get_int("REMINDER_LEAD_MINUTES", 30),
        reminder_poll_seconds=_get_int("REMINDER_POLL_SECONDS", 60),
        http_timeout_seconds=_get_int("HTTP_TIMEOUT_SECONDS", 20),
        max_retries=_get_int("MAX_RETRIES", 4),
        retry_backoff_seconds=float(os.getenv("RETRY_BACKOFF_SECONDS", "2") or "2"),
        user_agent=os.getenv(
            "USER_AGENT",
            "Mozilla/5.0 (compatible; DiscordForexFactoryBot/1.0; "
            "+https://github.com/)",
        ).strip(),
        cache_dir=cache_dir,
        log_dir=log_dir,
        state_file=Path(
            os.getenv("STATE_FILE", str(cache_dir / "state.json"))
        ).expanduser(),
        cache_ttl_seconds=_get_int("CACHE_TTL_SECONDS", 3600),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        log_max_bytes=_get_int("LOG_MAX_BYTES", 5_000_000),
        log_backup_count=_get_int("LOG_BACKUP_COUNT", 5),
        mention_everyone=_get_bool("MENTION_EVERYONE", True),
        run_on_start=_get_bool("RUN_ON_START", False),
        labels=labels,
    )
