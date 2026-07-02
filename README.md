# Discord ForexFactory Economic Calendar Bot

Send **high-impact economic-calendar events** from the
[ForexFactory](https://www.forexfactory.com/calendar) calendar straight to a
Discord channel via a webhook — no bot token, no gateway, no hosting a Discord
application required.

Get a **weekly summary** every Monday, a **daily summary** every day, and a
**reminder 30 minutes before** each high-impact event, each showing the time in
**both New York (ET)** and **Jakarta (WIB)**.

```
⏰ Upcoming: Non-Farm Employment Change
🔴 High-impact USD 🇺🇸 event in 30m

Event         Non-Farm Employment Change
Currency      🇺🇸 USD              Impact   🔴 High
Countdown     ⏳ 30m
🗽 New York   08:30 (EDT)          🌏 WIB   19:30 (WIB)
```

---

## Table of Contents

- [Features](#features)
- [Requirements](#requirements)
- [Quick Start (under 5 minutes)](#quick-start-under-5-minutes)
- [Discord Webhook Setup](#discord-webhook-setup)
- [Configuration](#configuration)
- [Running Locally](#running-locally)
- [Running with Docker](#running-with-docker)
- [Running with systemd](#running-with-systemd)
- [Updating](#updating)
- [Troubleshooting](#troubleshooting)
- [Project Architecture](#project-architecture)
- [Contributing](#contributing)
- [License](#license)

---

## Features

- 🔴 **High-impact events only** — no noise from low/medium releases.
- 💱 **Currency filter** — `USD`, `EUR`, `GBP` by default (configurable).
- 🕐 **Dual timezones** — every time shown in **America/New_York** and
  **Asia/Jakarta (WIB)**.
- 📬 **Three notification types** — weekly summary, daily summary and 30-minute
  reminders.
- 🎨 **Rich Discord embeds** with `@everyone` mentions.
- 🚫 **No duplicate notifications** — a persistent state file guarantees each
  alert fires once, even across restarts.
- 🔁 **Automatic retry** with exponential backoff and Discord rate-limit
  handling.
- 🛟 **Graceful fallback** — if the primary ForexFactory feed is unavailable or
  its format changes, the bot falls back to alternative sources and finally to
  a local cache, so it never crashes.
- 🗂️ **Rotating log files** and on-disk calendar **caching**.
- 🐳 Production-ready: Docker, Docker Compose, systemd unit and CI included.

---

## Requirements

- **Python 3.11+** (tested on 3.11, 3.12, 3.13), or
- **Docker** (if you prefer containers).

Cross-platform: Linux, macOS and Windows.

---

## Quick Start (under 5 minutes)

```bash
# 1. Clone
git clone https://github.com/your-username/discord-forexfactory-calendar.git
cd discord-forexfactory-calendar

# 2. Configure
cp .env.example .env
#   → open .env and paste your DISCORD_WEBHOOK_URL

# 3. Install
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 4. Verify it works (sends a test message to your channel)
python app.py test

# 5. Run it
python app.py
```

That's it. Leave `python app.py` running (or use Docker / systemd below) and the
bot will post summaries and reminders on schedule.

> 💡 Tip: `python app.py preview` prints the upcoming high-impact events to your
> terminal **without sending anything to Discord** — great for a first sanity
> check.

---

## Discord Webhook Setup

You do **not** need to create a Discord bot application. A webhook is enough:

1. Open Discord and go to the **server** and **channel** you want alerts in.
2. **Edit Channel** (hover the channel → ⚙️) → **Integrations** → **Webhooks**.
3. Click **New Webhook**. Give it a name (e.g. *Economic Calendar*) and,
   optionally, an avatar.
4. Click **Copy Webhook URL**.
5. Paste it into your `.env` file as `DISCORD_WEBHOOK_URL=...`.

The URL looks like:

```
https://discord.com/api/webhooks/1234567890/AbCdEf...token...
```

> ⚠️ Treat the webhook URL like a password — anyone with it can post to your
> channel. It is loaded from `.env`, which is **git-ignored** and never
> committed.

---

## Configuration

All configuration lives in `.env` (copied from `.env.example`). Only
`DISCORD_WEBHOOK_URL` is required; everything else has sensible defaults.

| Variable | Default | Description |
| --- | --- | --- |
| `DISCORD_WEBHOOK_URL` | *(required)* | Your Discord incoming webhook URL. |
| `TIMEZONE_PRIMARY` | `America/New_York` | First timezone shown (IANA name). |
| `TIMEZONE_SECONDARY` | `Asia/Jakarta` | Second timezone shown (IANA name). |
| `LABEL_PRIMARY` | `New York` | Friendly label for the primary timezone. |
| `LABEL_SECONDARY` | `WIB` | Friendly label for the secondary timezone. |
| `CURRENCIES` | `USD,EUR,GBP` | Comma-separated currencies to include. |
| `WEEKLY_SUMMARY_CRON` | `0 12 * * mon` | When to post the weekly summary (cron, in secondary tz). |
| `DAILY_SUMMARY_CRON` | `0 12 * * *` | When to post the daily summary (cron, in secondary tz). |
| `REMINDER_LEAD_MINUTES` | `30` | Minutes before an event to send a reminder. |
| `REMINDER_POLL_SECONDS` | `60` | How often to check for upcoming events. |
| `MENTION_EVERYONE` | `true` | Prepend `@everyone` to every notification. |
| `RUN_ON_START` | `false` | Send today's summary immediately on startup. |
| `HTTP_TIMEOUT_SECONDS` | `20` | Per-request timeout. |
| `MAX_RETRIES` | `4` | Retry attempts for fetches and webhook posts. |
| `RETRY_BACKOFF_SECONDS` | `2` | Base delay for exponential backoff. |
| `CACHE_DIR` | `cache` | Directory for cached calendar data and state. |
| `LOG_DIR` | `logs` | Directory for rotating log files. |
| `CACHE_TTL_SECONDS` | `3600` | How long cached data is considered fresh. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`. |
| `LOG_MAX_BYTES` | `5000000` | Max size per log file before rotation. |
| `LOG_BACKUP_COUNT` | `5` | Number of rotated log files to keep. |

> The summary schedules use **cron expressions evaluated in the secondary
> (WIB) timezone**. `0 12 * * mon` = every Monday at 12:00 WIB.

---

## Running Locally

```bash
python app.py            # run the scheduler (default; runs forever)
python app.py run        # same as above
python app.py daily      # send today's summary once and exit
python app.py weekly     # send this week's summary once and exit
python app.py test       # send a test message and exit
python app.py preview    # print upcoming events to stdout (no Discord post)
```

Point at a specific env file with `--env-file`:

```bash
python app.py --env-file /path/to/prod.env run
```

Logs are written to `logs/app.log` (rotating) and echoed to the console.

---

## Running with Docker

### Docker Compose (recommended)

```bash
cp .env.example .env      # then edit .env
docker compose up -d      # build + run in the background
docker compose logs -f    # follow logs
docker compose down       # stop
```

Compose mounts `./logs` and `./cache` so logs and de-duplication state survive
container recreation, and restarts the container automatically unless stopped.

### Plain Docker

```bash
docker build -t discord-forexfactory-calendar .

docker run -d --name ff-calendar \
  --env-file .env \
  -v "$(pwd)/logs:/app/logs" \
  -v "$(pwd)/cache:/app/cache" \
  --restart unless-stopped \
  discord-forexfactory-calendar
```

Run a one-off command in the container:

```bash
docker run --rm --env-file .env discord-forexfactory-calendar test
```

---

## Running with systemd

For a bare-metal Linux server:

```bash
# 1. Clone into /opt and set up a virtualenv
sudo git clone https://github.com/your-username/discord-forexfactory-calendar.git \
  /opt/discord-forexfactory-calendar
cd /opt/discord-forexfactory-calendar
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt

# 2. Create a dedicated user and configure
sudo useradd --system --no-create-home ffbot
sudo cp .env.example .env && sudo nano .env      # set DISCORD_WEBHOOK_URL
sudo chown -R ffbot:ffbot /opt/discord-forexfactory-calendar

# 3. Install and start the service
sudo cp systemd/discord-forexfactory-calendar.service \
  /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now discord-forexfactory-calendar

# 4. Check status / logs
systemctl status discord-forexfactory-calendar
journalctl -u discord-forexfactory-calendar -f
```

Adjust `User`, `WorkingDirectory` and `ExecStart` paths in the unit file if you
installed elsewhere.

---

## Updating

**Local / systemd:**

```bash
cd /opt/discord-forexfactory-calendar   # or your clone directory
git pull
.venv/bin/pip install -r requirements.txt   # in case deps changed
sudo systemctl restart discord-forexfactory-calendar   # if using systemd
```

**Docker Compose:**

```bash
git pull
docker compose up -d --build
```

Your `.env`, `logs/` and `cache/` are preserved across updates.

---

## Troubleshooting

| Symptom | Likely cause & fix |
| --- | --- |
| `Configuration error: DISCORD_WEBHOOK_URL is required` | You didn't set the webhook in `.env`. Copy `.env.example` → `.env` and paste the URL. |
| `python app.py test` prints `FAILED` | The webhook URL is wrong or was deleted. Re-copy it from Discord. Check `logs/app.log` for the HTTP status. |
| No messages ever arrive | Confirm the process is running, and that your server time / cron matches. Try `python app.py daily` to force one now. |
| `@everyone` doesn't ping | The webhook's channel may restrict mentions, or `MENTION_EVERYONE=false`. Also check channel notification settings. |
| Times look wrong | Verify `TIMEZONE_PRIMARY` / `TIMEZONE_SECONDARY` are valid [IANA names](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones). On slim/Windows environments the bundled `tzdata` package supplies the database. |
| `All calendar sources failed` | ForexFactory and fallbacks are unreachable and there's no cache yet. Check network/firewall. The bot retries automatically and uses cache once populated. |
| Duplicate messages after restart | Ensure `cache/` (which holds `state.json`) is persisted — with Docker, mount it as a volume (the provided compose file does). |
| Reminders arrive late/early | Reminders are checked every `REMINDER_POLL_SECONDS`. Lower it for tighter timing. |

Enable verbose logging with `LOG_LEVEL=DEBUG` in `.env` for more detail.

---

## Project Architecture

Modular, single-responsibility components with a shared `Event` model. Data
flows in one direction: **fetch → parse → filter → format → notify**, driven by
the scheduler.

```
discord-forexfactory-calendar/
├── app.py            # Entrypoint: logging, CLI, wiring, graceful shutdown
├── scheduler.py      # APScheduler cron jobs + 30-min reminder poller
├── fetcher.py        # HTTP with retry, multi-source fallback, disk cache
├── parser.py         # Event model, source normalization, currency/impact filter
├── formatter.py      # Builds Discord embeds (dual timezones, countdown)
├── notifier.py       # Webhook delivery + rate limits + de-dup state store
├── config.py         # .env loading and validation (no hardcoded secrets)
├── requirements.txt
├── requirements-dev.txt
├── pyproject.toml    # ruff / mypy / pytest configuration
├── Dockerfile
├── docker-compose.yml
├── systemd/          # systemd unit file
├── .github/workflows # CI: lint, type-check, tests, docker build
├── tests/            # pytest suite
├── logs/             # rotating log files (git-ignored)
└── cache/            # cached calendar data + de-dup state (git-ignored)
```

**Data source & resilience.** The primary source is the ForexFactory weekly
JSON feed. If it is unavailable or changes shape, the fetcher automatically
tries alternative endpoints and a best-effort HTML scrape, and finally serves
the last good response from the on-disk cache. Every source is normalized into
the same `Event` model, so adding a new source only means writing one parser
function and appending it to the fetcher's source chain.

**De-duplication.** Each notification has a stable key (`weekly:<date>`,
`daily:<date>`, `reminder:<event-uid>`) stored in `cache/state.json`. A
notification is sent only if its key hasn't been seen, so restarts and overlaps
never double-post.

---

## Contributing

Contributions are welcome! To get started:

```bash
git clone https://github.com/your-username/discord-forexfactory-calendar.git
cd discord-forexfactory-calendar
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
```

Before opening a pull request, make sure the same checks CI runs pass locally:

```bash
ruff check .          # lint
ruff format .         # format
mypy                  # type-check (source modules)
pytest                # tests
```

Guidelines:

- Keep the code **PEP 8** compliant and fully **type-hinted** (`ruff` + `mypy`
  enforce this).
- Add or update tests for any behavior change.
- Keep modules focused — one responsibility each.
- Adding a new calendar source? Write a `parse_*` function in `parser.py` and
  register a fetch method in `fetcher.py`'s source chain.

Please open an issue to discuss significant changes before starting.

---

## License

Released under the [MIT License](LICENSE).

> This project is not affiliated with, endorsed by, or connected to ForexFactory.
> It consumes publicly available calendar data for personal/informational use.
> Economic data may be delayed or inaccurate — do not rely on it for trading
> decisions.
