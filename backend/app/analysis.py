"""Narrative clustering, threat scoring, and prebunk brief generation."""
import json
from datetime import datetime, timedelta, timezone

from . import alerts, embeddings, grounding
from .config import settings
from .llm import complete_json
from .models import Brief, Cluster, Event, Feedback, Signal, Watchlist
from .templates import TEMPLATES

ANALYST_SYSTEM = (
    "You are an OSINT analyst supporting journalists who prebunk disinformation in fragile "
    "information environments. Be precise and conservative: do not label ordinary news or opinion "
    "as disinformation. Respond ONLY with valid JSON, no markdown fences, no commentary."
)

SCORE_WEIGHTS = {"virality": 0.4, "harm": 0.4, "technique_alignment": 0.2}


CALIBRATION_EXAMPLES = 8


def _calibration(db) -> str:
    """Track record injected into scoring prompts: past scores vs measured
    outcomes. Empty string until the pilot produces outcome data, so the
    tool learns gradually from day one without behaving differently at zero."""
    clusters = (
        db.query(Cluster)
        .filter(Cluster.prebunked_at.isnot(None))
        .order_by(Cluster.prebunked_at.desc())
        .limit(30)
        .all()
    )
    contained, spreading = [], []
    for c in clusters:
        latest = (
            db.query(Feedback)
            .filter(Feedback.cluster_id == c.id, Feedback.kind == "auto")
            .order_by(Feedback.created_at.desc())
            .first()
        )
        if latest is None:
            continue
        item = {
            "title": c.title[:120],
            "scored": {"virality": c.virality, "harm": c.harm,
                       "technique": c.technique_alignment, "threat": c.threat_score},
            "outcome": "still_spreading" if latest.still_spreading else "contained",
            "measurement": (latest.note or "")[:200],
        }
        (spreading if latest.still_spreading else contained).append(item)
    half = CALIBRATION_EXAMPLES // 2
    picked = (spreading[:half] + contained[:half])[:CALIBRATION_EXAMPLES]
    if not picked:
        return ""
    return (
        "\n\nCalibration data: narratives this desk previously scored, with measured "
        "real-world outcomes after prebunking:\n"
        + json.dumps(picked, ensure_ascii=False)
        + "\nUse this track record to calibrate: if similar narratives were contained despite "
        "high scores, lower your virality estimate; if low-scored narratives kept spreading, "
        "raise it. Reason from the pattern; never copy scores."
    )


def _forecast_track_record(db) -> str:
    """Past forecast outcomes injected into the forecasting prompt."""
    fc = db.query(Cluster).filter(Cluster.event_id.isnot(None)).all()
    if not fc:
        return ""
    materialized = [c for c in fc if c.status in ("open", "prebunked")]
    wrong = [c for c in fc if c.status == "dismissed"]
    pending = [c for c in fc if c.status == "forecast"]
    record = {
        "forecasts_total": len(fc),
        "materialized": len(materialized),
        "dismissed_as_wrong": len(wrong),
        "still_pending": len(pending),
        "examples_materialized": [c.title[:100] for c in materialized[:3]],
        "examples_dismissed": [c.title[:100] for c in wrong[:3]],
    }
    return (
        "\n\nYour forecasting track record on this desk so far:\n"
        + json.dumps(record, ensure_ascii=False)
        + "\nCalibrate: favor the kinds of narratives that materialized, avoid patterns "
        "similar to dismissed forecasts, and prefer precision over volume."
    )


def _lang() -> str:
    if not settings.programme_language:
        return ""
    return (f"\n\nIMPORTANT: Write ALL output values (titles, summaries, rationales, "
            f"briefs, counter-facts) in {settings.programme_language}. "
            "Input signals may be in any language.")

# semantic matching thresholds; conservative defaults, tune with pilot data
WATCHLIST_SIM = 0.5     # signal vs watchlist playbook
RECURRENCE_SIM = 0.75   # new narrative vs a past (dismissed/prebunked) cluster
NOVELTY_SIM = 0.35      # below this vs ALL history = genuinely novel narrative
NOVELTY_MIN_HISTORY = 5 # clusters with embeddings needed before novelty is judged
EVENT_CAP = 5           # max new events extracted per run
FORECASTS_PER_EVENT = 2


def _signal_vec(db, s: Signal, cache: dict):
    if s.id in cache:
        return cache[s.id]
    if s.embedding:
        vec = json.loads(s.embedding)
    else:
        got = embeddings.embed([f"{s.title} {(s.text or '')[:400]}"])
        vec = got[0] if got else None
        if vec is not None:
            s.embedding = json.dumps(vec)
    cache[s.id] = vec
    return vec


def apply_watchlist(db) -> dict:
    """Match unclustered signals against watchlist playbooks: keyword match
    always, plus semantic (embedding) match when a provider is configured.
    Runs before LLM clustering so predicted recurrences are caught first."""
    entries = db.query(Watchlist).all()
    if not entries:
        return {"matched": 0, "touched": set()}
    signals = (
        db.query(Signal)
        .filter(Signal.cluster_id.is_(None), Signal.is_noise.is_(False))
        .all()
    )
    semantic = embeddings.available()
    vec_cache: dict = {}
    matched, touched = 0, set()

    def attach(entry, s, cluster):
        nonlocal matched
        if cluster is None:
            cluster = Cluster(
                title=f"Watchlist match: {entry.title}",
                summary=entry.notes or "Recurring playbook from the watchlist.",
                watchlist_id=entry.id,
            )
            db.add(cluster)
            db.flush()
        s.cluster_id = cluster.id
        matched += 1
        touched.add(cluster.id)
        return cluster

    for entry in entries:
        keywords = [k.lower() for k in json.loads(entry.keywords or "[]") if k.strip()]
        cluster = (
            db.query(Cluster)
            .filter(Cluster.watchlist_id == entry.id, Cluster.status.in_(("open", "prebunked")))
            .first()
        )
        entry_vec = None
        if semantic:
            if entry.embedding:
                entry_vec = json.loads(entry.embedding)
            else:
                got = embeddings.embed([f"{entry.title}. {entry.notes} {' '.join(keywords)}"])
                if got:
                    entry_vec = got[0]
                    entry.embedding = json.dumps(entry_vec)
        for s in signals:
            if s.cluster_id is not None:
                continue
            haystack = f"{s.title} {s.text or ''}".lower()
            hit = keywords and any(k in haystack for k in keywords)
            if not hit and entry_vec is not None:
                svec = _signal_vec(db, s, vec_cache)
                hit = svec is not None and embeddings.cosine(entry_vec, svec) >= WATCHLIST_SIM
            if hit:
                cluster = attach(entry, s, cluster)
    db.commit()
    return {"matched": matched, "touched": touched}


def find_recurrence(db, title: str, summary: str):
    """Narrative memory: is this 'new' narrative a past cluster returning,
    and how similar is it to ANYTHING previously seen? Returns
    (recurrent_match_or_None, vec_or_None, max_similarity_or_None)."""
    if not embeddings.available():
        return None, None, None
    got = embeddings.embed([f"{title}. {summary}"])
    if not got:
        return None, None, None
    vec = got[0]
    best, best_sim = None, 0.0
    max_any, n_history = 0.0, 0
    for c in db.query(Cluster).filter(Cluster.embedding.isnot(None)).all():
        sim = embeddings.cosine(vec, json.loads(c.embedding))
        n_history += 1
        max_any = max(max_any, sim)
        if c.status in ("dismissed", "prebunked") and sim > best_sim:
            best, best_sim = c, sim
    if best is not None and best_sim >= RECURRENCE_SIM:
        return best, vec, max_any
    return None, vec, (max_any if n_history >= NOVELTY_MIN_HISTORY else None)


def run_clustering(db) -> dict:
    """Assign unclustered signals to existing or new narrative clusters, then re-score."""
    wl = apply_watchlist(db)
    signals = (
        db.query(Signal)
        .filter(Signal.cluster_id.is_(None), Signal.is_noise.is_(False))
        .order_by(Signal.fetched_at.desc())
        .limit(40)
        .all()
    )
    if not signals and not wl["touched"]:
        return {"processed": 0, "new_clusters": 0, "noise": 0, "watchlist_matched": 0}

    open_clusters = db.query(Cluster).filter(Cluster.status.in_(("open", "prebunked", "forecast"))).all()
    prompt = (
        "Existing open narrative clusters:\n"
        + json.dumps([{"id": c.id, "title": c.title, "summary": c.summary} for c in open_clusters], ensure_ascii=False)
        + "\n\nNew signals to triage:\n"
        + json.dumps(
            [{"id": s.id, "source": s.source, "title": s.title[:200], "text": (s.text or "")[:400]} for s in signals],
            ensure_ascii=False,
        )
        + "\n\nGroup the signals into disinformation narrative clusters. Rules:\n"
        "- A cluster is a coherent false or misleading narrative, not a general topic.\n"
        "- Reuse an existing cluster_id when the signal advances that same narrative.\n"
        "- Create a new cluster only for a distinct emerging narrative (give title + 1-2 sentence summary).\n"
        "- Put signals that are ordinary news, satire, or clearly not disinformation-relevant into noise_signal_ids.\n"
        'Return JSON: {"assignments": [{"cluster_id": <int or null>, '
        '"new_cluster": {"title": "...", "summary": "..."} or null, "signal_ids": [<int>, ...]}], '
        '"noise_signal_ids": [<int>, ...]}' + _lang()
    )
    result = complete_json(prompt, system=ANALYST_SYSTEM, max_tokens=3000) if signals else {}

    by_id = {s.id: s for s in signals}
    new_clusters = 0
    recurred = 0
    novel_ids: list = []
    touched: set[int] = set()

    for sid in result.get("noise_signal_ids", []):
        if sid in by_id:
            by_id[sid].is_noise = True

    for a in result.get("assignments", []):
        cluster = None
        if a.get("cluster_id"):
            cluster = db.get(Cluster, a["cluster_id"])
        if cluster is None and a.get("new_cluster"):
            nc = a["new_cluster"]
            title, summary = nc.get("title", "Untitled narrative"), nc.get("summary", "")
            past, vec, max_sim = find_recurrence(db, title, summary)
            if past is not None:
                cluster = past
                cluster.status = "open"
                if "[Recurring narrative" not in (cluster.rationale or ""):
                    cluster.rationale = (cluster.rationale or "") + " [Recurring narrative: previously seen and now returning.]"
                recurred += 1
            else:
                is_novel = max_sim is not None and max_sim < NOVELTY_SIM
                cluster = Cluster(title=title, summary=summary, novel=is_novel,
                                  embedding=json.dumps(vec) if vec else None)
                if is_novel:
                    cluster.rationale = "[Novel narrative: unlike anything previously seen on this desk.]"
                    novel_ids.append(cluster)
                db.add(cluster)
                db.flush()
                new_clusters += 1
        if cluster is None:
            continue
        for sid in a.get("signal_ids", []):
            if sid in by_id:
                by_id[sid].cluster_id = cluster.id
        touched.add(cluster.id)

    db.commit()

    touched |= wl["touched"]

    # a forecast that attracts real signals has materialized: promote and alert
    promoted = []
    for cid in touched:
        c = db.get(Cluster, cid)
        if c.status == "forecast":
            c.status = "open"
            promoted.append(cid)
    db.commit()

    for cid in touched:
        score_cluster(db, db.get(Cluster, cid))
    for cid in promoted:
        c = db.get(Cluster, cid)
        alerts._send("FORECAST MATERIALIZED\n" + alerts.format_alert(c))
    for c in novel_ids:
        alerts._send("NOVEL NARRATIVE\n" + alerts.format_alert(c))

    return {
        "processed": len(signals),
        "new_clusters": new_clusters,
        "noise": len(result.get("noise_signal_ids", [])),
        "watchlist_matched": wl["matched"],
        "recurring_narratives": recurred,
        "novel_narratives": len(novel_ids),
        "forecasts_materialized": promoted,
        "scored_clusters": sorted(touched),
    }


def score_cluster(db, cluster: Cluster) -> Cluster:
    signals = db.query(Signal).filter(Signal.cluster_id == cluster.id).limit(15).all()
    prompt = (
        f"Narrative cluster: {cluster.title}\nSummary: {cluster.summary}\n\nSignals:\n"
        + json.dumps(
            [{"source": s.source, "title": s.title[:200], "text": (s.text or "")[:300]} for s in signals],
            ensure_ascii=False,
        )
        + "\n\nScore this narrative for a newsroom triage board. Each score is 0-10:\n"
        "- virality: how fast is it likely to spread given sources and framing\n"
        "- harm: real-world damage if widely believed\n"
        "- technique_alignment: how strongly it matches known manipulation techniques "
        "(e.g. fake experts, decontextualised media, emotional exploitation, conspiracy framing)\n"
        'Return JSON: {"virality": n, "harm": n, "technique_alignment": n, '
        '"techniques": ["..."], "rationale": "2-3 sentences"}' + _calibration(db) + _lang()
    )
    result = complete_json(prompt, system=ANALYST_SYSTEM)
    cluster.virality = float(result.get("virality", 0))
    cluster.harm = float(result.get("harm", 0))
    cluster.technique_alignment = float(result.get("technique_alignment", 0))
    cluster.threat_score = round(
        sum(getattr(cluster, k) * w for k, w in SCORE_WEIGHTS.items()), 1
    )
    cluster.techniques = json.dumps(result.get("techniques", []), ensure_ascii=False)
    cluster.rationale = result.get("rationale", "")
    cluster.updated_at = datetime.now(timezone.utc)
    db.commit()
    return cluster


def generate_brief(db, cluster: Cluster) -> Brief:
    signals = db.query(Signal).filter(Signal.cluster_id == cluster.id).limit(15).all()
    evidence = grounding.gather(cluster, signals)
    prompt = (
        f"Narrative cluster: {cluster.title}\nSummary: {cluster.summary}\n"
        f"Detected manipulation techniques: {cluster.techniques}\n\nSignals:\n"
        + json.dumps(
            [{"source": s.source, "title": s.title[:200], "text": (s.text or "")[:300], "url": s.url}
             for s in signals],
            ensure_ascii=False,
        )
        + "\n\nAvailable editorial formats:\n"
        + json.dumps([{"id": t["id"], "name": t["name"], "description": t["description"]} for t in TEMPLATES],
                     ensure_ascii=False)
        + "\n\nRetrieved evidence (fact-checks and source pages):\n"
        + json.dumps(evidence, ensure_ascii=False)
        + "\n\nWrite a prebunk editorial brief for journalists. Rules:\n"
        "- Ground every counter-fact in the retrieved evidence or the signals above; "
        "set source_url to the supporting URL.\n"
        "- If a needed counter-fact has no supporting source, prefix it with NEEDS VERIFICATION "
        "and leave source_url empty.\n"
        "- Only assert falsity where the evidence supports it.\n"
        'Return JSON: {"claim_summary": "...", "why_false_or_misleading": "...", '
        '"counter_facts": [{"fact": "...", "source_url": ""}], "editorial_angle": "...", '
        '"recommended_format": "<one template id>", "draft_outline": "markdown outline of the piece"}'
        + _lang()
    )
    result = complete_json(prompt, system=ANALYST_SYSTEM, max_tokens=3000)

    fmt_id = result.get("recommended_format", "")
    fmt = next((t for t in TEMPLATES if t["id"] == fmt_id), None)
    counter_facts = []
    for cf in result.get("counter_facts", []):
        if isinstance(cf, dict):
            counter_facts.append({"fact": cf.get("fact", ""), "source_url": cf.get("source_url", "")})
        else:
            counter_facts.append({"fact": str(cf), "source_url": ""})

    md_lines = [
        f"# Prebunk brief: {cluster.title}",
        "",
        f"**Threat score:** {cluster.threat_score}/10 (virality {cluster.virality}, harm {cluster.harm}, technique {cluster.technique_alignment})",
        "",
        "## Claim summary",
        result.get("claim_summary", ""),
        "",
        "## Why it is false or misleading",
        result.get("why_false_or_misleading", ""),
        "",
        "## Key counter-facts",
        *[f"- {c['fact']}" + (f" (source: {c['source_url']})" if c["source_url"] else "")
          for c in counter_facts],
        "",
        "## Evidence retrieved",
        *[f"- Fact-check by {f['publisher']}: {f['rating']} - {f['url']}"
          for f in evidence["factchecks"]],
        *[f"- Source page: {p['url']}" for p in evidence["pages"]],
        "",
        "## Suggested editorial angle",
        result.get("editorial_angle", ""),
        "",
        f"## Recommended format: {fmt['name'] if fmt else fmt_id}",
        *([f"- {step}" for step in fmt["structure"]] if fmt else []),
        "",
        "## Draft outline",
        result.get("draft_outline", ""),
        "",
        "---",
        "*Machine-generated brief. Verify every counter-fact before publication.*",
    ]

    brief = Brief(
        cluster_id=cluster.id,
        claim_summary=result.get("claim_summary", ""),
        why_false=result.get("why_false_or_misleading", ""),
        counter_facts=json.dumps(counter_facts, ensure_ascii=False),
        editorial_angle=result.get("editorial_angle", ""),
        recommended_format=fmt_id,
        full_markdown="\n".join(md_lines),
    )
    db.add(brief)
    db.commit()
    return brief


# ---- automated post-publication tracking ----
# Compares signal volume per day before vs after a prebunk was published.
# Measured only across the sources this tool monitors, using fetch time,
# so it is a proxy for spread and needs regular ingestion to be meaningful.
PRE_WINDOW_DAYS = 7        # baseline window before the prebunk
POST_WINDOW_DAYS = 7       # observation window after the prebunk
SPREAD_RATIO = 0.5         # post rate >= 50% of baseline counts as still spreading
AUTO_FEEDBACK_MIN_HOURS = 24  # at most one auto entry per cluster per day


def track_prebunked(db) -> list[dict]:
    now = datetime.now(timezone.utc).replace(tzinfo=None)  # SQLite stores naive UTC
    results = []
    clusters = (
        db.query(Cluster)
        .filter(Cluster.status == "prebunked", Cluster.prebunked_at.isnot(None))
        .all()
    )
    for c in clusters:
        last_auto = (
            db.query(Feedback)
            .filter(Feedback.cluster_id == c.id, Feedback.kind == "auto")
            .order_by(Feedback.created_at.desc())
            .first()
        )
        if last_auto and last_auto.created_at and now - last_auto.created_at < timedelta(hours=AUTO_FEEDBACK_MIN_HOURS):
            continue

        pb = c.prebunked_at
        pre_start = pb - timedelta(days=PRE_WINDOW_DAYS)
        post_end = min(now, pb + timedelta(days=POST_WINDOW_DAYS))
        post_days = max((post_end - pb).total_seconds() / 86400, 1 / 24)

        pre_count = (
            db.query(Signal)
            .filter(Signal.cluster_id == c.id, Signal.fetched_at >= pre_start, Signal.fetched_at < pb)
            .count()
        )
        post_count = (
            db.query(Signal)
            .filter(Signal.cluster_id == c.id, Signal.fetched_at >= pb, Signal.fetched_at <= post_end)
            .count()
        )
        pre_rate = pre_count / PRE_WINDOW_DAYS
        post_rate = post_count / post_days
        still = post_count > 0 and (pre_rate == 0 or post_rate >= SPREAD_RATIO * pre_rate)
        note = (
            f"Auto-tracked: {pre_count} signals in the {PRE_WINDOW_DAYS} days before the prebunk "
            f"({pre_rate:.1f}/day) vs {post_count} in the {post_days:.1f} days after ({post_rate:.1f}/day)."
        )
        db.add(Feedback(cluster_id=c.id, still_spreading=still, note=note, kind="auto"))
        results.append({"cluster_id": c.id, "still_spreading": still,
                        "pre_signals": pre_count, "post_signals": post_count})
    db.commit()
    return results


# ---- event-driven forecasting ----

def extract_events(db) -> dict:
    """Scan recent news signals for upcoming dated events likely to attract
    disinformation. Gated by the FORECASTING setting."""
    if settings.forecasting.lower() == "off":
        return {"new_events": 0, "skipped": "forecasting is off"}
    news = (
        db.query(Signal)
        .filter(Signal.source.in_(("rss", "gtrends", "tip")))
        .order_by(Signal.fetched_at.desc())
        .limit(60)
        .all()
    )
    if not news:
        return {"new_events": 0}
    existing = db.query(Event).filter(Event.dismissed.is_(False)).all()
    today = datetime.now(timezone.utc).date().isoformat()
    prompt = (
        f"Today is {today}. Known upcoming events already tracked:\n"
        + json.dumps([{"title": e.title, "date": e.date} for e in existing], ensure_ascii=False)
        + "\n\nRecent news signals:\n"
        + json.dumps([{"title": s.title[:200], "text": (s.text or "")[:300]} for s in news], ensure_ascii=False)
        + f"\n\nExtract up to {EVENT_CAP} UPCOMING events (date after today) mentioned in these signals "
        "that are likely to attract disinformation: elections, court rulings, referendums, "
        "health campaigns, commemorations, policy or price changes. Only events actually "
        "mentioned in the signals, with dates stated or clearly inferable. Skip events already tracked.\n"
        'Return JSON: {"events": [{"title": "...", "date": "YYYY-MM-DD", '
        '"event_type": "...", "why_risky": "1 sentence"}]}' + _lang()
    )
    result = complete_json(prompt, system=ANALYST_SYSTEM)
    added = 0
    known = {e.title.lower() for e in existing}
    for ev in result.get("events", [])[:EVENT_CAP]:
        title = ev.get("title", "").strip()
        date = ev.get("date", "")
        if not title or title.lower() in known or not date or date <= today:
            continue
        db.add(Event(title=title, date=date, event_type=ev.get("event_type", ""),
                     why_risky=ev.get("why_risky", "")))
        known.add(title.lower())
        added += 1
    db.commit()
    return {"new_events": added}


def generate_forecasts(db) -> dict:
    """For each new event, predict the most likely disinformation narratives
    and store them as 'forecast' clusters, ready for preemptive briefs."""
    mode = settings.forecasting.lower()
    if mode == "off":
        return {"forecast_clusters": 0, "skipped": "forecasting is off"}
    today = datetime.now(timezone.utc).date().isoformat()
    q = db.query(Event).filter(Event.dismissed.is_(False), Event.date >= today)
    if mode == "confirm":
        q = q.filter(Event.confirmed.is_(True))
    events = q.all()
    created = 0
    for e in events:
        if db.query(Cluster).filter(Cluster.event_id == e.id).count() > 0:
            continue  # already forecast
        prompt = (
            f"Upcoming event: {e.title} on {e.date} ({e.event_type}). Risk: {e.why_risky}\n\n"
            f"Predict the {FORECASTS_PER_EVENT} most likely disinformation narratives that will "
            "emerge around this event, based on known recurring manipulation playbooks. "
            "Be specific about the claim, not just the topic. For each, estimate 0-10 scores.\n"
            'Return JSON: {"forecasts": [{"title": "...", "summary": "2 sentences", '
            '"virality": n, "harm": n, "technique_alignment": n, "techniques": ["..."]}]}'
            + _forecast_track_record(db) + _lang()
        )
        result = complete_json(prompt, system=ANALYST_SYSTEM)
        for f in result.get("forecasts", [])[:FORECASTS_PER_EVENT]:
            title, summary = f.get("title", "Untitled forecast"), f.get("summary", "")
            got = embeddings.embed([f"{title}. {summary}"]) if embeddings.available() else None
            c = Cluster(
                title=title, summary=summary, status="forecast", event_id=e.id,
                virality=float(f.get("virality", 0)), harm=float(f.get("harm", 0)),
                technique_alignment=float(f.get("technique_alignment", 0)),
                techniques=json.dumps(f.get("techniques", []), ensure_ascii=False),
                rationale=f"Forecast for upcoming event: {e.title} on {e.date}. Not yet observed.",
                embedding=json.dumps(got[0]) if got else None,
            )
            c.threat_score = round(sum(getattr(c, k) * w for k, w in SCORE_WEIGHTS.items()), 1)
            db.add(c)
            created += 1
    db.commit()
    return {"forecast_clusters": created}
