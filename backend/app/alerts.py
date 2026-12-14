"""Telegram bot alerts. Configure TELEGRAM_BOT_TOKEN and
TELEGRAM_ALERT_CHAT_ID in .env; without them alerting silently skips.

To set up: create a bot via @BotFather, add it to a group (or message it
directly), get the chat id from api.telegram.org/bot<TOKEN>/getUpdates.
"""
import json
from datetime import datetime, timedelta, timezone

import httpx

from .config import settings
from .models import Cluster

REALERT_HOURS = 6  # minimum gap between alerts for the same cluster


def _send(text: str) -> bool:
    if not settings.telegram_bot_token or not settings.telegram_alert_chat_id:
        return False
    resp = httpx.post(
        f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
        json={"chat_id": settings.telegram_alert_chat_id, "text": text},
        timeout=15,
    )
    return resp.status_code == 200


def format_alert(c: Cluster) -> str:
    lines = [
        "PREBUNK DESK ALERT",
        c.title,
        f"Threat {c.threat_score}/10 | Coordination {c.coordination_score}/10",
    ]
    if c.watchlist_id:
        lines.append("Matches a watchlist playbook: predicted narrative is resurfacing")
    for e in json.loads(c.coordination_evidence or "[]"):
        lines.append(f"- {e}")
    if c.rationale:
        lines.append(c.rationale)
    return "\n".join(lines)


def check_and_alert(db) -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    sent, skipped = 0, 0
    clusters = db.query(Cluster).filter(Cluster.status == "open").all()
    for c in clusters:
        hot = (
            c.threat_score >= settings.alert_threat_threshold
            or c.coordination_score >= settings.alert_coordination_threshold
            or c.watchlist_id is not None
        )
        if not hot:
            continue
        if c.last_alert_at and now - c.last_alert_at < timedelta(hours=REALERT_HOURS):
            skipped += 1
            continue
        if _send(format_alert(c)):
            c.last_alert_at = now
            sent += 1
        else:
            skipped += 1
    db.commit()
    return {"sent": sent, "skipped": skipped}
