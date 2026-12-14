"""Provider-agnostic text embeddings for semantic matching and memory.

Anthropic has no embeddings API, so this supports OpenAI or Voyage.
If EMBEDDING_PROVIDER or its key is unset, embed() returns None and all
callers fall back to keyword matching. Nothing breaks without it.
"""
import httpx

from .config import settings

DEFAULT_MODELS = {"openai": "text-embedding-3-small", "voyage": "voyage-3.5-lite"}


def available() -> bool:
    p = settings.embedding_provider.lower()
    if p == "openai":
        return bool(settings.openai_api_key)
    if p == "voyage":
        return bool(settings.voyage_api_key)
    return False


def embed(texts: list[str]):
    """Returns a list of vectors, or None when no provider is configured."""
    if not texts:
        return []
    p = settings.embedding_provider.lower()
    model = settings.embedding_model or DEFAULT_MODELS.get(p, "")
    if p == "openai" and settings.openai_api_key:
        from openai import OpenAI

        client = OpenAI(api_key=settings.openai_api_key)
        resp = client.embeddings.create(model=model, input=texts)
        return [d.embedding for d in resp.data]
    if p == "voyage" and settings.voyage_api_key:
        resp = httpx.post(
            "https://api.voyageai.com/v1/embeddings",
            headers={"Authorization": f"Bearer {settings.voyage_api_key}"},
            json={"model": model, "input": texts},
            timeout=30,
        )
        resp.raise_for_status()
        return [d["embedding"] for d in resp.json()["data"]]
    return None


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0
