"""X (Twitter) API v2 recent search. PAID: X charges per post read, so keep
keywords tight and run ingestion manually while piloting."""
from datetime import datetime

import httpx

SEARCH_URL = "https://api.twitter.com/2/tweets/search/recent"


def fetch(bearer_token: str, keywords: list[str]) -> list[dict]:
    if not bearer_token or not keywords:
        return []
    items = []
    headers = {"Authorization": f"Bearer {bearer_token}"}
    with httpx.Client(headers=headers, timeout=20) as client:
        for kw in keywords:
            resp = client.get(SEARCH_URL, params={
                "query": f"{kw} -is:retweet",
                "max_results": 25,
                "tweet.fields": "created_at,author_id",
            })
            resp.raise_for_status()
            for tweet in resp.json().get("data", []):
                published = None
                if tweet.get("created_at"):
                    published = datetime.fromisoformat(tweet["created_at"].replace("Z", "+00:00"))
                items.append({
                    "source": "x",
                    "source_id": tweet.get("id", ""),
                    "title": tweet.get("text", "")[:120],
                    "text": tweet.get("text", ""),
                    "url": f"https://x.com/i/web/status/{tweet.get('id', '')}",
                    "author": tweet.get("author_id", ""),
                    "published_at": published,
                })
    return items
