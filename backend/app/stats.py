"""Statistical analysis helpers. No LLM anywhere in this module.

Caveats stated once here: bot-likeness and co-occurrence depend entirely on
author metadata, which RSS barely provides; odd-hours share uses UTC, so
interpret against the audience timezone; all indicators are leads, not proof.
"""
import math
from itertools import combinations
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .models import Cluster, DailyRollup, Feedback, Signal

BOT_MIN_POSTS = 5        # minimum posts before interval regularity is judged
BOT_CV_THRESHOLD = 0.3   # coefficient of variation below this = suspiciously regular
NETWORK_MIN_SHARED = 2   # narratives two actors must share to appear in the network


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def cluster_timeseries(db, cluster_id: int, days: int = 14) -> dict:
    """Daily signal counts for a cluster (live signals plus anonymous
    rollups), with velocity and prebunk marker."""
    counts, day0 = _daily_counts(db, cluster_id, days)
    series = [{"date": (day0 + timedelta(days=i)).isoformat(),
               "count": counts[i]} for i in range(days)]
    cluster = db.get(Cluster, cluster_id)
    return {
        "series": series,
        "velocity_per_day": series[-1]["count"] - series[-2]["count"] if days >= 2 else 0,
        "prebunked_on": cluster.prebunked_at.date().isoformat() if cluster and cluster.prebunked_at else None,
    }


def actor_indicators(timestamps: list) -> dict:
    """Bot-likeness statistics from one actor's posting timestamps."""
    ts = sorted(t for t in timestamps if t)
    n = len(ts)
    out = {"posts": n, "posts_per_day": None, "interval_cv": None,
           "odd_hours_share": None, "bot_like": False}
    if n == 0:
        return out
    out["odd_hours_share"] = round(sum(1 for t in ts if t.hour < 5) / n, 2)
    if n >= 2:
        span_days = max((ts[-1] - ts[0]).total_seconds() / 86400, 1 / 24)
        out["posts_per_day"] = round(n / span_days, 1)
        intervals = [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
        mean = sum(intervals) / len(intervals)
        if mean > 0 and n >= BOT_MIN_POSTS:
            variance = sum((x - mean) ** 2 for x in intervals) / len(intervals)
            cv = math.sqrt(variance) / mean
            out["interval_cv"] = round(cv, 2)
            out["bot_like"] = cv < BOT_CV_THRESHOLD
    return out


def actor_network(db, min_shared: int = NETWORK_MIN_SHARED, limit: int = 30) -> list[dict]:
    """Pairs of actors repeatedly appearing in the same narratives."""
    rows = (
        db.query(Signal.source, Signal.author, Signal.cluster_id)
        .filter(Signal.author != "", Signal.cluster_id.isnot(None))
        .distinct()
        .all()
    )
    by_cluster = defaultdict(set)
    for source, author, cid in rows:
        by_cluster[cid].add(f"{author} ({source})")
    pair_counts = defaultdict(int)
    for actors in by_cluster.values():
        ordered = sorted(actors)
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                pair_counts[(ordered[i], ordered[j])] += 1
    pairs = [{"actors": list(p), "shared_narratives": c}
             for p, c in pair_counts.items() if c >= min_shared]
    return sorted(pairs, key=lambda x: -x["shared_narratives"])[:limit]


def calibration_stats(db) -> dict:
    """How well threat scores predicted measured outcomes."""
    contained, spreading = [], []
    for c in db.query(Cluster).filter(Cluster.prebunked_at.isnot(None)).all():
        latest = (
            db.query(Feedback)
            .filter(Feedback.cluster_id == c.id, Feedback.kind == "auto")
            .order_by(Feedback.created_at.desc())
            .first()
        )
        if latest is None:
            continue
        (spreading if latest.still_spreading else contained).append(c.threat_score or 0)

    def avg(v):
        return round(sum(v) / len(v), 1) if v else None

    both = bool(contained and spreading)
    return {
        "avg_score_contained": avg(contained),
        "avg_score_still_spreading": avg(spreading),
        "n_contained": len(contained),
        "n_still_spreading": len(spreading),
        # good calibration: narratives that kept spreading had scored higher
        "well_calibrated": (avg(spreading) > avg(contained)) if both else None,
    }


# ---- growth curves and peak prediction ----
GROWTH_DAYS = 21
LOGISTIC_MIN_R2 = 0.7


def _linfit(xs, ys):
    """Least squares fit; returns (slope, intercept, r2)."""
    n = len(xs)
    if n < 2:
        return 0.0, 0.0, 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, my, 0.0
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    intercept = my - slope * mx
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return slope, intercept, r2


def _daily_counts(db, cluster_id: int, days: int):
    """Daily signal counts, oldest first."""
    now = _now()
    day0 = (now - timedelta(days=days - 1)).date()
    signals = (
        db.query(Signal.fetched_at)
        .filter(Signal.cluster_id == cluster_id,
                Signal.fetched_at >= datetime.combine(day0, datetime.min.time()))
        .all()
    )
    buckets = defaultdict(int)
    for (ts,) in signals:
        buckets[(ts or now).date()] += 1
    # add anonymous rollups for days whose raw signals were purged
    rollups = (
        db.query(DailyRollup)
        .filter(DailyRollup.cluster_id == cluster_id, DailyRollup.date >= day0.isoformat())
        .all()
    )
    for r in rollups:
        buckets[datetime.fromisoformat(r.date).date()] += r.count
    return [buckets.get(day0 + timedelta(days=i), 0) for i in range(days)], day0


def _smooth(xs):
    """3-day centered moving average."""
    return [sum(xs[max(0, i - 1):i + 2]) / len(xs[max(0, i - 1):i + 2]) for i in range(len(xs))]


def growth_analysis(db, cluster_id: int) -> dict:
    counts, day0 = _daily_counts(db, cluster_id, GROWTH_DAYS)
    out = {"phase": "dormant", "doubling_time_days": None,
           "predicted_peak_date": None, "peak_date_range": None, "fit_r2": None}
    if sum(counts) < 5:
        return out
    sm = _smooth(counts)
    recent = sum(sm[-3:]) / 3
    prior = sum(sm[-6:-3]) / 3 if len(sm) >= 6 else 0
    if recent < 0.5:
        out["phase"] = "dormant"
    elif prior == 0 or recent > prior * 1.25:
        out["phase"] = "growing"
    elif recent < prior * 0.75:
        out["phase"] = "declining"
    else:
        out["phase"] = "plateau"

    if out["phase"] == "growing":
        pts = [(i, y) for i, y in enumerate(sm) if y > 0][-10:]
        if len(pts) >= 4:
            slope, _, _ = _linfit([p[0] for p in pts], [math.log(p[1]) for p in pts])
            if slope > 0.01:
                out["doubling_time_days"] = round(math.log(2) / slope, 1)
        # logistic fit: grid-search carrying capacity K, linearize, keep best R2.
        # Identifiability caveat: pre-inflection data fits many K values almost
        # equally well, so we select among fits whose peak lies ahead and report
        # the spread of predicted dates as an explicit uncertainty range.
        ymax = max(sm)
        admissible = []
        for mult in (1.5, 2, 3, 5, 8, 12, 20):
            K = ymax * mult
            pts_k = [(i, y) for i, y in enumerate(sm) if 0 < y < K]
            if len(pts_k) < 5:
                continue
            zs = [math.log(K / y - 1) for _, y in pts_k]
            slope, intercept, r2 = _linfit([p[0] for p in pts_k], zs)
            if slope >= 0 or r2 < LOGISTIC_MIN_R2:
                continue
            t_peak = -intercept / slope  # inflection = fastest growth = practical peak
            if 0 <= t_peak - (GROWTH_DAYS - 1) <= 30:
                admissible.append((r2, t_peak))
        if admissible:
            best_r2, best_t = max(admissible)
            dates = sorted(day0 + timedelta(days=round(t)) for _, t in admissible)
            out["predicted_peak_date"] = (day0 + timedelta(days=round(best_t))).isoformat()
            out["peak_date_range"] = [dates[0].isoformat(), dates[-1].isoformat()]
            out["fit_r2"] = round(best_r2, 2)
    return out


# ---- cross-platform lead-lag ----
LAG_BUCKET_HOURS = 6
LAG_WINDOW_DAYS = 14
LAG_MAX_BUCKETS = 8      # +/- 48h
LAG_MIN_SIGNALS = 5
LAG_MIN_CORR = 0.4


def _pearson(a, b):
    n = len(a)
    if n < 3:
        return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    da = math.sqrt(sum((x - ma) ** 2 for x in a))
    db_ = math.sqrt(sum((y - mb) ** 2 for y in b))
    return num / (da * db_) if da and db_ else 0.0


def propagation(db, cluster_id: int) -> list[dict]:
    """Which platform leads which for this narrative, by lagged correlation."""
    now = _now()
    start = now - timedelta(days=LAG_WINDOW_DAYS)
    n_buckets = LAG_WINDOW_DAYS * 24 // LAG_BUCKET_HOURS
    signals = (
        db.query(Signal.source, Signal.fetched_at)
        .filter(Signal.cluster_id == cluster_id, Signal.fetched_at >= start)
        .all()
    )
    per_source = defaultdict(lambda: [0] * n_buckets)
    for source, ts in signals:
        idx = int((ts - start).total_seconds() // (LAG_BUCKET_HOURS * 3600))
        if 0 <= idx < n_buckets:
            per_source[source][idx] += 1
    eligible = {s: v for s, v in per_source.items() if sum(v) >= LAG_MIN_SIGNALS}
    results = []
    for a, b in combinations(sorted(eligible), 2):
        sa, sb = eligible[a], eligible[b]
        best_corr, best_lag = 0.0, 0
        for lag in range(-LAG_MAX_BUCKETS, LAG_MAX_BUCKETS + 1):
            if lag >= 0:
                x, y = sa[:n_buckets - lag] if lag else sa, sb[lag:]
            else:
                x, y = sa[-lag:], sb[:n_buckets + lag]
            c = _pearson(x, y)
            if abs(c) > abs(best_corr):
                best_corr, best_lag = c, lag
        if abs(best_corr) >= LAG_MIN_CORR and best_lag != 0:
            leader, follower = (a, b) if best_lag > 0 else (b, a)
            results.append({"leader": leader, "follower": follower,
                            "lag_hours": abs(best_lag) * LAG_BUCKET_HOURS,
                            "correlation": round(best_corr, 2)})
    return sorted(results, key=lambda r: -abs(r["correlation"]))


# ---- decay and prebunk effect size ----
DECAY_MIN_SIGNALS = 10
DECAY_MIN_PEAK = 3


def decay_stats(db) -> dict:
    """Half-life of narratives after their peak, compared for prebunked vs
    not. Descriptive only at pilot sample sizes; the UI labels it as such."""
    prebunked, other = [], []
    clusters = db.query(Cluster).all()
    for c in clusters:
        counts, _ = _daily_counts(db, c.id, 30)
        if sum(counts) < DECAY_MIN_SIGNALS:
            continue
        sm = _smooth(counts)
        peak_idx = max(range(len(sm)), key=lambda i: sm[i])
        if sm[peak_idx] < DECAY_MIN_PEAK or len(sm) - peak_idx < 5:
            continue
        post = [(i, y) for i, y in enumerate(sm[peak_idx:]) if y > 0]
        if len(post) < 4:
            continue
        slope, _, _ = _linfit([p[0] for p in post], [math.log(p[1]) for p in post])
        if slope >= -0.01:
            continue  # not decaying
        half_life = math.log(2) / -slope
        (prebunked if c.prebunked_at else other).append(half_life)

    def avg(v):
        return round(sum(v) / len(v), 1) if v else None

    return {"avg_half_life_days_prebunked": avg(prebunked),
            "avg_half_life_days_not_prebunked": avg(other),
            "n_prebunked": len(prebunked), "n_not_prebunked": len(other),
            "descriptive_only": True}
