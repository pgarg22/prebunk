import json as _json
import logging
import os
import time
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .db import Base, SessionLocal, engine
from .routes import router

scheduler = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global scheduler
    Base.metadata.create_all(bind=engine)
    # lightweight migration for databases created before these columns existed
    from sqlalchemy import text
    with engine.connect() as conn:
        for stmt in (
            "ALTER TABLE clusters ADD COLUMN prebunked_at DATETIME",
            "ALTER TABLE feedback ADD COLUMN kind VARCHAR(16) DEFAULT 'manual'",
            "ALTER TABLE clusters ADD COLUMN coordination_score FLOAT DEFAULT 0",
            "ALTER TABLE clusters ADD COLUMN coordination_evidence TEXT DEFAULT '[]'",
            "ALTER TABLE clusters ADD COLUMN last_alert_at DATETIME",
            "ALTER TABLE clusters ADD COLUMN watchlist_id INTEGER",
            "ALTER TABLE clusters ADD COLUMN event_id INTEGER",
            "ALTER TABLE clusters ADD COLUMN embedding TEXT",
            "ALTER TABLE signals ADD COLUMN embedding TEXT",
            "ALTER TABLE watchlist ADD COLUMN embedding TEXT",
            "ALTER TABLE events ADD COLUMN confirmed BOOLEAN DEFAULT 0",
            "ALTER TABLE clusters ADD COLUMN novel BOOLEAN DEFAULT 0",
        ):
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                pass  # column already exists
    if settings.ingest_interval_minutes > 0:
        from apscheduler.schedulers.background import BackgroundScheduler

        from . import alerts, analysis, coordination, discovery, retention
        from .ingest import runner

        def job():
            """Full radar pipeline: ingest, cluster, track, detect, alert."""
            db = SessionLocal()
            try:
                runner.run_all(db)
                discovery.update_terms(db)
                try:
                    analysis.run_clustering(db)
                    analysis.track_prebunked(db)
                    analysis.extract_events(db)
                    analysis.generate_forecasts(db)
                except Exception:
                    pass  # LLM failures must not stop coordination detection
                coordination.detect(db)
                alerts.check_and_alert(db)
                retention.rollup_and_purge(db)
            finally:
                db.close()

        scheduler = BackgroundScheduler()
        scheduler.add_job(job, "interval", minutes=settings.ingest_interval_minutes)
        scheduler.start()
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


os.makedirs("logs", exist_ok=True)
activity_log = logging.getLogger("prebunk.activity")
activity_log.setLevel(logging.INFO)
if not activity_log.handlers:
    _handler = RotatingFileHandler("logs/activity.log", maxBytes=2_000_000,
                                   backupCount=3, encoding="utf-8")
    _handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s"))
    activity_log.addHandler(_handler)

app = FastAPI(title="Prebunk Desk", lifespan=lifespan)


@app.middleware("http")
async def log_requests(request, call_next):
    """Log every API call: covers every action button in the dashboard."""
    start = time.monotonic()
    body_note = ""
    if request.url.path.startswith("/api") and request.method in ("POST", "DELETE", "PUT", "PATCH"):
        raw = await request.body()  # cached; downstream handlers can still read it
        if raw:
            body_note = " | body: " + raw.decode("utf-8", errors="replace")[:500]
    response = await call_next(request)
    if request.url.path.startswith("/api") and request.url.path != "/api/log":
        ms = (time.monotonic() - start) * 1000
        activity_log.info(
            f"{request.method} {request.url.path} -> {response.status_code} ({ms:.0f}ms){body_note}")
    return response

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten for production
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
