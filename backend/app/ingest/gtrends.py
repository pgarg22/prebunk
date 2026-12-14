"""Google Trends rising related queries via pytrends.

Caveat: pytrends is an unofficial library and breaks when Google changes
internals. Treat failures here as non-fatal (the runner already does).

Google rate-limits aggressive polling (429), and Trends data moves slowly,
so this connector runs at most once per COOLDOWN_HOURS; between runs it
returns [] instead of hitting Google.
"""
import os
import time

COOLDOWN_HOURS = 6
_STAMP = ".gtrends_last_success"


def fetch(keywords: list[str], geo: str) -> list[dict]:
    if not keywords:
        return []
    if os.path.exists(_STAMP) and time.time() - os.path.getmtime(_STAMP) < COOLDOWN_HOURS * 3600:
        return []  # cooling down after a recent attempt (success or failure)
    # stamp the attempt up front: if Google 429s us, we still wait a full
    # cooldown instead of hammering it again on every run
    with open(_STAMP, "w") as f:
        f.write(str(time.time()))
    from pytrends.request import TrendReq

    pytrends = TrendReq(hl="en-US", tz=0)
    pytrends.build_payload(kw_list=keywords[:5], geo=geo or "", timeframe="now 7-d")
    related = pytrends.related_queries()
    items = []
    for kw, tables in (related or {}).items():
        rising = tables.get("rising") if tables else None
        if rising is None:
            continue
        for _, row in rising.head(10).iterrows():
            query, value = str(row.get("query", "")), row.get("value", 0)
            items.append({
                "source": "gtrends",
                "source_id": f"{kw}:{query}",
                "title": f"Rising search: {query}",
                "text": f"'{query}' is a rising Google search related to '{kw}' (growth {value}) in geo '{geo or 'worldwide'}'.",
                "url": f"https://trends.google.com/trends/explore?q={query}",
                "author": "google-trends",
                "published_at": None,
            })
    return items
