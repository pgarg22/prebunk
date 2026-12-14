import json
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from . import alerts, analysis, coordination, discovery, predict, retention, stats
from .db import get_db
from .ingest import runner
from .models import Brief, Cluster, EmergentTerm, Event, Feedback, Signal, Watchlist
from .templates import TEMPLATES

router = APIRouter(prefix="/api")


# ---------- schemas ----------

class TipIn(BaseModel):
    title: str
    text: str = ""
    url: str = ""
    author: str = ""


class FeedbackIn(BaseModel):
    still_spreading: bool
    note: str = ""


class StatusIn(BaseModel):
    status: str  # open | prebunked | dismissed


# ---------- serializers ----------

def signal_out(s: Signal) -> dict:
    return {
        "id": s.id, "source": s.source, "title": s.title, "text": s.text,
        "url": s.url, "author": s.author,
        "published_at": s.published_at.isoformat() if s.published_at else None,
        "fetched_at": s.fetched_at.isoformat() if s.fetched_at else None,
        "cluster_id": s.cluster_id,
    }


def cluster_out(c: Cluster, signal_count: int = 0) -> dict:
    return {
        "id": c.id, "title": c.title, "summary": c.summary, "status": c.status,
        "virality": c.virality, "harm": c.harm,
        "technique_alignment": c.technique_alignment, "threat_score": c.threat_score,
        "techniques": json.loads(c.techniques or "[]"), "rationale": c.rationale,
        "coordination_score": c.coordination_score or 0,
        "event_id": c.event_id, "novel": bool(c.novel),
        "coordination_evidence": json.loads(c.coordination_evidence or "[]"),
        "watchlist_id": c.watchlist_id,
        "signal_count": signal_count,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def brief_out(b: Brief) -> dict:
    return {
        "id": b.id, "cluster_id": b.cluster_id, "claim_summary": b.claim_summary,
        "why_false": b.why_false, "counter_facts": json.loads(b.counter_facts or "[]"),
        "editorial_angle": b.editorial_angle, "recommended_format": b.recommended_format,
        "full_markdown": b.full_markdown,
        "created_at": b.created_at.isoformat() if b.created_at else None,
    }


# ---------- endpoints ----------

@router.get("/health")
def health():
    return {"status": "ok"}


@router.post("/ingest/run")
def run_ingest(db: Session = Depends(get_db)):
    return runner.run_all(db)


@router.post("/analyze/run")
def run_analyze(db: Session = Depends(get_db)):
    try:
        result = {"discovery": discovery.update_terms(db)}
        result.update(analysis.run_clustering(db))
        result["auto_tracking"] = analysis.track_prebunked(db)
        result["events"] = analysis.extract_events(db)
        result["forecasts"] = analysis.generate_forecasts(db)
        result["coordination"] = coordination.detect(db)
        result["alerts"] = alerts.check_and_alert(db)
        result["retention"] = retention.rollup_and_purge(db)
        return result
    except Exception as exc:  # surface LLM/config errors to the UI
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/signals")
def list_signals(limit: int = 100, db: Session = Depends(get_db)):
    signals = db.query(Signal).order_by(Signal.fetched_at.desc()).limit(limit).all()
    return [signal_out(s) for s in signals]


@router.post("/tips")
def submit_tip(tip: TipIn, db: Session = Depends(get_db)):
    signal = Signal(
        source="tip", source_id=str(uuid.uuid4()),
        title=tip.title, text=tip.text, url=tip.url, author=tip.author,
    )
    db.add(signal)
    db.commit()
    return signal_out(signal)


@router.get("/clusters")
def list_clusters(status: str = "", db: Session = Depends(get_db)):
    q = db.query(Cluster)
    if status:
        q = q.filter(Cluster.status == status)
    clusters = q.order_by(Cluster.threat_score.desc()).all()
    counts = dict(
        db.query(Signal.cluster_id, func.count(Signal.id))
        .filter(Signal.cluster_id.isnot(None))
        .group_by(Signal.cluster_id)
        .all()
    )
    return [cluster_out(c, counts.get(c.id, 0)) for c in clusters]


@router.get("/clusters/{cluster_id}")
def get_cluster(cluster_id: int, db: Session = Depends(get_db)):
    cluster = db.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    signals = db.query(Signal).filter(Signal.cluster_id == cluster_id).all()
    briefs = db.query(Brief).filter(Brief.cluster_id == cluster_id).order_by(Brief.created_at.desc()).all()
    feedback = db.query(Feedback).filter(Feedback.cluster_id == cluster_id).order_by(Feedback.created_at.desc()).all()
    calib = predict.fit_calibration(db)
    return {
        "cluster": cluster_out(cluster, len(signals)),
        "bayes": predict.bayes_adjust(db, cluster),
        "spread_probability": predict.spread_probability(calib, cluster.threat_score or 0),
        "signals": [signal_out(s) for s in signals],
        "briefs": [brief_out(b) for b in briefs],
        "feedback": [
            {"id": f.id, "still_spreading": f.still_spreading, "note": f.note, "kind": f.kind,
             "created_at": f.created_at.isoformat() if f.created_at else None}
            for f in feedback
        ],
    }


@router.post("/clusters/{cluster_id}/brief")
def create_brief(cluster_id: int, db: Session = Depends(get_db)):
    cluster = db.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    try:
        return brief_out(analysis.generate_brief(db, cluster))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/clusters/{cluster_id}/feedback")
def add_feedback(cluster_id: int, body: FeedbackIn, db: Session = Depends(get_db)):
    if not db.get(Cluster, cluster_id):
        raise HTTPException(status_code=404, detail="Cluster not found")
    fb = Feedback(cluster_id=cluster_id, still_spreading=body.still_spreading, note=body.note)
    db.add(fb)
    db.commit()
    return {"ok": True}


@router.post("/clusters/{cluster_id}/status")
def set_status(cluster_id: int, body: StatusIn, db: Session = Depends(get_db)):
    cluster = db.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    if body.status not in ("open", "prebunked", "dismissed"):
        raise HTTPException(status_code=400, detail="Invalid status")
    cluster.status = body.status
    if body.status == "prebunked" and cluster.prebunked_at is None:
        from .models import utcnow
        cluster.prebunked_at = utcnow()
    db.commit()
    return cluster_out(cluster)


@router.get("/templates")
def list_templates():
    return TEMPLATES


# ---------- watchlist ----------

class WatchlistIn(BaseModel):
    title: str
    keywords: list[str]
    notes: str = ""


def watchlist_out(w: Watchlist) -> dict:
    return {"id": w.id, "title": w.title, "notes": w.notes,
            "keywords": json.loads(w.keywords or "[]"),
            "created_at": w.created_at.isoformat() if w.created_at else None}


@router.get("/watchlist")
def list_watchlist(db: Session = Depends(get_db)):
    return [watchlist_out(w) for w in db.query(Watchlist).order_by(Watchlist.created_at.desc()).all()]


@router.post("/watchlist")
def create_watchlist(body: WatchlistIn, db: Session = Depends(get_db)):
    if not body.keywords:
        raise HTTPException(status_code=400, detail="At least one keyword is required")
    w = Watchlist(title=body.title, notes=body.notes,
                  keywords=json.dumps(body.keywords, ensure_ascii=False))
    db.add(w)
    db.commit()
    return watchlist_out(w)


@router.delete("/watchlist/{watchlist_id}")
def delete_watchlist(watchlist_id: int, db: Session = Depends(get_db)):
    w = db.get(Watchlist, watchlist_id)
    if not w:
        raise HTTPException(status_code=404, detail="Watchlist entry not found")
    db.delete(w)
    db.commit()
    return {"ok": True}


@router.post("/clusters/{cluster_id}/watchlist")
def cluster_to_watchlist(cluster_id: int, db: Session = Depends(get_db)):
    """One-click: turn a cluster's playbook into a watchlist entry.
    Keywords are distinctive words from the title; edit by delete + re-add."""
    cluster = db.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    stop = {"the", "a", "an", "of", "in", "on", "for", "and", "or", "to", "is",
            "are", "about", "with", "that", "this", "narrative", "claims", "claim"}
    words = [w.strip(".,:;!?\"'()").lower() for w in cluster.title.split()]
    keywords = [w for w in words if len(w) > 3 and w not in stop][:6]
    if not keywords:
        raise HTTPException(status_code=400, detail="Could not derive keywords from cluster title")
    w = Watchlist(title=cluster.title, notes=cluster.summary,
                  keywords=json.dumps(keywords, ensure_ascii=False))
    db.add(w)
    db.commit()
    return watchlist_out(w)


# ---------- events + actors ----------

@router.get("/events")
def list_events(db: Session = Depends(get_db)):
    events = db.query(Event).filter(Event.dismissed.is_(False)).order_by(Event.date).all()
    return [{"id": e.id, "title": e.title, "date": e.date, "event_type": e.event_type,
             "why_risky": e.why_risky, "confirmed": e.confirmed} for e in events]


@router.post("/events/{event_id}/dismiss")
def dismiss_event(event_id: int, db: Session = Depends(get_db)):
    e = db.get(Event, event_id)
    if not e:
        raise HTTPException(status_code=404, detail="Event not found")
    e.dismissed = True
    db.commit()
    return {"ok": True}


@router.post("/events/{event_id}/confirm")
def confirm_event(event_id: int, db: Session = Depends(get_db)):
    e = db.get(Event, event_id)
    if not e:
        raise HTTPException(status_code=404, detail="Event not found")
    e.confirmed = True
    db.commit()
    return {"ok": True}


@router.get("/actors")
def list_actors(db: Session = Depends(get_db)):
    """Cross-narrative actor view: which accounts and channels keep appearing.
    Statistical, no LLM. Actors in many narratives are amplification leads."""
    rows = (
        db.query(Signal.source, Signal.author,
                 func.count(Signal.id), func.count(func.distinct(Signal.cluster_id)))
        .filter(Signal.author != "", Signal.cluster_id.isnot(None))
        .group_by(Signal.source, Signal.author)
        .all()
    )
    rows = sorted(rows, key=lambda x: (-x[3], -x[2]))[:50]
    out = []
    for source, author, signal_count, cluster_count in rows:
        titles = (
            db.query(Cluster.title)
            .join(Signal, Signal.cluster_id == Cluster.id)
            .filter(Signal.source == source, Signal.author == author)
            .distinct()
            .limit(3)
            .all()
        )
        timestamps = [
            (s.published_at or s.fetched_at) for s in
            db.query(Signal).filter(Signal.source == source, Signal.author == author).all()
        ]
        out.append({"source": source, "author": author, "signals": signal_count,
                    "narratives": cluster_count, "sample_narratives": [t[0] for t in titles],
                    "indicators": stats.actor_indicators(timestamps)})
    return out


@router.get("/actors/network")
def actors_network(db: Session = Depends(get_db)):
    return stats.actor_network(db)


@router.get("/clusters/{cluster_id}/timeseries")
def cluster_timeseries(cluster_id: int, db: Session = Depends(get_db)):
    if not db.get(Cluster, cluster_id):
        raise HTTPException(status_code=404, detail="Cluster not found")
    return {**stats.cluster_timeseries(db, cluster_id),
            "growth": stats.growth_analysis(db, cluster_id),
            "hawkes": predict.hawkes_branching(db, cluster_id)}


@router.get("/clusters/{cluster_id}/propagation")
def cluster_propagation(cluster_id: int, db: Session = Depends(get_db)):
    if not db.get(Cluster, cluster_id):
        raise HTTPException(status_code=404, detail="Cluster not found")
    return stats.propagation(db, cluster_id)


# ---------- pilot metrics (Concept Note section 7) ----------

@router.get("/metrics")
def pilot_metrics(db: Session = Depends(get_db)):
    clusters = db.query(Cluster).all()
    by_status = {}
    for c in clusters:
        by_status[c.status] = by_status.get(c.status, 0) + 1

    def hours(delta):
        return round(delta.total_seconds() / 3600, 1)

    # detection -> first brief
    brief_lags = []
    for c in clusters:
        first = (db.query(Brief).filter(Brief.cluster_id == c.id)
                 .order_by(Brief.created_at).first())
        if first and c.created_at:
            brief_lags.append(hours(first.created_at - c.created_at))
    # detection -> published prebunk
    prebunk_lags = [hours(c.prebunked_at - c.created_at)
                    for c in clusters if c.prebunked_at and c.created_at]

    # outcomes: latest auto-tracking verdict per prebunked cluster
    contained, spreading = 0, 0
    for c in clusters:
        if c.status != "prebunked":
            continue
        latest = (db.query(Feedback)
                  .filter(Feedback.cluster_id == c.id, Feedback.kind == "auto")
                  .order_by(Feedback.created_at.desc()).first())
        if latest is None:
            continue
        if latest.still_spreading:
            spreading += 1
        else:
            contained += 1

    forecasts_made = len([c for c in clusters if c.event_id is not None])
    forecasts_open = len([c for c in clusters if c.event_id is not None and c.status == "forecast"])

    signals_by_source = dict(
        db.query(Signal.source, func.count(Signal.id)).group_by(Signal.source).all()
    )

    return {
        "narratives_total": len(clusters),
        "narratives_by_status": by_status,
        "avg_hours_detection_to_brief": round(sum(brief_lags) / len(brief_lags), 1) if brief_lags else None,
        "avg_hours_detection_to_prebunk": round(sum(prebunk_lags) / len(prebunk_lags), 1) if prebunk_lags else None,
        "prebunk_outcomes": {"contained": contained, "still_spreading": spreading},
        "forecasts": {"created": forecasts_made, "materialized": forecasts_made - forecasts_open,
                      "still_pending": forecasts_open},
        "signals_by_source": signals_by_source,
        "signals_total": sum(signals_by_source.values()),
        "calibration": stats.calibration_stats(db),
        "decay": stats.decay_stats(db),
        "score_calibration": {k: v for k, v in predict.fit_calibration(db).items()
                              if k in ("active", "n_outcomes", "n_spreading", "note")},
        "survival": predict.survival_analysis(db),
    }


# ---------- discovery: emergent terms ----------

@router.get("/discovery/terms")
def list_terms(db: Session = Depends(get_db)):
    terms = (
        db.query(EmergentTerm)
        .filter(EmergentTerm.status.in_(("new", "monitored")))
        .order_by(EmergentTerm.status.desc(), EmergentTerm.updated_at.desc(), EmergentTerm.ratio.desc())
        .limit(50)
        .all()
    )
    return [{"id": t.id, "term": t.term, "today_count": t.today_count,
             "baseline_avg": t.baseline_avg, "ratio": t.ratio, "status": t.status,
             "auto_adopted": t.auto_adopted,
             "updated_at": t.updated_at.isoformat() if t.updated_at else None} for t in terms]


@router.post("/discovery/terms/{term_id}/monitor")
def monitor_term(term_id: int, db: Session = Depends(get_db)):
    t = db.get(EmergentTerm, term_id)
    if not t:
        raise HTTPException(status_code=404, detail="Term not found")
    t.status = "monitored"
    db.commit()
    return {"ok": True}


@router.post("/discovery/terms/{term_id}/dismiss")
def dismiss_term(term_id: int, db: Session = Depends(get_db)):
    t = db.get(EmergentTerm, term_id)
    if not t:
        raise HTTPException(status_code=404, detail="Term not found")
    t.status = "dismissed"
    db.commit()
    return {"ok": True}


# ---------- client-side activity logging ----------

class LogIn(BaseModel):
    message: str


@router.post("/log")
def client_log(body: LogIn):
    import logging
    logging.getLogger("prebunk.activity").info(f"UI | {body.message[:500]}")
    return {"ok": True}
