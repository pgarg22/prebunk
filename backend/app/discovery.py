"""Emergent term detection and adaptive keywords. No LLM.

Finds words and phrases spiking in the ingested stream versus a 7-day
baseline, so newsrooms can spot tomorrow's narrative before anyone has
named it. Works on any language with word boundaries (incl. Cyrillic).

ADAPTIVE_KEYWORDS modes: "suggest" (default) surfaces rising terms with a
one-click Monitor button; "auto" additionally promotes the top spiking
terms each run; "off" disables feeding terms into search connectors.
Monitored terms are appended to MONITOR_KEYWORDS for all keyword-driven
connectors. Cost caution: once X is configured, adopted terms are searched
there too, and X charges per post read.
"""
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .config import csv, settings
from .models import EmergentTerm, Signal

MIN_TODAY = 5          # occurrences in 24h before a term can be emergent
MIN_RATIO = 3.0        # vs baseline daily average
TOP_TERMS = 25         # candidates kept per run
AUTO_ADOPT = 3         # terms auto-promoted per run in "auto" mode
ADAPTIVE_MAX = 10      # monitored terms appended to the keyword set

_word_re = re.compile(r"[\w']+", re.UNICODE)


def _tokens(text: str) -> list[str]:
    words = [w.lower() for w in _word_re.findall(text or "")
             if len(w) >= 3 and not w.isdigit()]
    return words + [f"{a} {b}" for a, b in zip(words, words[1:])]


def _count_terms(signals) -> dict:
    counts = defaultdict(int)
    for s in signals:
        for t in set(_tokens(f"{s.title} {s.text or ''}")):  # once per signal
            counts[t] += 1
    return counts


def update_terms(db) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    today_signals = (
        db.query(Signal)
        .filter(Signal.fetched_at >= now - timedelta(hours=24), Signal.is_noise.is_(False))
        .all()
    )
    baseline_signals = (
        db.query(Signal)
        .filter(Signal.fetched_at >= now - timedelta(days=8),
                Signal.fetched_at < now - timedelta(hours=24),
                Signal.is_noise.is_(False))
        .all()
    )
    if len(today_signals) < 10:
        return {"candidates": 0, "note": "not enough signals in the last 24h"}

    today = _count_terms(today_signals)
    baseline = _count_terms(baseline_signals)
    known = {k.lower() for k in csv(settings.monitor_keywords)}

    scored = []
    for term, count in today.items():
        if count < MIN_TODAY or term in known:
            continue
        base_avg = baseline.get(term, 0) / 7
        ratio = count / (base_avg + 0.5)
        if ratio < MIN_RATIO:
            continue
        scored.append((ratio * math.log(1 + count), term, count, base_avg, ratio))
    scored.sort(reverse=True)

    updated = 0
    for _, term, count, base_avg, ratio in scored[:TOP_TERMS]:
        row = db.query(EmergentTerm).filter(EmergentTerm.term == term).first()
        if row is None:
            row = EmergentTerm(term=term, status="new")
            db.add(row)
        if row.status == "dismissed":
            continue  # journalist said no; respect it
        row.today_count = count
        row.baseline_avg = round(base_avg, 2)
        row.ratio = round(ratio, 1)
        row.updated_at = now
        updated += 1
    db.commit()

    adopted = []
    if settings.adaptive_keywords.lower() == "auto":
        fresh = (
            db.query(EmergentTerm)
            .filter(EmergentTerm.status == "new",
                    EmergentTerm.updated_at >= now - timedelta(hours=1))
            .order_by(EmergentTerm.ratio.desc())
            .limit(AUTO_ADOPT)
            .all()
        )
        for row in fresh:
            row.status = "monitored"
            row.auto_adopted = True
            adopted.append(row.term)
        db.commit()

    return {"candidates": updated, "auto_adopted": adopted}


def effective_keywords(db) -> list[str]:
    """Base MONITOR_KEYWORDS plus monitored emergent terms (unless off)."""
    base = csv(settings.monitor_keywords)
    if settings.adaptive_keywords.lower() == "off":
        return base
    monitored = (
        db.query(EmergentTerm)
        .filter(EmergentTerm.status == "monitored")
        .order_by(EmergentTerm.updated_at.desc())
        .limit(ADAPTIVE_MAX)
        .all()
    )
    extra = [m.term for m in monitored if m.term not in base]
    return base + extra
