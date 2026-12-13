# Playlist Bot

<div align="center">

**A fast, resilient Telegram bot that imports music playlists and delivers matching tracks.**

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Telegram](https://img.shields.io/badge/Telegram-aiogram-26A5E4?logo=telegram&logoColor=white)](https://docs.aiogram.dev/)

</div>

## Overview

Playlist Bot turns public playlist links into Telegram-ready music deliveries. It supports Spotify, Yandex Music, and SoundCloud imports, matches tracks with YouTube, downloads audio, and sends the results directly to Telegram users.

The bot is designed for concurrent users and can run locally with SQLite or scale with PostgreSQL, Redis, and Celery.

## Website

- Live landing page: https://hopefullybroken.github.io/Auicdeliferybot-website/
- Website source: https://github.com/hopefullybroken/Auicdeliferybot-website

## Features

- Import playlists from Spotify, Yandex Music, and SoundCloud
- Search and score YouTube matches with configurable confidence thresholds
- Download audio in parallel with `yt-dlp`
- Send tracks and formatted progress updates through Telegram
- Support multiple users with isolated playlist data
- Resume interrupted processing from saved checkpoints
- Run with SQLite or PostgreSQL
- Scale workers with Redis and Celery
- Enforce channel subscription and per-user queue limits
- Include Docker Compose, Windows, macOS, and Linux launch scripts

## Architecture

```text
Telegram
  -> aiogram handlers
  -> playlist provider
  -> SQLAlchemy database
  -> async queue or Celery worker
  -> track matching engine
  -> YouTube / yt-dlp
  -> Telegram audio delivery
```

## Supported Sources

| Source | Supported input |
|---|---|
| Spotify | Public playlists and albums |
| Yandex Music | Public playlists and albums |
| SoundCloud | Public playlists and tracks |
| YouTube | Used as the matching and audio source |

## Quick Start

### Prerequisites

- Python 3.12 or newer
- `ffmpeg` available in `PATH`
- A Telegram bot token from [@BotFather](https://t.me/BotFather)

### 1. Create a local environment

```bash
python -m venv .venv
```

Activate it:

```powershell
# Windows PowerShell
.venv\Scripts\Activate.ps1
```

```bash
# macOS or Linux
source .venv/bin/activate
```

Install the project:

```bash
python -m pip install -e ".[dev]"
```

### 2. Configure the bot

Copy the example environment file:

```bash
cp .env.example .env
```

Set the required Telegram token:

```env
BOT_TOKEN=your_telegram_bot_token
```

Optional settings include Spotify credentials, Yandex Music access, SoundCloud settings, YouTube API keys, database configuration, and channel subscription checks. See [.env.example](.env.example) for every available option.

### 3. Start the bot

```bash
python -m playlist_bot.main
```

On Windows, macOS, or Linux, you can also use the included `start.bat`, `start.command`, or `start.sh` launcher.

## Docker

The repository includes Docker Compose configuration for PostgreSQL, Redis, Celery, migrations, the Telegram bot, and workers.

```bash
docker compose up -d --build
```

The default local configuration uses SQLite and the in-process worker, so Docker infrastructure is not required for local development.

## Configuration

| Variable | Default | Purpose |
|---|---:|---|
| `BOT_TOKEN` | Required | Telegram bot token |
| `ADMIN_IDS` | Empty | Comma-separated Telegram administrator IDs |
| `CHANNEL_ID` | Empty | Optional channel required before playlist use |
| `DATABASE_URL` | SQLite | SQLAlchemy database connection |
| `USE_INLINE_WORKER` | `true` | Process playlists inside the bot process |
| `REDIS_URL` | `localhost:6379/0` | Redis connection for Celery mode |
| `MAX_PLAYLIST_TRACKS` | `3000` | Maximum imported tracks |
| `MATCH_CONFIDENCE_THRESHOLD` | `0.60` | Minimum track match score |
| `MAX_GLOBAL_QUEUE` | `200` | Maximum active global playlist jobs |

## Testing

Run deterministic unit tests:

```bash
python -m pytest
```

Run provider integration tests separately:

```bash
python -m pytest -m integration
```

## Project Structure

```text
src/playlist_bot/
  bot/          Telegram handlers and middleware
  db/           Database models and repositories
  matching/     Track normalization and confidence scoring
  processing/   Playlist queue and processing pipeline
  providers/    Spotify, Yandex Music, and SoundCloud imports
  targets/      YouTube search integration
tests/          Unit and integration tests
scripts/        Authentication and maintenance utilities
docs/           Additional project documentation
```

## Contributing

Contributions are welcome.

1. Fork the repository
2. Create a focused feature branch
3. Add or update tests
4. Run the test suite
5. Open a pull request

