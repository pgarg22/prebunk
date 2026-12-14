"""RSS feeds from local news sites."""
from datetime import datetime, timezone

import feedparser
from bs4 import BeautifulSoup


def fetch(feed_urls: list[str]) -> list[dict]:
    items = []
    for url in feed_urls:
        parsed = feedparser.parse(url)
        for entry in parsed.entries[:30]:
            summary = BeautifulSoup(entry.get("summary", ""), "html.parser").get_text(" ", strip=True)
            published = None
            if entry.get("published_parsed"):
                published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
            items.append({
                "source": "rss",
                "source_id": entry.get("id") or entry.get("link", ""),
                "title": entry.get("title", ""),
                "text": summary,
                "url": entry.get("link", ""),
                "author": entry.get("author", ""),
                "published_at": published,
            })
    return items
