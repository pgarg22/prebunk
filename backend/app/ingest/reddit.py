"""Reddit connector.

If REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET are set, uses the official
OAuth API (client credentials grant, read-only, free tier 60 req/min).
Otherwise falls back to the public .json endpoints, which some networks
block with 403.

To get credentials: reddit.com/prefs/apps, create app, type "script".
The client ID is the string under the app name; the secret is labelled.
"""
from datetime import datetime, timezone

import httpx

USER_AGENT = "PrebunkDesk/0.1 (nonprofit disinformation research tool)"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"


def fetch(subreddits: list[str], keywords: list[str],
          client_id: str = "", client_secret: str = "") -> list[dict]:
    if not keywords:
        return []
    use_oauth = bool(client_id and client_secret)
    headers = {"User-Agent": USER_AGENT}
    base = "https://www.reddit.com"

    if use_oauth:
        token_resp = httpx.post(
            TOKEN_URL,
            auth=(client_id, client_secret),
            data={"grant_type": "client_credentials"},
            headers=headers,
            timeout=20,
        )
        token_resp.raise_for_status()
        headers["Authorization"] = f"bearer {token_resp.json()['access_token']}"
        base = "https://oauth.reddit.com"

    items = []
    with httpx.Client(headers=headers, timeout=20, follow_redirects=True) as client:
        for kw in keywords:
            if subreddits:
                urls = [f"{base}/r/{sub}/search.json?q={kw}&restrict_sr=1&sort=new&limit=25"
                        for sub in subreddits]
            else:
                urls = [f"{base}/search.json?q={kw}&sort=new&limit=25"]
            for url in urls:
                resp = client.get(url)
                resp.raise_for_status()
                for child in resp.json().get("data", {}).get("children", []):
                    d = child.get("data", {})
                    items.append({
                        "source": "reddit",
                        "source_id": d.get("id", ""),
                        "title": d.get("title", ""),
                        "text": (d.get("selftext") or "")[:2000],
                        "url": "https://www.reddit.com" + d.get("permalink", ""),
                        "author": d.get("author", ""),
                        "published_at": datetime.fromtimestamp(d.get("created_utc", 0), tz=timezone.utc),
                    })
    return items
