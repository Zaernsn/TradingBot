# Interlock – autonomous crypto trading bot (Kraken spot, EUR)

Single image with API, web dashboard, database migrations, SQLite ledger and an automatic-HTTPS Caddy proxy.

**Paper trading is the default.** Real orders need `ENABLE_LIVE_TRADING=true`, per-user Kraken API keys (without withdrawal rights) and an explicit start in the dashboard. No strategy is guaranteed to be profitable; use at your own risk.

## Features
- **Momentum rotation strategy:** holds the three strongest of BTC, ETH, SOL, XRP, ADA, DOGE, SHIB, PEPE, LINK, AVAX by 14-day return, only while BTC/EUR is above its 100-day mean, otherwise cash. Rebalances in seven daily tranches.
- **Maker entries** (`MAKER_ENTRIES_ENABLED=true`): post-only limit buys at the best bid with Kraken-side expiry, for lower fees. Exits stay immediate.
- Protective stop monitoring every few seconds, drawdown halt, position and exposure limits.
- Paper and live books kept separate, persistent order ledger with reconciliation.
- Google sign-in (optional), password reset via Resend (optional).

## Quick start
```yaml
services:
  interlock:
    image: zaernsn/interlock:latest
    restart: unless-stopped
    env_file: .env
    environment:
      DATABASE_URL: sqlite:////var/lib/trading-bot/tradingbot.db
      MODEL_DIR: /var/lib/trading-bot/models
    ports: ["80:80", "443:443", "443:443/udp"]
    volumes: [interlock-data:/var/lib/trading-bot]
volumes:
  interlock-data:
```

Minimal `.env`:
```
APP_HOST=your-domain.example      # DNS must point to the server; HTTPS is automatic
APP_PUBLIC_URL=https://your-domain.example
SECRET_KEY=<openssl rand -hex 32>
KRAKEN_ENCRYPTION_KEY=<openssl rand -hex 32>
ENABLE_LIVE_TRADING=false
```
Optional: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` (redirect URI `https://<domain>/api/v1/auth/oauth/google/callback`), `RESEND_API_KEY`, `RESEND_FROM`, `MAKER_ENTRIES_ENABLED`, `MAKER_ENTRY_WAIT_SECONDS`.

Then `docker compose up -d` and open `https://<your-domain>`. Update with `docker compose pull && docker compose up -d`; all data stays in the `interlock-data` volume.

## Tags
- `latest` – current `main` build (published automatically by GitHub Actions on every push)
- `YYYYMMDD` – build of that day, `sha-<commit>` – build of one commit
- `stellwerk-20261218` – redesigned dashboard (Markets, Strategy Lab, simplified Settings)
- `rotation-20261218` – momentum rotation, maker entries, Google sign-in

Platforms: linux/amd64, linux/arm64 (manual tags: amd64 only).
