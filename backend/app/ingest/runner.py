"""Runs all configured connectors, dedupes, and stores new signals.
Each connector fails independently; one broken source never blocks the rest."""
from ..config import csv, settings
from ..models import Signal
from . import bluesky, gdelt, gtrends, mastodon, reddit, rss, telegram, wikipedia, x, youtube


def run_all(db) -> dict:
    from ..discovery import effective_keywords

    keywords = effective_keywords(db)
    sources = [
        ("rss", lambda: rss.fetch(csv(settings.rss_feeds))),
        ("telegram", lambda: telegram.fetch(csv(settings.telegram_channels), keywords,
                                    settings.telegram_ignore_keywords)),
        ("reddit", lambda: reddit.fetch(csv(settings.reddit_subreddits), keywords,
                                settings.reddit_client_id, settings.reddit_client_secret)),
        ("youtube", lambda: youtube.fetch(settings.youtube_api_key, keywords)),
        ("gtrends", lambda: gtrends.fetch(keywords, settings.gtrends_geo)),
        ("x", lambda: x.fetch(settings.x_bearer_token, keywords)),
        ("bluesky", lambda: bluesky.fetch(keywords, settings.bluesky_handle, settings.bluesky_app_password)),
        ("mastodon", lambda: mastodon.fetch(settings.mastodon_instance, keywords)),
        ("gdelt", lambda: gdelt.fetch(keywords)),
        ("wikipedia", lambda: wikipedia.fetch(keywords, settings.wikipedia_lang)),
    ]
    disabled = set(csv(settings.sources_disabled))
    results = {}
    for name, fn in sources:
        if name in disabled:
            results[name] = "disabled"
            continue
        try:
            fetched = fn()
        except Exception as exc:  # noqa: BLE001 - report per-source, keep going
            results[name] = f"error: {exc}"
            continue
        added = 0
        for item in fetched:
            if not item.get("source_id"):
                continue
            exists = (
                db.query(Signal)
                .filter(Signal.source == item["source"], Signal.source_id == item["source_id"])
                .first()
            )
            if exists:
                continue
            db.add(Signal(**item))
            added += 1
        db.commit()
        results[name] = f"{added} new / {len(fetched)} fetched"
    return results
