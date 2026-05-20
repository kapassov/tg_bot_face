# Production Deployment Runbook

Target: single VPS (4–8 vCPU, 8–16 GB RAM) for ~5K users.

## 0. Pre-flight checks

```bash
# Generate fresh secrets — do this ONCE, then save in your password manager.
python -c "import secrets; print('JWT_SECRET=' + secrets.token_urlsafe(48))"
python -c "import secrets; print('ADMIN_PASSWORD=' + secrets.token_urlsafe(24))"
python -c "import secrets; print('TELEGRAM_WEBHOOK_SECRET=' + secrets.token_urlsafe(32))"
python -c "import secrets; print('STORAGE_SIGNING_SECRET=' + secrets.token_urlsafe(48))"
python -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(24))"
```

## 1. .env

```bash
cp .env.prod.example .env
nano .env
# fill in the secrets you generated, your domain, OPENAI_API_KEY,
# TELEGRAM_BOT_TOKEN, GEMINI_API_KEY, REPLICATE_API_TOKEN
```

⚠️ The backend WILL refuse to start in `ENVIRONMENT=production` if any of
these are missing or use the default `change-me` values:
`JWT_SECRET`, `ADMIN_PASSWORD`, `TELEGRAM_WEBHOOK_SECRET`,
`OPENAI_API_KEY`, `OPENAI_ANALYSIS_MODEL`. See
`apps/backend/app/core/config.py::validate_settings` for the full list.

## 2. DNS + TLS

Point two A records at the server:
- `api.your-domain.com` → backend (Caddy listens 443, forwards to :8000)
- `app.your-domain.com` → admin SPA (forwards to :5173)

Then on the host:
```bash
sudo apt install caddy
sudo cp Caddyfile /etc/caddy/Caddyfile
# edit /etc/caddy/Caddyfile, replace your-domain.com
sudo systemctl reload caddy
```

Caddy auto-provisions Let's Encrypt certificates and adds HSTS / CSP.

## 3. Bring up the stack

```bash
docker compose pull           # pulls postgres, redis images
docker compose build          # builds backend + frontend
docker compose up -d
docker compose ps             # all should be "healthy" / "running"
docker compose logs -f backend
```

This starts: postgres, redis, backend (FastAPI), 6 Celery workers
(analysis, report, after_photo, telegram, broadcast, maintenance),
Celery Beat, and the frontend SPA.

For monitoring:
```bash
docker compose --profile monitor up -d flower
# then http://127.0.0.1:5555 over an SSH tunnel
```

## 4. Verify

```bash
curl -fsS https://api.your-domain.com/health      # {ok: true}
curl -fsS https://api.your-domain.com/readyz      # config sanity

# Telegram webhook check
curl -fsS "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/getWebhookInfo"

# Make a test analysis end-to-end through Telegram
```

## 5. Sizing notes (5K users)

| Component | Default | When to raise |
|---|---|---|
| `WEB_CONCURRENCY` | 4 | Web requests > 200/s sustained |
| `ANALYSIS_WORKER_CONCURRENCY` | 4 | analysis queue depth > 10 |
| `TELEGRAM_WORKER_CONCURRENCY` | 4 | telegram queue depth > 50 |
| `BROADCAST_WORKER_CONCURRENCY` | 2 | broadcasting to > 5K users repeatedly |
| Postgres `max_connections` | 200 | adjust to (web_workers + celery_workers) * pool_size + headroom |
| Redis `maxmemory` | 512 MB | watch eviction stats |

## 6. Backups

```bash
# Postgres nightly
docker compose exec -T postgres pg_dump -U postgres bella_vladi_bot | gzip > /backups/bv-$(date +%F).sql.gz

# Storage volume (user photos, generated PNGs)
tar -czf /backups/bv-storage-$(date +%F).tar.gz -C /var/lib/docker/volumes/<project>_backend_storage/_data .
```

Retention is automatically enforced inside the app:
- `RETENTION_PHOTOS_DAYS` (default 90) — original user photos deleted.
- `RETENTION_EVENT_LOGS_DAYS` (180) — `event_logs` and `report_view_events` purged.
- `RETENTION_AI_JOB_LOGS_DAYS` (60) — `ai_job_logs` purged.

Celery Beat runs these nightly at 03:15–03:45 UTC.

## 7. Common ops

```bash
# Tail one worker
docker compose logs -f worker_analysis

# Re-run a stuck analysis (admin UI also exposes a button)
docker compose exec backend python -c "
from app.workers.tasks_analysis import enqueue_analysis
enqueue_analysis(<analysis_id>)
"

# Bring a new prompt template into the DB without a redeploy
# (use the admin UI → Prompts page)

# Rotate JWT_SECRET
# - update .env
# - docker compose up -d backend  (cookie-based admin sessions invalidated;
#   public-report signed URLs invalidated; old links 401)
```

## 8. What was hardened for prod (changelog vs audit baseline)

- Fail-fast secrets validation (`validate_settings`).
- `/storage` static mount removed; new `/api/storage/<path>` requires
  admin JWT (Bearer or `bv_admin_session` cookie) **or** signed HMAC.
- `ai_mock_mode` is now explicit (`ALLOW_MOCK_MODE=true`), prod refuses.
- Per-queue Celery containers: `analysis`, `report`, `after_photo`,
  `telegram`, `broadcast`, `maintenance` + Beat scheduler.
- Broadcasts chunked to ≤200 recipients with a global ~25 msg/sec cap.
- `autoretry_for` narrowed to network/RateLimit; permanent errors fail
  fast and notify the user.
- Admin regenerate-* endpoints return 202 and dispatch to the analysis
  queue (no more web-worker blocking on OpenAI).
- Telegram Bot singleton across all Celery tasks + a single Dispatcher.
- aiogram middlewares: per-user throttling + central error handler.
- Photos resized to ≤1600px before vision API (saves tokens + memory).
- DB: JSONB on Postgres, GIN indexes on selected_problems/tags, composite
  indexes for hot admin queries, legacy v2/v3/v4 columns dropped
  (`alembic upgrade head` runs automatically on backend startup).
- Race-safe singletons via `pg_advisory_xact_lock` (BotSettings, seed).
- Structured JSON logging with per-request IDs; optional Sentry.
- Postgres / Redis bound to 127.0.0.1; HTTPS terminated by Caddy.
- Non-root container user; tini PID 1.
