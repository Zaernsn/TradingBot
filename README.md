<div align="center">

# Interlock

**Self-hosted crypto trading bot for Kraken: momentum rotation, paper mode by default, HTTPS dashboard.**

[![Docker Pulls](https://img.shields.io/docker/pulls/zaernsn/interlock?logo=docker&logoColor=white)](https://hub.docker.com/r/zaernsn/interlock)
[![Image Size](https://img.shields.io/docker/image-size/zaernsn/interlock/latest?logo=docker&logoColor=white&label=image)](https://hub.docker.com/r/zaernsn/interlock)
![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.111-009688?logo=fastapi&logoColor=white)
![React + Vite](https://img.shields.io/badge/React-Vite-61DAFB?logo=react&logoColor=black)
![Paper mode default](https://img.shields.io/badge/default-paper%20trading-success)

</div>

---

Interlock trades Kraken EUR spot markets autonomously from a single Docker image: API, web dashboard, database migrations, SQLite ledger and an automatic-HTTPS Caddy proxy. It starts in **paper mode**. Real orders require an explicit server flag, per-user Kraken keys without withdrawal rights, and a manual start in the dashboard.

> **Strategy profitability has not been established.** Read the [risk disclaimer](#risk-disclaimer) before enabling live trading.

## Contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [How the rotation strategy works](#how-the-rotation-strategy-works)
- [Other strategies](#other-strategies)
- [Execution and safety](#execution-and-safety)
- [Dashboard and accounts](#dashboard-and-accounts)
- [Local development](#local-development)
- [Project structure](#project-structure)
- [Further documentation](#further-documentation)
- [Risk disclaimer](#risk-disclaimer)

## Features

- 🔄 **Momentum rotation** — holds the three strongest of ten major coins by 14-day return, only while BTC is in an uptrend; otherwise cash.
- 💸 **Maker entries** — optional post-only limit buys at the best bid for Kraken's lower maker fee, with exchange-side expiry.
- 🧪 **Paper mode by default** — separate paper and live books; live trading is strictly opt-in.
- 🛡️ **Protective monitoring** — stop checks every few seconds, drawdown halt, position and exposure caps, order reconciliation.
- 🔒 **HTTPS dashboard** — Caddy obtains and renews certificates automatically for your domain.
- 📦 **One Docker image** — API, dashboard, migrations and SQLite ledger; one volume keeps all data across upgrades.
- 🔑 **Google sign-in** (optional), password reset via Resend (optional).
- 🔬 **Research tooling** — automatic strategy research, shadow portfolios and execution-cost evidence.

## Screenshots

| Overview | Strategy Lab | Settings |
|---|---|---|
| ![Overview: entry signals, bot status and paper portfolio](docs/screenshots/dashboard.png) | ![Strategy Lab: candidate research pipeline](docs/screenshots/strategy-lab.png) | ![Settings: guided profiles and EUR impact of limits](docs/screenshots/settings.png) |
| Six entry signals, bot status and the paper portfolio | Research pipeline from candidates to a limited live pilot | Guided profiles with the EUR impact of each limit |

<sub>Screenshots from a fresh demo account in paper mode.</sub>

## Quick start

Requirements: a server with Docker, and a domain whose DNS points to it (ports 80 and 443 open).

1. Copy [`deploy/docker-compose.yml`](deploy/docker-compose.yml) to the server:

   ```yaml
   services:
     interlock:
       image: zaernsn/interlock:latest
       container_name: interlock
       restart: unless-stopped
       env_file:
         - .env
       environment:
         DATABASE_URL: sqlite:////var/lib/trading-bot/tradingbot.db
         MODEL_DIR: /var/lib/trading-bot/models
       ports:
         - "80:80"
         - "443:443"
         - "443:443/udp"
       volumes:
         - interlock-data:/var/lib/trading-bot

   volumes:
     interlock-data:
   ```

2. Create a `.env` next to it (generate each secret with `openssl rand -hex 32`):

   ```dotenv
   APP_HOST=your-domain.example
   APP_PUBLIC_URL=https://your-domain.example
   SECRET_KEY=<random>
   KRAKEN_ENCRYPTION_KEY=<random>
   ENABLE_LIVE_TRADING=false
   ```

3. Start it and open `https://your-domain.example`:

   ```bash
   docker compose up -d
   ```

Update with `docker compose pull && docker compose up -d`; logs with `docker compose logs -f`. All data stays in the `interlock-data` volume. Full hosting guide: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Configuration

Set these in `.env`. See [`.env.example`](.env.example) and [`deployment.env.example`](deployment.env.example) for the complete list.

| Variable | Required | Description |
|---|---|---|
| `APP_HOST` | yes (server) | Domain Caddy serves and requests the HTTPS certificate for. |
| `APP_PUBLIC_URL` | yes | Public base URL, used in e-mail links and OAuth redirects. |
| `SECRET_KEY` | yes | Signs session tokens. Long random value; keep private. |
| `KRAKEN_ENCRYPTION_KEY` | yes | Encrypts users' saved Kraken API keys at rest. Changing it makes saved keys undecryptable. |
| `ENABLE_LIVE_TRADING` | no | Server-wide switch for real orders. Default `false` (paper only). |
| `MAKER_ENTRIES_ENABLED` | no | `true` places live buys as post-only maker limit orders. |
| `MAKER_ENTRY_WAIT_SECONDS` | no | How long a maker entry may rest before it expires (default 20, minimum 5). |
| `KRAKEN_API_KEY` / `KRAKEN_API_SECRET` | no | Server-level keys. Not used as personal live credentials; users save their own keys in Settings. |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | no | Enables Google sign-in. Redirect URI: `https://<domain>/api/v1/auth/oauth/google/callback`. |
| `RESEND_API_KEY` / `RESEND_FROM` | no | Enables password-reset e-mails via Resend. See [docs/SMTP.md](docs/SMTP.md#resend-api-preferred). |

## How the rotation strategy works

Entry strategy `rotation`:

| Rule | Value |
|---|---|
| Universe | BTC, ETH, SOL, XRP, ADA, DOGE, SHIB, PEPE, LINK, AVAX (EUR pairs) |
| Signal | 14-day return |
| Holdings | Top 3, equally weighted |
| Regime filter | Invested only while BTC/EUR closes above its 100-day mean; otherwise EUR |
| Rebalancing | Seven daily tranches, so each tranche rebalances weekly |
| Trading | At most once per completed UTC day; sells before buys; no take-profit |
| Protection | 25% catastrophe stop; memecoins stay within their own position and exposure caps |

**Historical backtest** (train 06/2020–12/2023, test 01/2024–11/2026, after taker fees and slippage): about **+34% per year**, with **drawdowns up to 50%**. These are historical backtest results only; past results do not guarantee future returns. Research scripts, data sources and caveats are in [`research/momentum_rotation/`](research/momentum_rotation/).

Enable it from `backend/`:

```bash
python -m app.cli.rotation --user-id YOUR_ACCOUNT_ID
```

or set `entry_strategy` to `rotation` through the settings API, then start the bot in **Paper** mode first. Switching sells holdings that are not rotation targets.

## Other strategies

### Automatic strategy mode

Settings includes an **Automatic** entry strategy. It classifies the completed-hour market basket as defensive, trending, or accelerating. Defensive and insufficient-data regimes remain in cash; broad trends use cost-aware 24-hour momentum; broad acceleration requires the stricter short-term breakout and volume confirmation. Only an explicit `BUY` signal can open a position. Automatic also includes three bounded **15-minute breakout** candidates alongside its hourly families; research, shadow tests and trading use each candidate's declared candle interval, and unfinished candles cannot generate signals. See [the intraday upgrade and development study](docs/INTRADAY_STRATEGY_UPGRADE_2026_10_11.md).

<details>
<summary>Research, shadow and canary pipeline</summary>

Automatic mode evaluates 24 bounded baseline candidates from five fixed strategy families and may derive at most eight small parameter variants from the best baselines. It never writes or executes strategy code. Research runs in bounded background batches every five minutes, sharing candle snapshots and identical momentum benchmarks within each batch. Failed development or validation gates stop immediately; untested stages remain absent. Tests use chronological development, a 12-hour embargo, validation with two separate positive windows (at least five closed trades each), another embargo, a final test, realistic fee floors, a momentum benchmark and doubled-cost stress.

Passing candidates run in a persistent, restart-safe virtual Shadow portfolio while the account remains in Live mode. There is no minimum forward-day wait: 30 closed virtual trades, positive net/stressed performance, benchmark superiority, drawdown limits and bounded profit concentration qualify a candidate for `LIVE_APPROVED_CANARY`. The first live pilot permits at most one position and 5% total exposure against reconciled equity. A realized pilot loss reaching 1% of starting equity suspends new entries; this is not a guaranteed loss cap. Ten reconciled exits with positive aggregate P&L promote it to `LIVE_APPROVED`; unresolved orders, reconciliation/balance failures, excessive costs or a drawdown halt suspend it. Until a candidate qualifies, Live Automatic remains in cash for new entries while monitoring, reconciliation and exits continue. Automatic reevaluates the approved controller's completed hourly or 15-minute signals and current execution conditions each nominal 30-second entry cycle, preserving retry backoff, order controls and a requirement for new completed evidence after an exit. A new timeframe alone does not establish profitability. See [the faster research release](docs/FASTER_AUTOMATIC_RESEARCH_2026_10_11.md).

Research status is available at `GET /api/v1/bot/research/status`. Portable non-authoritative evidence can be exported with `GET /api/v1/bot/research/metadata/export` and imported with `POST /api/v1/bot/research/metadata/import`; imports are always `IMPORTED_UNVERIFIED` until locally re-evaluated.

Shadow portfolios resume independent normal-cost, doubled-cost and benchmark checkpoints, processing only new candle decisions. Changed frozen settings or previously processed data invalidate the evidence. Optional full-replay comparison and measured timing results are documented in [the incremental shadow release](docs/INCREMENTAL_SHADOW_RELEASE_2026_10_11.md).

Automatic research also archives bounded public spread/depth samples. Strategy Lab shows recorded market conditions and available live execution costs, while replay reports explain fee and modeled slippage drag. See [execution-cost evidence and the saved loss diagnosis](docs/EXECUTION_COST_EVIDENCE_RELEASE_2026_10_11.md). Migration `p61011market` adds the public archive; deployment is required before collection begins.

</details>

### Fast meme momentum

Settings exposes **Fast momentum** as an expert entry strategy: hourly three-hour momentum, six-hour closing-price breakout and volume confirmation. It ranks entries by volatility-adjusted strength, limits orders to 0.1% of daily pair turnover and 5% of available buy/sell depth, and waits one hour after a sale before re-entry. Configure its position, exposure, spread, turnover, and holding-time ceilings in the guided Settings flow; they are not guaranteed order sizes.

<details>
<summary>Thresholds and CLI</summary>

The model BUY threshold accepts 40%: BUY strictly above 40%, HOLD at exactly 40%, SELL below 40%, subject to model qualification. Momentum modes do not use a probability threshold. The preset saves 40% for subsequent model use.

After deploying the updated backend/frontend, select Fast momentum under Strategy & markets, review the EUR impact, and save. Alternatively, from `backend/`, run `python -m app.cli.fast_meme --user-id YOUR_ACCOUNT_ID` to select fast momentum and save 40% while preserving that account's existing allocation and fee limits. The CLI tightens liquidity limits only and caps holding time at 24 hours. It does not start the bot or change trading books. No schema migration is required by this change beyond the repository's existing migrations.

There is no mandatory 8–12-week waiting period. Research assessment still requires sufficient evidence and does not activate trading. This version retains fixed stops/profit targets; 15-minute signals, volatility/trailing exits, market-breadth gating and daily/weekly loss halts remain planned work in [the strategy plan](docs/MEMECOIN_STRATEGY_PLAN.md).

</details>

### Kraken memecoins

Memecoin radar and entries are enabled by default; disable them in Settings if desired. The memecoin-focus migration enables this for existing configurations and clears their watchlists for refresh. The bot automatically discovers candidates from Kraken's public meme category and intersects them with active EUR spot markets every five minutes using fresh exchange liquidity checks and completed hourly history, alongside core crypto. The watchlist tracks up to 30 coins total, prioritizing 25–30 eligible memecoins alongside core crypto. The default and maximum concurrent position count is 20. The monitored shortlist is independent of the concurrent position cap; fewer than 30 may be tracked if Kraken EUR markets or quote/history data are unavailable. Entries are checked for market availability, turnover and spread. Defaults cap each position at 5% and total memecoin exposure at 10%; disabling the feature still allows exits from existing holdings. See the review for research and execution limitations.

Memecoin discovery uses Kraken category membership and live market/ticker data; you do not maintain a tracked-coin list. Candidates with usable quotes are ranked by liquidity, spread and bounded 24-hour momentum, then evaluated with hourly candle momentum. Tracking does not require the stricter turnover/spread entry limits; these are enforced immediately before buying. Category retrieval failures pause new meme discovery instead of silently reverting to a fixed list. Kraken's category page may cover only its currently displayed assets; this is not an exhaustive catalogue of every meme token. Public market discovery requires no private API credentials.

## Execution and safety

### Live trading

Actual live execution uses separate books and persistent order intents. It requires `ENABLE_LIVE_TRADING=true`, saved per-user Kraken credentials without withdrawal permission, dedicated-account checks, Settings confirmation, and an explicit bot start. Emergency stop halts new orders and reconciles pending orders; it does not sell holdings or switch their label to paper.

Connection and live-safety badges both refer to keys saved in the signed-in user's Kraken Connection settings. Server environment keys do not count as personal live credentials. The status distinguishes unsaved and undecryptable keys. Save and Test Connection before explicitly enabling live trading.

Optional planned-loss sizing and holding-time exits default to disabled. The offline research CLI never activates live trading. Research improvements and tracked-coin entry explanations are documented in [Research workflow](docs/RESEARCH_WORKFLOW.md).

### Maker entries (lower fees)

Set `MAKER_ENTRIES_ENABLED=true` to place live BUY orders as Kraken post-only limit orders at the best bid instead of immediate-or-cancel taker orders. Maker fills pay Kraken's lower maker fee. Each order carries a Kraken-side expiry (`MAKER_ENTRY_WAIT_SECONDS`, default 20, minimum 5), so it cannot rest indefinitely even if the bot stops; the bot also cancels any remainder after that wait. An unfilled attempt costs nothing and the same signal may retry up to three times on later cycles. Exits and protective stops always remain IOC taker orders. While a maker entry waits, other order actions for that account wait for the order lock, so keep the wait short. Paper mode is unaffected. Position sizing still reserves the taker fee, so sizing stays conservative.

### Monitoring and market data

The bot refreshes its crypto and memecoin watchlist every five minutes (daily in core-only mode) and uses completed hourly signals on nominal 30-second entry cycles. A separate protective task checks holdings every five seconds during and between entry cycles, sharing the existing order/lease controls. Its 15-second timing target is monitored, not guaranteed. The dashboard shows stale checks and quote failures; these block new entries while exits remain available. Configure slots, position/exposure caps, drawdown, fees and slippage in Settings.

Public market data uses a shared Kraken WebSocket ticker and checksum-validated 100-level book cache, with expiring data and bounded REST fallback. Migration `n61010protection` adds persistent monitoring diagnostics; normal container startup applies it. See [the improvement roadmap](docs/NEXT_IMPROVEMENTS.md) for implementation status and remaining work.

## Dashboard and accounts

### Account overview and trade sizing

The dashboard includes a read-only Kraken spot account overview using the signed-in user's saved API key. It records EUR valuations every five minutes while the dashboard is open; history begins with the first sync, not before. Deposits and withdrawals affect balance change, which is not presented as investment return. Unsupported EUR conversions remain unpriced and prevent a misleading account total. Changing API keys starts a separate history. These snapshots never modify paper or live trading books.

Tracked markets show approximate 1-hour, 24-hour and 1-week price changes, estimated 24-hour EUR-pair volume, sorting, search and memecoin/portfolio filters. Missing data is shown as unavailable. Prices and coin quantities support up to seven decimal places.

Settings uses percentages and grouped controls. Maximum investment per trade is an optional EUR cap, including the fee/slippage reserve (0 disables this additional cap). Smaller allocation/exposure limits still apply. Apply `alembic upgrade head` and rebuild the app to activate the snapshot table and risk field.

### Sign-in and password reset

Google sign-in is available when `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set.

The login page links to password reset. Configure `RESEND_API_KEY`, `RESEND_FROM` and `APP_PUBLIC_URL` first. Links expire after 30 minutes and are single-use. A successful reset invalidates existing sessions and stops the bot while preserving actual holdings. Password-reset delivery supports the Resend HTTP API; see [Resend setup](docs/SMTP.md#resend-api-preferred).

## Local development

```bash
cp .env.example .env        # then set strong secrets
docker compose up --build
```

Open `http://localhost:3000`. Both Compose configurations automatically apply pending database migrations before starting the backend, including updates to existing databases. When starting the backend directly outside Docker, run `python -m app.cli.migrate` from `backend/` first. Use `backend/.venv` for the prepared local Python environment.

Run the backend tests against SQLite from `backend/`:

```bash
DATABASE_URL=sqlite:///./test.db python -m pytest
```

The development stack uses PostgreSQL (`docker-compose.yml`); the production configuration is `compose.production.yml` or the single image via [`deploy/docker-compose.yml`](deploy/docker-compose.yml).

## Project structure

```text
.
├── backend/              FastAPI app (Python 3.11)
│   ├── app/
│   │   ├── api/v1/       REST endpoints: auth, OAuth, bot, market, portfolio, settings
│   │   ├── cli/          migrate, rotation, fast_meme and research commands
│   │   ├── exchanges/    Kraken REST/WebSocket client
│   │   ├── ml/           strategies, rotation model, research
│   │   ├── services/     bot loop, risk, live execution, OAuth
│   │   └── tasks/        scheduled jobs
│   ├── migrations/       Alembic migrations (applied automatically on start)
│   └── tests/            pytest suite
├── frontend/             React + Vite dashboard
├── deploy/               single-image docker-compose.yml and Docker Hub readme
├── docker/               image entrypoint
├── docs/                 deployment, releases, research and plans
├── research/             offline strategy research (momentum rotation backtests)
├── Dockerfile            single production image (API + dashboard + Caddy)
├── docker-compose.yml    local development stack
└── compose.production.yml
```

## Further documentation

- [Production deployment and operation](docs/DEPLOYMENT.md): free/paid hosting options, HTTPS Compose setup, Resend, live activation, backups and history imports.
- [Current review and trading-result priorities](docs/TRADING_BOT_REVIEW.md): resolved findings, verified tests, remaining limitations and evaluation priorities.
- [Release and deployment record, 10 October](docs/RELEASE_2026_10_10.md) and [historical baseline results](docs/RESEARCH_BASELINE_2026_10_10.md). Monitoring and optional entry guards are deployed locally; the historical candidates did not pass the development gate. Experimental exits and 15-minute strategies are not enabled live.

The local Docker stack was rebuilt and registration/login verified after fixing automatic migrations and the frontend API proxy. No external hosting deployment or real exchange acceptance trade has been performed.

Container releases: pushes to `main` must pass all backend/frontend checks before one multi-platform `trading-bot` image is published to GitHub Container Registry with immutable commit tags, provenance and an SBOM. The same workflow also pushes to Docker Hub as [`zaernsn/interlock`](https://hub.docker.com/r/zaernsn/interlock) (`latest`, `YYYYMMDD`, `sha-<commit>`) and syncs the Docker Hub description from `deploy/DOCKERHUB.md`; this needs the repository secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` (a Docker Hub personal access token with Read, Write, Delete scope; Delete is needed only for the description sync) and is skipped with a warning without them. The image contains the API, dashboard, migrations, SQLite ledger and HTTPS proxy. One mounted volume preserves the ledger, models and certificates across image upgrades.

## Risk disclaimer

> [!WARNING]
> Interlock is experimental software, **not financial advice**. Cryptocurrency trading carries a high risk of loss, and the strategies here have not been shown to be profitable. Backtest figures are historical simulations and do not predict future returns. **Live trading is entirely at your own risk.** Run in paper mode first, use a dedicated Kraken account with API keys that cannot withdraw, and only trade money you can afford to lose.
