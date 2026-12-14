"""Bluesky search connector.

Bluesky restricted the searchPosts endpoint: unauthenticated calls against
the public AppView now commonly return 403. Authenticated search with a free
app password is the reliable path.

Setup: Bluesky account -> Settings -> Privacy and Security -> App Passwords
-> create one. Set BLUESKY_HANDLE (e.g. yourname.bsky.social) and
BLUESKY_APP_PASSWORD in .env. Use an app password, never your main password.

Without credentials this still attempts the public endpoint, which may 403.
"""
from datetime import datetime

import httpx

PUBLIC_SEARCH = "https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts"
AUTH_BASE = "https://bsky.social/xrpc"


def fetch(keywords: list[str], handle: str = "", app_password: str = "") -> list[dict]:
    if not keywords:
        return []
    headers = {"User-Agent": "PrebunkDesk/0.1 (nonprofit disinformation research tool)"}
    search_url = PUBLIC_SEARCH

    if handle and app_password:
        session = httpx.post(
            f"{AUTH_BASE}/com.atproto.server.createSession",
            json={"identifier": handle, "password": app_password},
            headers=headers,
            timeout=20,
        )
        session.raise_for_status()
        headers["Authorization"] = f"Bearer {session.json()['accessJwt']}"
        search_url = f"{AUTH_BASE}/app.bsky.feed.searchPosts"

    items = []
    with httpx.Client(headers=headers, timeout=20) as client:
        for kw in keywords:
            resp = client.get(search_url, params={"q": kw, "limit": 25, "sort": "latest"})
            resp.raise_for_status()
            for post in resp.json().get("posts", []):
                record = post.get("record", {})
                author = post.get("author", {}).get("handle", "")
                uri = post.get("uri", "")
                rkey = uri.split("/")[-1] if uri else ""
                published = None
                if record.get("createdAt"):
                    try:
                        published = datetime.fromisoformat(record["createdAt"].replace("Z", "+00:00"))
                    except ValueError:
                        pass
                items.append({
                    "source": "bluesky",
                    "source_id": uri,
                    "title": record.get("text", "")[:120],
                    "text": record.get("text", ""),
                    "url": f"https://bsky.app/profile/{author}/post/{rkey}" if author and rkey else "",
                    "author": author,
                    "published_at": published,
                })
    return items
