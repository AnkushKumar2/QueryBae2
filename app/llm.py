"""Thin wrapper around an OpenAI-compatible chat endpoint (Groq by default)."""
from openai import OpenAI

from . import config

_client = None


def available() -> bool:
    return bool(config.LLM_API_KEY)


def _get():
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=config.LLM_API_KEY,
            base_url=config.LLM_BASE_URL,
            max_retries=3,  # SDK backs off on 429 / 5xx
            timeout=60,
        )
    return _client


def chat(system: str, user: str, max_tokens: int = 1500) -> str:
    resp = _get().chat.completions.create(
        model=config.LLM_MODEL,
        temperature=0,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    return (resp.choices[0].message.content or "").strip()
