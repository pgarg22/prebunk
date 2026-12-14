"""GDELT DOC 2.0 API: global news monitoring in 100+ languages.
Free, no key. Caveat: enormous and noisy; keep keywords tight. Window is
capped at 24h and 25 records per keyword to keep clustering manageable."""
import os
import time
from datetime import datetime, timezone

import httpx

DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
TIMESPAN = "24h"
TIMEOUT = 40   # GDELT is slow under load
RETRIES = 1
FAILURE_COOLDOWN_HOURS = 1
REQUEST_DELAY_SECONDS = 5  # GDELT rate-limits per IP; space out requests
_STAMP = ".gdelt_last_failure"


def _parse_seendate(value: str):
    # GDELT format: 20260707T120000Z
    try:
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def fetch(keywords: list[str]) -> list[dict]:
    if not keywords:
        return []
    if os.path.exists(_STAMP) and time.time() - os.path.getmtime(_STAMP) < FAILURE_COOLDOWN_HOURS * 3600:
        return []  # backing off after a recent failure (rate limit or outage)
    try:
        return _fetch(keywords)
    except Exception:
        with open(_STAMP, "w") as f:
            f.write(str(time.time()))
        raise


def _fetch(keywords: list[str]) -> list[dict]:
    items = []
    with httpx.Client(timeout=TIMEOUT) as client:
        for i, kw in enumerate(keywords):
            if i > 0:
                time.sleep(REQUEST_DELAY_SECONDS)
            query = f'"{kw}"' if " " in kw else kw
            params = {"query": query, "mode": "artlist", "format": "json",
                      "maxrecords": 25, "sort": "datedesc", "timespan": TIMESPAN}
            resp = None
            for attempt in range(RETRIES + 1):
                try:
                    resp = client.get(DOC_URL, params=params)
                    break
                except (httpx.TimeoutException, httpx.ConnectError):
                    if attempt == RETRIES:
                        raise
            resp.raise_for_status()
            for art in resp.json().get("articles", []):
                items.append({
                    "source": "gdelt",
                    "source_id": art.get("url", ""),
                    "title": art.get("title", ""),
                    "text": f"{art.get('title', '')} ({art.get('language', '')}, {art.get('sourcecountry', '')})",
                    "url": art.get("url", ""),
                    "author": art.get("domain", ""),
                    "published_at": _parse_seendate(art.get("seendate", "")),
                })
    return items
