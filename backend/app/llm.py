"""Provider-agnostic LLM wrapper.

One function to call a model, one to call it and parse JSON.
Switch providers with LLM_PROVIDER=anthropic|openai in .env.
"""
import json
import re

from .config import settings


class LLMError(Exception):
    pass


DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-4-6",
    "openai": "gpt-4o-mini",
}


def _model() -> str:
    return settings.llm_model or DEFAULT_MODELS.get(settings.llm_provider.lower(), "")


def complete(prompt: str, system: str = "", max_tokens: int = 2000) -> str:
    provider = settings.llm_provider.lower()
    if provider == "anthropic":
        return _anthropic(prompt, system, max_tokens)
    if provider == "openai":
        return _openai(prompt, system, max_tokens)
    raise LLMError(f"Unknown LLM_PROVIDER '{settings.llm_provider}'. Use 'anthropic' or 'openai'.")


def _anthropic(prompt: str, system: str, max_tokens: int) -> str:
    if not settings.anthropic_api_key:
        raise LLMError("ANTHROPIC_API_KEY is not set")
    import anthropic

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    kwargs = dict(model=_model(), max_tokens=max_tokens,
                  messages=[{"role": "user", "content": prompt}])
    if system:
        kwargs["system"] = system
    msg = client.messages.create(**kwargs)
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def _openai(prompt: str, system: str, max_tokens: int) -> str:
    if not settings.openai_api_key:
        raise LLMError("OPENAI_API_KEY is not set")
    from openai import OpenAI

    client = OpenAI(api_key=settings.openai_api_key)
    messages = ([{"role": "system", "content": system}] if system else [])
    messages.append({"role": "user", "content": prompt})
    resp = client.chat.completions.create(model=_model(), max_tokens=max_tokens, messages=messages)
    return resp.choices[0].message.content or ""


def complete_json(prompt: str, system: str = "", max_tokens: int = 2000):
    raw = complete(prompt, system, max_tokens).strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # fall back: take the outermost JSON object/array in the text
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start, end = raw.find(open_ch), raw.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(raw[start:end + 1])
            except json.JSONDecodeError:
                continue
    raise LLMError(f"Model did not return valid JSON. First 200 chars: {raw[:200]}")
