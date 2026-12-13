# Playlist Bot — Architecture & Design

## 1. Technology Stack

| Layer | Technology | Why |
|-------|------------|-----|
| Language | Python 3.12+ | Rich async ecosystem, fast MVP iteration |
| Telegram Bot | aiogram 3.x | Native async, FSM, inline keyboards |
| Task Queue | Celery 5 + Redis | Reliable background jobs, retries, resume |
| Database | PostgreSQL 16 | ACID, JSON fields, analytics queries |
| ORM | SQLAlchemy 2.0 (async) | Type-safe models, migrations via Alembic |
| Cache | Redis | Rate-limit counters, session cache, progress |
| HTTP Client | httpx | Async API calls to music services |
| Config | pydantic-settings | Typed env-based configuration |
| Logging | structlog | Structured JSON logs for production |
| Deployment | Docker Compose → VPS/K8s | Bot + worker + postgres + redis |

## 2. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                     Telegram Bot Layer (aiogram)                 │
│  /start /help │ subscription gate │ progress UI │ result delivery│
└────────────────────────────┬────────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────────┐
│                    Processing Orchestrator                       │
│  enqueue job │ resume from checkpoint │ aggregate stats          │
└─────┬──────────────────┬──────────────────┬─────────────────────┘
      │                  │                  │
┌─────▼─────┐   ┌────────▼────────┐  ┌─────▼──────┐
│ Playlist  │   │ Track Matching  │  │  Celery    │
│ Provider  │   │ Layer           │  │  Workers   │
│ Layer     │   │ normalize/score │  │  (async)   │
└─────┬─────┘   └────────┬────────┘  └─────┬──────┘
      │                  │                  │
 SpotifyProvider    YouTubeSearchTarget   Redis broker
 (extensible)       MusicBrainz enrich     PostgreSQL
```

**Principle:** Each music service implements `PlaylistProvider`. Each result target implements `MatchTarget`. Adding Spotify ≠ rewriting matching or bot logic.

## 3. Directory Structure

```
playlist-bot/
├── docker-compose.yml
├── Dockerfile
├── pyproject.toml
├── alembic.ini
├── .env.example
├── docs/
│   └── ARCHITECTURE.md
├── alembic/
│   └── versions/
└── src/playlist_bot/
    ├── main.py                 # Bot entrypoint
    ├── worker.py               # Celery entrypoint
    ├── config.py
    ├── bot/
    │   ├── handlers/           # start, playlist, subscription, admin
    │   ├── keyboards.py
    │   └── middlewares/
    ├── providers/
    │   ├── base.py             # PlaylistProvider ABC
    │   ├── registry.py         # URL detection & routing
    │   └── spotify/
    ├── matching/
    │   ├── normalizer.py       # Strip feat., remastered, etc.
    │   ├── scorer.py           # Confidence scoring
    │   └── matcher.py          # Orchestrates search targets
    ├── targets/
    │   ├── base.py             # MatchTarget ABC
    │   └── youtube.py          # YouTube Data API search (links only)
    ├── processing/
    │   ├── tasks.py            # Celery tasks
    │   └── progress.py         # Checkpoint & Telegram updates
    ├── db/
    │   ├── models.py
    │   ├── repository.py
    │   └── session.py
    ├── cache/redis.py
    ├── admin/stats.py
    └── utils/rate_limit.py
```

## 4. Database Schema

### users
| Column | Type | Description |
|--------|------|-------------|
| id | BIGINT PK | Telegram user ID |
| username | VARCHAR | @username |
| first_seen_at | TIMESTAMPTZ | First /start |
| is_subscribed | BOOLEAN | Last known channel subscription |
| subscribed_at | TIMESTAMPTZ | When subscription verified |
| playlists_processed | INT | Counter |
| tracks_processed | INT | Counter |

### playlists
| Column | Type | Description |
|--------|------|-------------|
| id | UUID PK | Internal ID |
| user_id | BIGINT FK | Owner |
| source_service | VARCHAR | spotify, apple_music, … |
| source_playlist_id | VARCHAR | External ID |
| source_url | TEXT | Original link |
| title | VARCHAR | Playlist name |
| author | VARCHAR | Creator |
| track_count | INT | Total tracks |
| status | ENUM | pending, processing, completed, failed, cancelled |
| found_count | INT | Matched tracks |
| not_found_count | INT | Unmatched |
| error_message | TEXT | Last fatal error |
| progress_message_id | BIGINT | Telegram message for live updates |
| created_at | TIMESTAMPTZ | |
| completed_at | TIMESTAMPTZ | |

### tracks
| Column | Type | Description |
|--------|------|-------------|
| id | UUID PK | |
| playlist_id | UUID FK | |
| position | INT | Order in playlist |
| title | VARCHAR | |
| artist | VARCHAR | |
| album | VARCHAR NULL | |
| source_track_id | VARCHAR | External track ID |
| match_status | ENUM | pending, found, not_found, error |
| match_confidence | FLOAT | 0.0–1.0 |
| match_url | TEXT NULL | Result link (e.g. YouTube) |
| match_title | VARCHAR NULL | Matched title |
| match_artist | VARCHAR NULL | Matched artist |
| error_message | TEXT NULL | |
| processed_at | TIMESTAMPTZ NULL | |

### processing_checkpoints
| Column | Type | Description |
|--------|------|-------------|
| playlist_id | UUID PK FK | |
| last_processed_position | INT | Resume point |
| updated_at | TIMESTAMPTZ | |

### subscription_events
| Column | Type | Description |
|--------|------|-------------|
| id | SERIAL PK | |
| user_id | BIGINT FK | |
| event_type | ENUM | checked, subscribed, unsubscribed |
| created_at | TIMESTAMPTZ | |

## 5. API Integrations (MVP)

### Spotify Web API (Playlist Provider)
- **Auth:** Client Credentials Flow (server-to-server)
- **Endpoints:** `GET /playlists/{id}`, `GET /playlists/{id}/tracks` (paginated, 100/page)
- **Scope:** Public playlists only for MVP
- **Rate limit:** ~180 req/min — handled via token bucket + retry

### YouTube Data API v3 (Match Target)
- **Auth:** API key
- **Endpoint:** `search.list` (type=video, q=`Artist - Track`)
- **Output:** Video URL only — no download, no DRM bypass
- **Quota:** 10,000 units/day — batch conservatively, cache results

### MusicBrainz (Optional enrichment)
- **Auth:** User-Agent header (required)
- **Use:** ISRC/recording lookup for higher match confidence
- **Rate limit:** 1 req/sec — strict throttle

### Telegram Bot API
- `getChatMember` — subscription verification
- `editMessageText` — live progress bar
- `sendDocument` — export results (TXT)

### Future providers (stubbed)
- Apple Music: MusicKit API
- YouTube Music: YouTube Data API + playlist parsing
- Deezer: Deezer API
- SoundCloud: oEmbed + API

## 6. Queue System & Large Playlist Processing

```
User sends URL
    → Bot creates playlist record (status=pending)
    → Celery task: process_playlist(playlist_id)
        → Provider fetches all tracks (paginated, stored in DB)
        → For each track from checkpoint:
            → Normalize query
            → Search targets (YouTube)
            → Score & pick best match
            → Save track result + update checkpoint
            → Every N tracks: update Telegram progress message
        → Mark completed, send final summary + export file
```

**Resume:** `processing_checkpoints.last_processed_position` — on worker crash, re-queue picks up from last saved position. Already-processed tracks are skipped.

**Progress updates:** Updates are throttled to every 5 seconds (configurable via `progress_update_interval`) to avoid Telegram rate limits.

**Concurrency:** Single playlist processed sequentially per track (matching accuracy > speed). Multiple playlists can run on different workers.

## 7. Track Matching System

### Normalization pipeline
1. Lowercase, trim whitespace
2. Remove suffixes: `(Official Video)`, `[Remastered]`, `(feat. …)`, `- Single`, etc.
3. Normalize unicode dashes (—, –, -)
4. Split primary artist from `feat.` / `&` / `,`
5. Build query: `{primary_artist} - {track_title}`

### Scoring (0.0–1.0)
| Signal | Weight |
|--------|--------|
| Exact normalized title match | 0.4 |
| Artist overlap (token set) | 0.35 |
| Duration proximity (if available) | 0.15 |
| Album match | 0.1 |

**Threshold:** ≥ 0.75 = found, 0.5–0.74 = found with warning, < 0.5 = not_found

### Anti-collision
- Same title, different artist → artist token overlap must exceed 0.5
- Prefer results where both title AND artist score high

## 8. Error Handling & Rate Limits

| Mechanism | Implementation |
|-----------|----------------|
| Retry | Celery autoretry (max 3, exponential backoff) |
| API 429 | Respect `Retry-After`, token bucket per service |
| API 5xx | Retry with jitter |
| Partial failure | Track-level errors don't stop playlist |
| Checkpoint | Save after each track |
| Telegram flood | Rate limit edits (max 1/2 sec), batch updates |
| Idempotency | Track position + playlist_id unique constraint |

Redis keys:
- `ratelimit:spotify:{minute}` — request counter
- `ratelimit:youtube:{day}` — quota counter
- `cache:match:{hash}` — cached match results (24h TTL)

## 9. Deployment

### Docker Compose (MVP)
```yaml
services:
  bot:      # aiogram polling/webhook
  worker:   # celery worker
  beat:     # optional scheduled tasks (stats)
  postgres:
  redis:
```

### Environment variables
- `BOT_TOKEN`, `CHANNEL_ID`, `ADMIN_IDS`
- `DATABASE_URL`, `REDIS_URL`
- `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`
- `YOUTUBE_API_KEY`

### Production checklist
1. Webhook mode behind nginx (optional for MVP polling is fine)
2. PostgreSQL backups (daily)
3. Redis persistence (AOF)
4. Sentry for error tracking
5. Health checks on bot + worker
6. Log aggregation (Loki/CloudWatch)

### Scaling path
- Horizontal: add Celery workers
- PostgreSQL read replica for admin stats
- Separate Redis for cache vs broker at scale

## 10. MVP Scope Boundaries

**In scope:**
- Spotify playlist import
- YouTube link matching (legal metadata search)
- Subscription gate (single channel)
- Progress UI with stats
- TXT export of results
- Admin /stats command
- Resume after failure

**Out of scope (post-MVP):**
- Audio file delivery / DRM bypass
- Apple Music, Deezer parsers
- Premium, referrals, WebApp
- Broadcast messages to users
