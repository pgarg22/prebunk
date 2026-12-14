"""Mastodon public hashtag timelines. Free, no credentials on most instances.

Caveat: the open endpoint is hashtag-based, so each keyword is converted to
a tag by stripping spaces ("election fraud" -> #electionfraud). Multiword
keywords match weakly here; prefer single-word keywords for Mastodon.
"""
from datetime import datetime

import httpx
from bs4 import BeautifulSoup


def fetch(instance: str, keywords: list[str]) -> list[dict]:
    if not instance or not keywords:
        return []
    items = []
    with httpx.Client(timeout=20) as client:
        for kw in keywords:
            tag = "".join(kw.split()).lower()
            resp = client.get(f"https://{instance}/api/v1/timelines/tag/{tag}", params={"limit": 20})
            resp.raise_for_status()
            for status in resp.json():
                text = BeautifulSoup(status.get("content", ""), "html.parser").get_text(" ", strip=True)
                published = None
                if status.get("created_at"):
                    try:
                        published = datetime.fromisoformat(status["created_at"].replace("Z", "+00:00"))
                    except ValueError:
                        pass
                items.append({
                    "source": "mastodon",
                    "source_id": str(status.get("id", "")),
                    "title": text[:120],
                    "text": text,
                    "url": status.get("url", ""),
                    "author": status.get("account", {}).get("acct", ""),
                    "published_at": published,
                })
    return items
