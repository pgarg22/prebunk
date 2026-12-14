"""Wikipedia edit-surge detection via the MediaWiki API (polling).

For each monitored keyword, finds the top matching articles and emits a
signal when an article received an unusual number of edits in the last 24h,
a pattern associated with edit wars on politically sensitive topics.

Note: this polls the standard API rather than the EventStreams SSE feed,
which would require a permanently open connection. One signal per article
per day. SURGE_THRESHOLD is a constant to tune with real data."""
from datetime import datetime, timedelta, timezone

import httpx

ARTICLES_PER_KEYWORD = 3
SURGE_THRESHOLD = 10  # edits in 24h that count as a surge
# Wikimedia blocks generic user agents; their policy requires a UA that
# identifies the tool and gives a contact point. Adjust the URL to your org.
HEADERS = {"User-Agent": "PrebunkDesk/0.1 (https://www.mediasupport.org; nonprofit journalism tool) httpx"}


def fetch(keywords: list[str], lang: str = "en") -> list[dict]:
    if not keywords:
        return []
    lang = lang or "en"
    api = f"https://{lang}.wikipedia.org/w/api.php"
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=24)
    items = []
    with httpx.Client(headers=HEADERS, timeout=20) as client:
        for kw in keywords:
            search = client.get(api, params={
                "action": "query", "list": "search", "srsearch": kw,
                "srlimit": ARTICLES_PER_KEYWORD, "format": "json",
            })
            search.raise_for_status()
            for hit in search.json().get("query", {}).get("search", []):
                title = hit.get("title", "")
                revs = client.get(api, params={
                    "action": "query", "prop": "revisions", "titles": title,
                    "rvstart": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "rvend": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "rvlimit": 50, "rvprop": "ids", "format": "json",
                })
                revs.raise_for_status()
                pages = revs.json().get("query", {}).get("pages", {})
                count = sum(len(p.get("revisions", [])) for p in pages.values())
                if count >= SURGE_THRESHOLD:
                    slug = title.replace(" ", "_")
                    items.append({
                        "source": "wikipedia",
                        "source_id": f"{lang}:{title}:{now.date().isoformat()}",
                        "title": f"Edit surge on Wikipedia: {title}",
                        "text": f"The {lang}.wikipedia article '{title}' received {count} edits in the last 24h, "
                                f"an unusual level of activity that can indicate an edit war over a contested topic.",
                        "url": f"https://{lang}.wikipedia.org/w/index.php?title={slug}&action=history",
                        "author": "wikipedia-monitor",
                        "published_at": None,
                    })
    return items
