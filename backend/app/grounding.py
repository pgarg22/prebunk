"""Evidence retrieval for grounded prebunk briefs.

Two sources: Google's free Fact Check Tools API (needs FACTCHECK_API_KEY,
can be the same Google Cloud key as YouTube with the API enabled) and the
text of the cluster's own news-signal URLs. Both fail soft: no key or a
fetch error just means less evidence, never a broken brief.
"""
import httpx
from bs4 import BeautifulSoup

from .config import settings

FACTCHECK_URL = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
HEADERS = {"User-Agent": "PrebunkDesk/0.1 (nonprofit disinformation research tool)"}
MAX_FACTCHECKS = 5
MAX_PAGES = 3
PAGE_EXCERPT_CHARS = 1500


def gather(cluster, signals) -> dict:
    evidence = {"factchecks": [], "pages": []}

    if settings.factcheck_api_key:
        try:
            resp = httpx.get(
                FACTCHECK_URL,
                params={"query": cluster.title[:120], "key": settings.factcheck_api_key,
                        "pageSize": MAX_FACTCHECKS},
                timeout=15,
            )
            resp.raise_for_status()
            for claim in resp.json().get("claims", [])[:MAX_FACTCHECKS]:
                review = (claim.get("claimReview") or [{}])[0]
                evidence["factchecks"].append({
                    "claim": claim.get("text", ""),
                    "rating": review.get("textualRating", ""),
                    "publisher": review.get("publisher", {}).get("name", ""),
                    "url": review.get("url", ""),
                })
        except Exception:
            pass

    news_urls = [s.url for s in signals if s.url and s.source == "rss"][:MAX_PAGES]
    for url in news_urls:
        try:
            r = httpx.get(url, headers=HEADERS, timeout=15, follow_redirects=True)
            r.raise_for_status()
            text = BeautifulSoup(r.text, "html.parser").get_text(" ", strip=True)
            evidence["pages"].append({"url": url, "excerpt": text[:PAGE_EXCERPT_CHARS]})
        except Exception:
            continue

    return evidence
