"""Provider metadata helpers (currently OpenCode Go's live model catalogue)."""
from __future__ import annotations

import time

import requests

OPENCODE_GO_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
OPENCODE_GO_MODELS_URL = "https://opencode.ai/inference/go/v1/models"
OPENCODE_GO_DEFAULT_MODEL = "deepseek-v4.1-flash"

# Curated snapshot of the OpenCode Go chat models (used when the public catalogue
# cannot be reached; the live endpoint stays authoritative and refreshes the list).
OPENCODE_GO_FALLBACK_MODELS = [
    {"id": "claude-haiku-5-5", "name": "Claude Haiku 5.5", "featured": True},
    {"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash 1214", "featured": True},
    {"id": "glm-5.3", "name": "GLM-5.3", "featured": True},
    {"id": "gpt-6-luna", "name": "GPT-6 Luna", "featured": True},
    {"id": "hy4-flash", "name": "Hy4 flash", "featured": True},
    {"id": "kimi-k3.1-pro", "name": "Kimi K3.1 Pro", "featured": True},
    {"id": "step-5", "name": "Step 5", "featured": True},
    {"id": "subq-savant-1.4-free", "name": "SubQ Savant 1.4 Free", "featured": True},
    {"id": "beam-contributor", "name": "Beam Contributor", "featured": False},
    {"id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro", "featured": False},
    {"id": "deepseek-v4.1-flash-fast", "name": "DeepSeek V4.1 Flash 1214 Fast", "featured": False},
    {"id": "gemini-4-argon", "name": "Gemini 4 Argon", "featured": False},
    {"id": "glm-5.3-flash", "name": "GLM-5.3-Flash", "featured": False},
    {"id": "glm-5.4", "name": "GLM-5.4", "featured": False},
    {"id": "gpt-5.6-luna", "name": "GPT-5.6 Luna", "featured": False},
    {"id": "grok-4.7", "name": "Grok 4.7", "featured": False},
    {"id": "hy4", "name": "Hy4", "featured": False},
    {"id": "iceman-contributor-free", "name": "Iceman Contributor Free", "featured": False},
    {"id": "kimi-k3", "name": "Kimi K3", "featured": False},
    {"id": "longcat-2.5", "name": "LongCat-2.5", "featured": False},
    {"id": "mimo-v2.6-flash", "name": "MiMo-V2.6-Flash", "featured": False},
    {"id": "mimo-v2.6-pro", "name": "MiMo-V2.6-Pro", "featured": False},
    {"id": "minimax-m3.1-flash", "name": "MiniMax M3.1 Flash", "featured": False},
    {"id": "minimax-m4", "name": "MiniMax M4", "featured": False},
    {"id": "minimax-m3", "name": "MiniMax-M3", "featured": False},
    {"id": "muse-ember-1.1", "name": "Muse Ember 1.1", "featured": False},
    {"id": "qwen3.7-plus", "name": "Qwen3.7 Plus", "featured": False},
    {"id": "qwen3.8-flash", "name": "Qwen3.8 Flash", "featured": False},
    {"id": "qwen3.8-max", "name": "Qwen3.8 Max", "featured": False},
    {"id": "qwen4-max", "name": "Qwen4 Max", "featured": False},
]

_CACHE: dict = {"ts": 0.0, "models": None, "source": "fallback"}
_CACHE_TTL = 600.0


def _model_sort_key(m: dict):
    return (not bool(m.get("featured")), str(m.get("name") or m.get("id") or "").lower())


def _fetch_opencode_go_models(timeout: float = 8.0) -> list[dict]:
    """Read OpenCode's public Go model catalogue (no API key needed)."""
    resp = requests.get(
        OPENCODE_GO_MODELS_URL,
        timeout=timeout,
        headers={"Accept": "application/json", "User-Agent": "PaperWeave/1.2"},
    )
    resp.raise_for_status()
    payload = resp.json()
    raw = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise ValueError("unexpected OpenCode Go models payload")
    models: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        typ = item.get("type")
        api = item.get("api") or {}
        if typ not in (None, "chat") and "chat-completions" not in (api if isinstance(api, dict) else {}):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid or mid in seen:
            continue
        # If a chat-completions endpoint is declared, it must be Go's OpenAI-compatible prefix.
        chat_api = api.get("chat-completions") if isinstance(api, dict) else None
        if isinstance(chat_api, dict):
            base = str(chat_api.get("base_url") or "").strip()
            if base and "opencode.ai/inference/go" not in base:
                continue
        go = item.get("go") or {}
        name = str(item.get("name") or mid).strip()
        seen.add(mid)
        models.append({"id": mid, "name": name, "featured": bool(go.get("featured")) if isinstance(go, dict) else False})
    if not models:
        raise ValueError("empty OpenCode Go model catalogue")
    models.sort(key=_model_sort_key)
    return models


def get_opencode_go_models(force: bool = False, ttl: float = _CACHE_TTL) -> dict:
    """Return the OpenCode Go chat-model list with a short-lived cache + fallback."""
    now = time.time()
    if (
        not force
        and _CACHE["models"] is not None
        and (now - float(_CACHE["ts"])) < ttl
    ):
        return {
            "provider": "opencode_go",
            "base_url": OPENCODE_GO_BASE_URL,
            "default_model": OPENCODE_GO_DEFAULT_MODEL,
            "models": [dict(m) for m in _CACHE["models"]],
            "source": _CACHE["source"],
        }
    try:
        models = _fetch_opencode_go_models()
        source = "live"
    except Exception:
        models = [dict(m) for m in OPENCODE_GO_FALLBACK_MODELS]
        models.sort(key=_model_sort_key)
        source = "fallback"
    _CACHE.update({"ts": time.time(), "models": [dict(m) for m in models], "source": source})
    return {
        "provider": "opencode_go",
        "base_url": OPENCODE_GO_BASE_URL,
        "default_model": OPENCODE_GO_DEFAULT_MODEL,
        "models": [dict(m) for m in models],
        "source": source,
    }


def reset_cache() -> None:
    _CACHE.update({"ts": 0.0, "models": None, "source": "fallback"})
