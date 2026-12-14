"""Statistical coordination detection. No LLM involved.

Detects three signatures of coordinated amplification on recent signals:
1. Copy-paste amplification: near-identical text pushed by multiple
   authors or sources (word-shingle Jaccard similarity).
2. Burst: a cluster's last-24h signal count spikes vs its 7-day baseline.
3. Cross-platform simultaneity: one narrative on 3+ platforms in 24h.

Caveat flagged in README: RSS syndication of the same wire story can
trigger the copy-paste signature; treat evidence as leads, not proof.
"""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .models import Cluster, Signal

WINDOW_HOURS = 48          # how far back to look for duplicate text
MAX_SIGNALS = 500          # cap for pairwise comparison
SHINGLE_WORDS = 4
JACCARD_THRESHOLD = 0.6
MIN_GROUP = 3              # near-identical texts needed to count as amplification
BURST_RATIO = 3.0          # fallback rule: last-24h count vs 7-day daily average
BURST_Z = 3.0              # preferred rule: z-score vs the cluster's own 14-day history
BURST_HISTORY_DAYS = 14
BURST_MIN_HISTORY = 5      # history signals needed before the z-score rule applies
BURST_MIN = 5              # and at least this many signals in 24h
MULTI_SOURCE_MIN = 3       # distinct platforms in 24h
CUSUM_K = 0.5              # slack in standard deviations
CUSUM_H = 4.0              # decision threshold
FINGERPRINT_MIN = 8        # signals needed for burstiness analysis
METRONOME_B = -0.5         # burstiness at or below this = machine-regular
HOUR_CONC_MIN = 0.6        # share of posts within one 3h window that is suspicious

_url_re = re.compile(r"https?://\S+")
_nonword_re = re.compile(r"[^\w\s]", re.UNICODE)


def _normalize(text: str) -> str:
    text = _url_re.sub("", text.lower())
    text = _nonword_re.sub(" ", text)
    return " ".join(text.split())


def _shingles(text: str) -> frozenset:
    words = text.split()
    if len(words) < SHINGLE_WORDS + 2:
        return frozenset([text]) if text else frozenset()
    return frozenset(" ".join(words[i:i + SHINGLE_WORDS]) for i in range(len(words) - SHINGLE_WORDS + 1))


def _jaccard(a: frozenset, b: frozenset) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _duplicate_groups(signals: list[Signal]) -> list[list[Signal]]:
    """Greedy grouping of near-identical texts."""
    reps: list[tuple[frozenset, list[Signal]]] = []
    for s in signals:
        norm = _normalize(f"{s.title} {s.text or ''}")
        if not norm:
            continue
        sh = _shingles(norm)
        for rep_sh, group in reps:
            if _jaccard(sh, rep_sh) >= JACCARD_THRESHOLD:
                group.append(s)
                break
        else:
            reps.append((sh, [s]))
    groups = []
    for _, group in reps:
        if len(group) < MIN_GROUP:
            continue
        authors = {(g.source, g.author) for g in group}
        if len(authors) >= 2:  # one account reposting itself is not coordination
            groups.append(group)
    return groups


def detect(db) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent = (
        db.query(Signal)
        .filter(Signal.fetched_at >= now - timedelta(hours=WINDOW_HOURS), Signal.is_noise.is_(False))
        .order_by(Signal.fetched_at.desc())
        .limit(MAX_SIGNALS)
        .all()
    )

    dup_by_cluster: dict[int, int] = defaultdict(int)  # cluster_id -> largest dup group size
    for group in _duplicate_groups(recent):
        for s in group:
            if s.cluster_id:
                dup_by_cluster[s.cluster_id] = max(dup_by_cluster[s.cluster_id], len(group))

    flagged = []
    clusters = db.query(Cluster).filter(Cluster.status.in_(("open", "prebunked"))).all()
    for c in clusters:
        evidence, score = [], 0.0

        group_size = dup_by_cluster.get(c.id, 0)
        if group_size:
            score += min(5, group_size)
            evidence.append(f"{group_size} near-identical posts from multiple accounts in {WINDOW_HOURS}h")

        day_count = (
            db.query(Signal)
            .filter(Signal.cluster_id == c.id, Signal.fetched_at >= now - timedelta(hours=24))
            .count()
        )
        # bucket the cluster's history into daily counts (excluding the last 24h)
        history_signals = (
            db.query(Signal.fetched_at)
            .filter(Signal.cluster_id == c.id,
                    Signal.fetched_at >= now - timedelta(days=BURST_HISTORY_DAYS + 1),
                    Signal.fetched_at < now - timedelta(hours=24))
            .all()
        )
        daily = [0] * BURST_HISTORY_DAYS
        for (ts,) in history_signals:
            idx = int((now - timedelta(hours=24) - ts).total_seconds() // 86400)
            if 0 <= idx < BURST_HISTORY_DAYS:
                daily[idx] += 1
        mean = sum(daily) / BURST_HISTORY_DAYS
        variance = sum((x - mean) ** 2 for x in daily) / BURST_HISTORY_DAYS
        std = variance ** 0.5
        burst = False
        if sum(daily) >= BURST_MIN_HISTORY and std > 0:
            z = (day_count - mean) / std
            if z >= BURST_Z and day_count >= 3:
                burst = True
                evidence.append(
                    f"Volume anomaly: {day_count} signals in 24h, z-score {z:.1f} vs own "
                    f"{BURST_HISTORY_DAYS}-day history ({mean:.1f}/day baseline)")
        else:
            # not enough history for a stable z-score: fall back to the ratio rule
            if day_count >= BURST_MIN and (mean == 0 or day_count / max(mean, 0.001) >= BURST_RATIO):
                burst = True
                evidence.append(f"Volume burst: {day_count} signals in 24h vs {mean:.1f}/day baseline")
        if burst:
            score += 3

        # CUSUM changepoint: catches gradual sustained shifts the single-day
        # z-score misses (e.g. baseline doubling over several days)
        if std > 0 and sum(daily) >= BURST_MIN_HISTORY:
            series = list(reversed(daily)) + [day_count]  # oldest -> newest incl. today
            s_cusum = 0.0
            for x in series:
                s_cusum = max(0.0, s_cusum + (x - mean) / std - CUSUM_K)
            if s_cusum >= CUSUM_H and not burst:
                score += 2
                evidence.append(f"Sustained volume shift (CUSUM statistic {s_cusum:.1f})")

        # temporal fingerprints on the cluster's own posting rhythm
        ts_rows = (
            db.query(Signal.fetched_at)
            .filter(Signal.cluster_id == c.id,
                    Signal.fetched_at >= now - timedelta(days=14))
            .order_by(Signal.fetched_at)
            .all()
        )
        stamps = [t for (t,) in ts_rows if t]
        if len(stamps) >= FINGERPRINT_MIN:
            gaps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:]) if (b - a).total_seconds() > 0]
            if gaps:
                mu = sum(gaps) / len(gaps)
                sigma = (sum((g - mu) ** 2 for g in gaps) / len(gaps)) ** 0.5
                if mu + sigma > 0:
                    burstiness = (sigma - mu) / (sigma + mu)
                    if burstiness <= METRONOME_B:
                        score += 1
                        evidence.append(f"Metronomic posting rhythm (burstiness {burstiness:.2f})")
        if len(stamps) >= 10:
            hour_counts = [0] * 24
            for t in stamps:
                hour_counts[t.hour] += 1
            best_window = max(
                sum(hour_counts[(w + i) % 24] for i in range(3)) for w in range(24)
            )
            concentration = best_window / len(stamps)
            if concentration >= HOUR_CONC_MIN:
                score += 1
                evidence.append(
                    f"{concentration:.0%} of posts fall within a single 3-hour window (UTC)")

        sources_24h = {
            s.source for s in
            db.query(Signal.source)
            .filter(Signal.cluster_id == c.id, Signal.fetched_at >= now - timedelta(hours=24))
            .all()
        }
        if len(sources_24h) >= MULTI_SOURCE_MIN:
            score += 2
            evidence.append(f"Simultaneous on {len(sources_24h)} platforms in 24h: {', '.join(sorted(sources_24h))}")

        c.coordination_score = min(10.0, round(score, 1))
        c.coordination_evidence = json.dumps(evidence, ensure_ascii=False)
        if evidence:
            flagged.append({"cluster_id": c.id, "score": c.coordination_score, "evidence": evidence})

    db.commit()
    return {"clusters_checked": len(clusters), "flagged": flagged}
