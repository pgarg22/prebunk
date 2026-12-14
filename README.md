# Prebunk Desk

A lightweight, AI-assisted prebunking workflow tool for newsrooms, implementing the IMS concept note: signal monitoring, narrative clustering and threat scoring, prebunk brief generation, a template library, and a post-publication feedback loop.

## Architecture

```
prebunk/
├── backend/                 FastAPI + SQLite
│   └── app/
│       ├── main.py          app entrypoint, optional ingestion scheduler
│       ├── routes.py        all API endpoints
│       ├── config.py        settings loaded from .env
│       ├── db.py, models.py SQLite via SQLAlchemy (signals, clusters, briefs, feedback)
│       ├── llm.py           provider-agnostic LLM wrapper (Anthropic / OpenAI)
│       ├── analysis.py      clustering, threat scoring, brief generation
│       ├── templates.py     the three prebunking editorial formats
│       └── ingest/          one connector per source + runner
│           ├── rss.py       RSS feeds from local news sites
│           ├── telegram.py  public channels via t.me/s/ preview (no credentials)
│           ├── reddit.py    public JSON endpoints
│           ├── youtube.py   Data API v3 (free quota)
│           ├── gtrends.py   rising related queries via pytrends
│           └── x.py         X API v2 recent search (paid)
└── frontend/                React (Vite) triage dashboard
```

## Setup

### 1. Backend

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example .env        # then edit .env
uvicorn app.main:app --reload --port 8000
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev                    # http://localhost:5173, proxies /api to :8000
```

### 3. Minimum configuration to see it work

In `backend/.env`, set at least:

- `LLM_PROVIDER` and the matching API key (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY`)
- `MONITOR_KEYWORDS` — comma-separated keywords in the pilot country's language
- At least one source, e.g. `RSS_FEEDS` or `TELEGRAM_CHANNELS`

Then in the dashboard: **Collect signals** → **Analyze narratives** → select a cluster → **Generate prebunk brief**. You can also submit a manual journalist tip with **New tip** and analyze it without any source configured.

## Workflow (maps to the concept note)

1. **Signal monitoring** — `POST /api/ingest/run` (or the scheduler via `INGEST_INTERVAL_MINUTES`) pulls from RSS, Telegram, Reddit, YouTube, Google Trends, X, plus manual tips via `POST /api/tips`.
2. **Narrative clustering + threat scoring** — `POST /api/analyze/run` groups unclustered signals into narrative clusters via the LLM, marks non-disinformation signals as noise, and scores each cluster 0-10 on virality, harm, and technique alignment. Threat score = 0.4·virality + 0.4·harm + 0.2·technique.
3. **Prebunk brief generator** — per cluster, produces claim summary, why it is false or misleading, checkable counter-facts, editorial angle, and a recommended format, exported as copyable markdown.
4. **Template library** — myth-busting explainer, technique-exposure article, trusted-messenger frame (`GET /api/templates`).
5. **Feedback loop** — after publishing, record "still spreading" or "contained" per cluster. Stored in the `feedback` table.

## Radar capabilities (LetsData-style, pilot scale)

- **Coordination detection** (`coordination.py`, statistical, no LLM): flags copy-paste amplification (near-identical posts from multiple accounts, word-shingle Jaccard), volume bursts vs a 7-day baseline, and one narrative appearing on 3+ platforms within 24h. Evidence strings are shown on the cluster and in alerts. Caveat: legitimate wire-service syndication across RSS feeds can look like copy-paste amplification; treat evidence as leads, not proof.
- **Alerts** (`alerts.py`): Telegram bot messages when a cluster crosses the threat or coordination threshold, or matches a watchlist playbook. Throttled to one alert per cluster per 6h. Configure TELEGRAM_BOT_TOKEN and TELEGRAM_ALERT_CHAT_ID; empty means alerts are off.
- **Playbook watchlist**: recurring narratives with trigger keywords, managed in the dashboard or created one-click from any cluster. New signals matching a playbook are clustered and alerted before LLM analysis runs, so predicted recurrences are caught even if the LLM is down.
- **Always-on mode**: set INGEST_INTERVAL_MINUTES (e.g. 60) and the scheduler runs the full pipeline: ingest, cluster, track prebunks, detect coordination, alert. LLM failures inside the scheduled run never block coordination detection or alerting.

## Anticipation and memory (added after pilot feedback)

- **Forecasting modes** (FORECASTING env): "confirm" (default) extracts events but predicts nothing until a journalist confirms the event in the Events panel; "on" is fully automatic; "off" disables extraction and forecasting entirely, leaving the watchlist as the anticipation mechanism.
- **Event-driven forecasting**: each analysis run extracts up to 5 upcoming events from recent news signals (elections, rulings, campaigns), then predicts 2 likely disinformation narratives per event, stored as "forecast" clusters. Generate their prebunk briefs before anything circulates. When real signals match a forecast, it auto-promotes to open and fires a FORECAST MATERIALIZED alert. Journalists veto via dismiss; `GET /api/events` lists tracked events. Caveat: forecasts are LLM predictions grounded in the signals, strongest for national-level dynamics, weakest for hyper-local ones.
- **Embedding narrative memory** (optional, set EMBEDDING_PROVIDER): watchlist matching becomes paraphrase-robust ("votes from abroad were forged" matches a "diaspora vote fraud" playbook with zero shared keywords), and when the LLM proposes a new cluster, it is first compared against dismissed and prebunked history; a returning narrative reopens the old cluster instead of starting fresh, preserving its brief and feedback. Thresholds are constants in analysis.py (WATCHLIST_SIM, RECURRENCE_SIM), conservative defaults to tune with pilot data.
- **Feedback-calibrated scoring (the learning loop)**: every scoring call now includes up to 8 past narratives with their scores and their measured outcomes, balanced between contained and still-spreading cases, and instructs the model to adjust against that track record. Forecasting likewise receives its own materialized vs dismissed record. With an empty feedback table both injections are empty strings, so the tool behaves identically on day one and learns gradually as outcomes accumulate. Caveat: this is prompt-based calibration, not statistical training; at pilot sample sizes it grounds judgment but no measurable accuracy gain can honestly be promised.
- **Actor tracking** (`GET /api/actors`, statistical, no LLM): accounts and channels appearing across multiple narratives, with sample narratives. Leads for technique-exposure stories, not proof of coordination.

## Activity log

Every dashboard action is logged to `backend/logs/activity.log` (rotating, 2MB x 3 files): all API calls with method, path, status, duration and request body (which covers every action button), every message shown in the activity bar (prefixed `UI | displayed:`), and UI-only interactions like panel toggles, cluster selection, and brief copying (prefixed `UI | button:`). Useful for the pilot evaluation (what did journalists actually use?) and for debugging reports.

## Data retention (privacy by design)

Raw signals (post text, author names) older than SIGNAL_RETENTION_DAYS (default 30, 0 = keep forever) are rolled up into anonymous daily counts per date, cluster, and source, then deleted, on every pipeline run. Everything the tool has learned survives: clusters, summaries, embeddings (narrative memory), scores, briefs, feedback outcomes, watchlist, and emergent terms. Time-series charts and decay statistics transparently include the rollups, so long-horizon analytics outlive the raw data. Coordination detection and discovery need raw text within their 8-14 day windows, so retention below 14 degrades them. This makes "data retained only as long as needed" true in code, which matters for platform API applications and for source protection.

## Statistical analysis layer (no LLM)

- **Narrative time-series** (`GET /api/clusters/{id}/timeseries` + chart in the detail view): daily signal counts for 14 days, day-over-day velocity, and a marker on the prebunk publication date so the effect on the curve is visible.
- **Bot-likeness indicators** (in `/api/actors`): posts per day, inter-post interval regularity (coefficient of variation; below 0.3 across 5+ posts is flagged as bot-like timing), and share of posts in 00:00-05:00 UTC. Caveats: depends on author metadata (RSS provides almost none) and the odd-hours measure is UTC, so read it against the audience timezone.
- **Actor co-occurrence network** (`GET /api/actors/network`): pairs of accounts repeatedly active in the same narratives. Displayed as a ranked list; a lead, not proof.
- **Calibration statistics** (in `/api/metrics` and the Metrics panel): average threat score of contained vs still-spreading prebunked narratives, with a directional verdict. This quantifies whether the learning loop is working.
- **Z-score anomaly detection** (in `coordination.py`): burst detection now measures each cluster's last 24h against its own 14-day history (z >= 3), falling back to the fixed 3x ratio rule when history is too short or has zero variance. Fewer false alarms as data accumulates.

## Discovery: finding narratives before anyone names them (no LLM)

- **Emergent term detection**: every analysis run compares 24h word/phrase frequencies in the ingested stream against a 7-day baseline and surfaces spiking terms (5+ occurrences, 3x+ above baseline) in the Discovery panel. Language-agnostic, works on Cyrillic. This is how the desk discovers tomorrow's keyword before any fact-checker has written about it.
- **Adaptive keywords** (ADAPTIVE_KEYWORDS=suggest|auto|off): monitored terms are appended to MONITOR_KEYWORDS for every keyword-driven connector, closing the loop from discovery in curated channels to measurement across platforms. Auto mode promotes at most 3 top terms per run. Cost caution: once X is configured, adopted terms are searched there too, at X's per-post prices.
- **Novelty alerts** (needs the embedding provider and 5+ historical clusters): a new cluster with similarity below 0.35 to everything previously seen is flagged "novel" on the board and alerted, because unprecedented narratives are exactly the ones nobody is prepared to prebunk. Dismissed terms and narratives stay dismissed.
- Structural note: discovery is bounded by ingestion. These features surface what your curated channels and feeds carry; channel breadth remains the foundation.

## Predictive statistics (no LLM, pure Python)

- **Hawkes branching ratio** (in the cluster time-series): fits a self-exciting point process to a cluster's timestamps and reports whether the cascade is subcritical (dying on its own), near-critical, or supercritical (self-sustaining). Activates at 30+ events in 14 days; validated to recover a known branching ratio from synthetic cascades.
- **Statistical score calibration** (in cluster detail and metrics): logistic fit of threat score to the empirical probability of still-spreading, shown as "scores like this kept spreading N% of the time". Arms itself at 30+ recorded outcomes with 5+ in each class; until then it reports its arming status honestly.
- **Bayesian threat adjustment** (the "adjusted" chip): treats the LLM score as a Beta prior and shrinks it toward observed evidence (days active, platform spread, coordination). A high score on a dead narrative drops; a low score on a hot one rises. Transparent pseudo-observation model, works from day one.
- **Survival analysis** (in metrics): Kaplan-Meier narrative lifetimes for prebunked vs other narratives with a log-rank test, replacing the descriptive half-life comparison with a defensible statistic once 5+ narratives per group have ended.

## Advanced signal processing (no LLM)

- **Growth curves and peak prediction**: each cluster's trajectory is classified (growing, plateau, declining, dormant) with a doubling time, and growing narratives get a logistic-fit peak estimate. Pre-peak logistic fits are weakly identified, so the UI shows an explicit date range, not a single confident date.
- **Cross-platform lead-lag** (`GET /api/clusters/{id}/propagation`): lagged correlation between per-platform time-series in 6h buckets, e.g. "telegram leads x by ~12h". Needs a narrative on 2+ platforms with 5+ signals each.
- **Decay and prebunk effect size** (in `/api/metrics`): post-peak half-life of narratives, compared between prebunked and not. Labeled descriptive-only; pilot samples cannot support significance claims.
- **CUSUM changepoint detection** (in `coordination.py`): catches gradual sustained volume shifts that evade the single-day z-score.
- **Temporal fingerprints** (in `coordination.py`): metronomic posting rhythm (burstiness of inter-arrival times near -1) and concentration of posts in a single 3-hour UTC window, both added to coordination evidence. Same author/timestamp caveats as other actor statistics.

## Grounding, language, metrics, extra platforms

- **Grounded briefs** (`grounding.py`): before writing a brief, the tool queries Google's free Fact Check Tools API and fetches the text of the cluster's news-signal URLs; the LLM must tie each counter-fact to a source URL or mark it NEEDS VERIFICATION. Retrieved evidence is listed at the bottom of every brief. Caveat: fact-check database coverage is thin in smaller languages.
- **Multilingual** (PROGRAMME_LANGUAGE): all analysis output, from cluster titles to briefs, is written in the configured language regardless of signal language. Caveat: LLM quality degrades in lower-resource languages; review briefs accordingly.
- **Pilot metrics** (Metrics button / `GET /api/metrics`): narratives by status, average detection-to-brief and detection-to-prebunk hours, auto-tracked prebunk outcomes, forecast materialization rate, signals by source. Computed live from the database, mapping to the concept note's success metrics.
- **Bluesky** (free public search, no key) and **Mastodon** (public hashtag timelines on a configured instance, no key). Caveat: these connectors could not be live-tested from the development sandbox; if one errors on first run, send me the message. Mastodon matching is hashtag-based, so single-word keywords work best there.

## Source-by-source caveats (read before the pilot)

| Source | Method used here | Caveat |
|---|---|---|
| RSS | feedparser | None. Most reliable source. Tip: Google News RSS search feeds (news.google.com/rss/search?q=KEYWORD&hl=xx&gl=XX) turn this into keyword monitoring across thousands of outlets. |
| GDELT | Free DOC 2.0 API, no key | Global news in 100+ languages, 24h window, 25 records per keyword. Noisy; keep keywords tight. |
| Wikipedia | MediaWiki API polling, no key | Emits a signal when a keyword-relevant article gets 10+ edits in 24h (possible edit war). One signal per article per day. Set WIKIPEDIA_LANG. Threshold is a constant in wikipedia.py. |
| YouTube comments | Same key as YouTube search | Comments from up to 5 surfaced videos per keyword, 1 quota unit per video vs 100 per search. Videos with disabled comments are skipped. |
| Telegram | Scrapes the public `t.me/s/<channel>` preview | No credentials needed, but the HTML can change without notice. For production, migrate to Telethon with API credentials. |
| Reddit | Public `.json` endpoints | Works at low volume with a descriptive User-Agent. The official free tier (60 req/min) requires OAuth; switch if you hit 429s. |
| YouTube | Data API v3 | Free within 10,000 units/day. Each keyword search costs 100 units, so ~100 searches/day. |
| Google Trends | pytrends | Unofficial library, breaks periodically when Google changes internals. Failures are non-fatal (per-source isolation in the runner). |
| X (Twitter) | API v2 recent search, bearer token | Paid per post read (~$0.005/post). Keep keywords tight and run ingestion manually while piloting to control cost. |
| WhatsApp | Manual tips form | No public API exists; matches the concept note's manual-entry approach. |

## Honest limitations of this v1

- **LLM outputs need editorial review.** Briefs instruct the model to mark uncertain claims NEEDS VERIFICATION and every brief carries a verify-before-publication footer, but nothing here replaces journalist verification.
- **The feedback loop records outcomes but does not yet retrain scoring.** Calibrating the scoring prompt against recorded outcomes is the natural next step once you have pilot data.
- **Clustering runs on batches of up to 40 unclustered signals per call.** Run analysis repeatedly for large backlogs.
- **No auth on the API.** Fine for a local pilot; add authentication before deploying anywhere shared.
- **SQLite is the store.** Right for a one-country pilot; swap `DATABASE_URL` to Postgres for multi-country scale.

## API reference

| Method | Path | Purpose |
|---|---|---|
| POST | /api/ingest/run | Run all configured connectors |
| POST | /api/analyze/run | Cluster + score unprocessed signals |
| GET | /api/signals | Recent signals |
| POST | /api/tips | Submit a journalist tip |
| GET | /api/clusters?status= | Triage board, sorted by threat |
| GET | /api/clusters/{id} | Cluster with signals, briefs, feedback |
| POST | /api/clusters/{id}/brief | Generate a prebunk brief |
| POST | /api/clusters/{id}/feedback | Record post-publication outcome |
| POST | /api/clusters/{id}/status | open / prebunked / dismissed |
| GET | /api/templates | Editorial template library |
