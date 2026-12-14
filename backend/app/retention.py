"""Data minimization: purge raw signals after SIGNAL_RETENTION_DAYS,
first rolling them up into anonymous daily counts per (date, cluster,
source). The tool's accumulated learning (clusters, embeddings, briefs,
feedback, watchlist, emergent terms) is never purged; only post content
and author names go. Time-series and decay statistics read the rollups,
so long-horizon charts survive the deletion.

Retention below 14 days degrades coordination detection and discovery
baselines, which need raw text/timestamps; 30 (default) is safe for all
features. 0 disables purging entirely.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .config import settings
from .models import DailyRollup, Signal


def rollup_and_purge(db) -> dict:
    days = settings.signal_retention_days
    if days <= 0:
        return {"skipped": "retention disabled"}
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    old = db.query(Signal).filter(Signal.fetched_at < cutoff).all()
    if not old:
        return {"purged": 0, "rollups_updated": 0}

    counts = defaultdict(int)
    for s in old:
        date = (s.fetched_at or cutoff).date().isoformat()
        counts[(date, s.cluster_id, s.source)] += 1

    updated = 0
    for (date, cluster_id, source), n in counts.items():
        row = (
            db.query(DailyRollup)
            .filter(DailyRollup.date == date,
                    DailyRollup.cluster_id == cluster_id,
                    DailyRollup.source == source)
            .first()
        )
        if row is None:
            row = DailyRollup(date=date, cluster_id=cluster_id, source=source, count=0)
            db.add(row)
        row.count += n
        updated += 1

    for s in old:
        db.delete(s)
    db.commit()
    return {"purged": len(old), "rollups_updated": updated}
