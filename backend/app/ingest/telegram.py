"""Public Telegram channels via the t.me/s/ web preview (no credentials needed).

Caveat: this scrapes Telegram's public preview HTML, which can change without
notice. For production use, migrate to Telethon with proper API credentials.
"""
import httpx
from bs4 import BeautifulSoup

# Telegram serves a bare, message-less channel page to clients that do not
# look like real browsers. These headers mimic a standard desktop browser so
# the full preview with posts is returned.
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def fetch(channels: list[str], keywords: list[str], ignore_keywords: bool = False) -> list[dict]:
    """When ignore_keywords is True (TELEGRAM_IGNORE_KEYWORDS=true), every post
    from the curated channels is ingested; the channel list is the filter.
    Recommended when channels post in a different language than the keywords."""
    items = []
    for channel in channels:
        resp = httpx.get(f"https://t.me/s/{channel}", headers=HEADERS, timeout=20, follow_redirects=True)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for msg in soup.select(".tgme_widget_message")[-30:]:
            text_el = msg.select_one(".tgme_widget_message_text")
            text = text_el.get_text(" ", strip=True) if text_el else ""
            if not text:
                continue
            if not ignore_keywords and keywords and not any(k.lower() in text.lower() for k in keywords):
                continue
            post = msg.get("data-post", "")
            time_el = msg.select_one("time")
            items.append({
                "source": "telegram",
                "source_id": post or text[:100],
                "title": text[:120],
                "text": text,
                "url": f"https://t.me/{post}" if post else "",
                "author": channel,
                "published_at": None if not time_el else _parse_time(time_el.get("datetime", "")),
            })
    return items


def _parse_time(value: str):
    from datetime import datetime
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
