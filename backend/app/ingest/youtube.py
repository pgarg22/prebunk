"""YouTube Data API v3: keyword search plus comments on surfaced videos.

Quota math: each keyword search costs 100 units; each commentThreads call
costs 1 unit. Comments are fetched for up to COMMENT_VIDEOS videos per
keyword. Videos with comments disabled return 403 and are skipped."""
from datetime import datetime

import httpx

SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
COMMENTS_URL = "https://www.googleapis.com/youtube/v3/commentThreads"
COMMENT_VIDEOS = 5   # videos per keyword to pull comments from
COMMENTS_PER_VIDEO = 25


def fetch(api_key: str, keywords: list[str]) -> list[dict]:
    if not api_key or not keywords:
        return []
    items = []
    with httpx.Client(timeout=20) as client:
        for kw in keywords:
            resp = client.get(SEARCH_URL, params={
                "part": "snippet", "q": kw, "type": "video",
                "order": "date", "maxResults": 25, "key": api_key,
            })
            resp.raise_for_status()
            for item in resp.json().get("items", []):
                vid = item.get("id", {}).get("videoId", "")
                sn = item.get("snippet", {})
                published = None
                if sn.get("publishedAt"):
                    published = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
                items.append({
                    "source": "youtube",
                    "source_id": vid,
                    "title": sn.get("title", ""),
                    "text": sn.get("description", ""),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "author": sn.get("channelTitle", ""),
                    "published_at": published,
                })
            video_ids = [i["source_id"] for i in items if i["source_id"]][-COMMENT_VIDEOS:]
            for vid in video_ids:
                try:
                    items.extend(_comments(client, api_key, vid))
                except httpx.HTTPStatusError:
                    continue  # comments disabled or restricted for this video
    return items


def _comments(client, api_key: str, video_id: str) -> list[dict]:
    resp = client.get(COMMENTS_URL, params={
        "part": "snippet", "videoId": video_id,
        "maxResults": COMMENTS_PER_VIDEO, "order": "relevance", "key": api_key,
    })
    resp.raise_for_status()
    out = []
    for thread in resp.json().get("items", []):
        top = thread.get("snippet", {}).get("topLevelComment", {})
        sn = top.get("snippet", {})
        cid = top.get("id", "")
        text = sn.get("textOriginal", "") or sn.get("textDisplay", "")
        published = None
        if sn.get("publishedAt"):
            try:
                published = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
            except ValueError:
                pass
        out.append({
            "source": "youtube",
            "source_id": f"comment:{cid}",
            "title": text[:120],
            "text": text,
            "url": f"https://www.youtube.com/watch?v={video_id}&lc={cid}",
            "author": sn.get("authorDisplayName", ""),
            "published_at": published,
        })
    return out
