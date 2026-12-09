"""Local language model through Ollama (free, open source, runs on this machine; nothing leaves it).

Default model: granite4:micro (IBM Granite 4, Apache 2.0). Set OLLAMA_URL / OLLAMA_MODEL to change
it (e.g. ``OLLAMA_MODEL=qwen3:4b``), or ASSISTANT_LLM=off to always use the built-in template
writer. When the model is not available the assistant still works: rules understand the question and
templates write the answer.

``"think": False`` is sent on every request. Granite 4 ignores it (Ollama discards unknown
top-level keys for models that lack the feature). For reasoning models such as qwen3, it suppresses
the chain-of-thought preamble so answers arrive faster and do not wrap the JSON output in thinking
tokens.
"""

from __future__ import annotations

import json
import os
import time

import httpx

from .. import config

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "granite4:micro")
_status: dict = {"checked": 0.0, "ok": False}


class LLMUnavailable(RuntimeError):
    pass


def enabled() -> bool:
    return os.environ.get("ASSISTANT_LLM", "on").lower() not in ("off", "0", "false") and not config.offline()


def available() -> bool:
    """Is Ollama up with the model pulled? Cached for 60 s."""
    if not enabled():
        return False
    if time.monotonic() - _status["checked"] < 60:
        return _status["ok"]
    try:
        tags = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=2.0).json()
        names = {m.get("name") for m in tags.get("models", [])}
        ok = OLLAMA_MODEL in names or f"{OLLAMA_MODEL}:latest" in names
    except (httpx.HTTPError, ValueError):
        ok = False
    _status.update(checked=time.monotonic(), ok=ok)
    return ok


def chat(messages: list[dict], schema: dict | None = None, temperature: float = 0.2, timeout: float = 60.0,
         max_tokens: int = 400) -> str:
    """One chat turn. Pass a JSON schema whenever possible: structured output constrains generation
    and keeps answers short and fast regardless of the model.

    ``"think": False`` is sent on every call so that reasoning models (qwen3, etc.) skip the
    chain-of-thought preamble. Granite 4 ignores it.
    """
    if not available():
        raise LLMUnavailable("the local model is not available")
    # "think": False suppresses the chain-of-thought preamble on reasoning models such as qwen3.
    # Granite 4 ignores it (Ollama discards unknown top-level keys for models that lack the feature),
    # so it is safe to send unconditionally.
    body = {"model": OLLAMA_MODEL, "messages": messages, "stream": False, "think": False,
            "options": {"temperature": temperature, "num_ctx": 4096, "num_predict": max_tokens}}
    if schema:
        body["format"] = schema
    try:
        r = httpx.post(f"{OLLAMA_URL}/api/chat", json=body, timeout=timeout)
        r.raise_for_status()
        return r.json()["message"]["content"].strip()
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise LLMUnavailable(str(exc)) from exc


def chat_json(messages: list[dict], schema: dict, **kw) -> dict:
    text = chat(messages, schema=schema, **kw)
    try:
        return json.loads(text)
    except ValueError as exc:
        raise LLMUnavailable("the model did not return JSON") from exc
