"""Predictive statistics. Pure Python, no LLM, no new dependencies.

Four methods with honest activation gates:
1. Hawkes branching ratio: per-cluster cascade dynamics from timestamps
   alone (needs 30+ events in the window).
2. Score calibration: logistic fit of threat score -> empirical spread
   probability (arms itself at 30+ recorded outcomes, both classes present).
3. Bayesian threat adjustment: LLM score as a Beta prior, shrunk toward
   observed activity evidence. Works at any data size.
4. Survival analysis: Kaplan-Meier narrative lifetimes, prebunked vs not,
   with a log-rank test (needs 5+ ended narratives per group).
"""
import math
from datetime import datetime, timedelta, timezone

from .models import Cluster, Feedback, Signal

HAWKES_MIN_EVENTS = 30
HAWKES_WINDOW_DAYS = 14
CALIBRATION_MIN_N = 30
CALIBRATION_MIN_CLASS = 5
SURVIVAL_MIN_PER_GROUP = 5
SURVIVAL_END_GAP_DAYS = 7    # no signals for this long = narrative ended
PRIOR_STRENGTH = 4.0         # pseudo-observations behind the LLM prior


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---- 1. Hawkes branching ratio ----

def _hawkes_loglik(times, T, mu, alpha, beta):
    ll = 0.0
    A = 0.0
    prev = None
    for t in times:
        if prev is not None:
            A = math.exp(-beta * (t - prev)) * (1 + A)
        lam = mu + alpha * beta * A
        if lam <= 0:
            return -math.inf
        ll += math.log(lam)
        prev = t
    ll -= mu * T
    ll -= alpha * sum(1 - math.exp(-beta * (T - t)) for t in times)
    return ll


def hawkes_branching(db, cluster_id: int) -> dict:
    """Fit an exponential-kernel Hawkes process to the cluster's timestamps.
    Branching ratio < 1 = subcritical (dying on its own); >= 1 = supercritical
    (self-sustaining cascade). Grid-search MLE, robust at pilot scale."""
    now = _now()
    start = now - timedelta(days=HAWKES_WINDOW_DAYS)
    rows = (
        db.query(Signal.fetched_at)
        .filter(Signal.cluster_id == cluster_id, Signal.fetched_at >= start)
        .order_by(Signal.fetched_at)
        .all()
    )
    times = [((t - start).total_seconds() / 3600) for (t,) in rows if t]
    n = len(times)
    if n < HAWKES_MIN_EVENTS:
        return {"branching_ratio": None, "n_events": n,
                "note": f"needs {HAWKES_MIN_EVENTS}+ events in {HAWKES_WINDOW_DAYS}d"}
    T = HAWKES_WINDOW_DAYS * 24
    base_rate = n / T
    best = None
    for mu_f in (0.05, 0.1, 0.2, 0.4, 0.7, 1.0):
        for alpha in (0.05, 0.1, 0.2, 0.3, 0.5, 0.7, 0.9, 1.1, 1.3):
            for beta in (0.05, 0.1, 0.2, 0.5, 1.0, 2.0):  # 1/hours
                ll = _hawkes_loglik(times, T, mu_f * base_rate, alpha, beta)
                if best is None or ll > best[0]:
                    best = (ll, alpha, beta)
    _, alpha, beta = best
    ratio = round(alpha, 2)
    regime = "supercritical" if ratio >= 1.0 else ("near-critical" if ratio >= 0.7 else "subcritical")
    return {"branching_ratio": ratio, "regime": regime, "n_events": n,
            "kernel_halflife_hours": round(math.log(2) / beta, 1)}


# ---- 2. score calibration (logistic) ----

def _outcomes(db):
    pairs = []
    for c in db.query(Cluster).filter(Cluster.prebunked_at.isnot(None)).all():
        latest = (
            db.query(Feedback)
            .filter(Feedback.cluster_id == c.id, Feedback.kind == "auto")
            .order_by(Feedback.created_at.desc())
            .first()
        )
        if latest is not None:
            pairs.append((c.threat_score or 0.0, 1 if latest.still_spreading else 0))
    return pairs


def fit_calibration(db):
    """Logistic regression: threat score -> P(still spreading). Returns a
    dict with a predictor closure baked into coefficients, or an arming
    status while data accumulates."""
    pairs = _outcomes(db)
    n = len(pairs)
    pos = sum(y for _, y in pairs)
    if n < CALIBRATION_MIN_N or pos < CALIBRATION_MIN_CLASS or (n - pos) < CALIBRATION_MIN_CLASS:
        return {"active": False, "n_outcomes": n, "n_spreading": pos,
                "note": f"arms at {CALIBRATION_MIN_N}+ outcomes with {CALIBRATION_MIN_CLASS}+ in each class"}
    xs = [x for x, _ in pairs]
    mean = sum(xs) / n
    sd = (sum((x - mean) ** 2 for x in xs) / n) ** 0.5 or 1.0
    w, b = 0.0, 0.0
    for _ in range(800):
        gw = gb = 0.0
        for x, y in pairs:
            z = w * (x - mean) / sd + b
            p = 1 / (1 + math.exp(-z))
            gw += (p - y) * (x - mean) / sd
            gb += (p - y)
        w -= 0.1 * gw / n
        b -= 0.1 * gb / n
    return {"active": True, "n_outcomes": n, "w": w, "b": b, "mean": mean, "sd": sd}


def spread_probability(model: dict, score: float):
    if not model.get("active"):
        return None
    z = model["w"] * (score - model["mean"]) / model["sd"] + model["b"]
    return round(1 / (1 + math.exp(-z)), 2)


# ---- 3. Bayesian threat adjustment ----

def bayes_adjust(db, cluster: Cluster) -> dict:
    """LLM threat score as a Beta prior on spread propensity, updated with
    observed activity. Transparent shrinkage, not a black box: evidence is
    days-active out of the last 7, plus platform spread, plus coordination."""
    prior_p = max(0.02, min(0.98, (cluster.threat_score or 0) / 10))
    a = 1 + prior_p * PRIOR_STRENGTH
    b = 1 + (1 - prior_p) * PRIOR_STRENGTH
    now = _now()
    successes, trials = 0, 0
    for d in range(7):
        day_start = now - timedelta(days=d + 1)
        count = (
            db.query(Signal)
            .filter(Signal.cluster_id == cluster.id,
                    Signal.fetched_at >= day_start,
                    Signal.fetched_at < day_start + timedelta(days=1))
            .count()
        )
        trials += 1
        successes += 1 if count > 0 else 0
    sources = {
        s for (s,) in db.query(Signal.source)
        .filter(Signal.cluster_id == cluster.id,
                Signal.fetched_at >= now - timedelta(days=7)).distinct().all()
    }
    trials += 2
    successes += (1 if len(sources) >= 2 else 0) + (1 if (cluster.coordination_score or 0) >= 5 else 0)
    posterior = (a + successes) / (a + b + trials)
    return {"prior_threat": cluster.threat_score,
            "adjusted_threat": round(posterior * 10, 1),
            "evidence": {"active_days_of_7": successes if trials == 9 else None,
                         "platforms_7d": len(sources),
                         "coordination": cluster.coordination_score or 0}}


# ---- 4. survival analysis ----

def _lifetimes(db):
    """(duration_days, ended, prebunked) per cluster with 2+ signals."""
    now = _now()
    out = []
    for c in db.query(Cluster).filter(Cluster.status != "forecast").all():
        first = (db.query(Signal.fetched_at).filter(Signal.cluster_id == c.id)
                 .order_by(Signal.fetched_at).first())
        last = (db.query(Signal.fetched_at).filter(Signal.cluster_id == c.id)
                .order_by(Signal.fetched_at.desc()).first())
        if not first or not last or first[0] is None or last[0] is None:
            continue
        duration = max((last[0] - first[0]).total_seconds() / 86400, 0.1)
        ended = (now - last[0]).days >= SURVIVAL_END_GAP_DAYS
        out.append((duration, ended, c.prebunked_at is not None))
    return out


def _km_curve(data):
    """Kaplan-Meier survival curve from (duration, event) pairs."""
    events = sorted({d for d, e in data if e})
    n_at_risk = len(data)
    S, curve = 1.0, []
    for t in events:
        d = sum(1 for dur, e in data if e and dur == t)
        n = sum(1 for dur, _ in data if dur >= t)
        if n > 0:
            S *= (1 - d / n)
        curve.append({"day": round(t, 1), "survival": round(S, 3)})
    median = next((p["day"] for p in curve if p["survival"] <= 0.5), None)
    return curve, median


def _logrank(group_a, group_b):
    """Log-rank test statistic and p-value (chi-square, 1 dof)."""
    all_events = sorted({d for d, e in group_a + group_b if e})
    O = E = V = 0.0
    for t in all_events:
        na = sum(1 for d, _ in group_a if d >= t)
        nb = sum(1 for d, _ in group_b if d >= t)
        da = sum(1 for d, e in group_a if e and d == t)
        db_ = sum(1 for d, e in group_b if e and d == t)
        n, d_total = na + nb, da + db_
        if n < 2 or d_total == 0:
            continue
        O += da
        E += d_total * na / n
        V += d_total * (na / n) * (nb / n) * (n - d_total) / (n - 1)
    if V == 0:
        return None, None
    stat = (O - E) ** 2 / V
    p = math.erfc(math.sqrt(stat / 2))  # chi-square with 1 dof
    return round(stat, 2), round(p, 4)


def survival_analysis(db) -> dict:
    data = _lifetimes(db)
    pre = [(d, e) for d, e, pb in data if pb]
    other = [(d, e) for d, e, pb in data if not pb]
    pre_ended = sum(1 for _, e in pre if e)
    other_ended = sum(1 for _, e in other if e)
    if pre_ended < SURVIVAL_MIN_PER_GROUP or other_ended < SURVIVAL_MIN_PER_GROUP:
        return {"active": False, "ended_prebunked": pre_ended, "ended_other": other_ended,
                "note": f"needs {SURVIVAL_MIN_PER_GROUP}+ ended narratives per group"}
    curve_pre, med_pre = _km_curve(pre)
    curve_other, med_other = _km_curve(other)
    stat, p = _logrank(pre, other)
    return {"active": True,
            "median_lifetime_days_prebunked": med_pre,
            "median_lifetime_days_other": med_other,
            "n_prebunked": len(pre), "n_other": len(other),
            "logrank_statistic": stat, "logrank_p": p,
            "km_prebunked": curve_pre[-12:], "km_other": curve_other[-12:]}
