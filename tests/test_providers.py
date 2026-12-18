from __future__ import annotations

import llm
import providers
import settings as settings_mod


def test_opencode_go_fallback_catalogue(monkeypatch):
    providers.reset_cache()

    def boom(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(providers, "_fetch_opencode_go_models", boom)
    res = providers.get_opencode_go_models()
    assert res["source"] == "fallback"
    assert res["provider"] == "opencode_go"
    assert res["base_url"] == "https://opencode.ai/inference/go/openai/v1"
    assert res["default_model"] == "deepseek-v4.1-flash"
    ids = [m["id"] for m in res["models"]]
    assert "deepseek-v4.1-flash" in ids and len(ids) >= 20
    # Featured models are sorted before regular ones.
    featured_flags = [m["featured"] for m in res["models"]]
    assert featured_flags == sorted(featured_flags, reverse=True)
    assert res["models"][0]["featured"] is True
    # Second call inside TTL uses the cached result without calling the failing fetch again.
    res2 = providers.get_opencode_go_models()
    assert res2["source"] == "fallback" and len(res2["models"]) == len(res["models"])
    # Returned dicts are copies (mutating them must not poison the cache).
    res["models"][0]["name"] = "MUTATED"
    assert providers.get_opencode_go_models()["models"][0]["name"] != "MUTATED"
    providers.reset_cache()


def test_fetch_opencode_go_models_filters_and_sorts(monkeypatch):
    payload = {
        "object": "list",
        "data": [
            {"id": "zeta-chat", "name": "Zeta Chat", "type": "chat", "go": {"featured": False}},
            {"id": "emb-1", "name": "Embedding One", "type": "embedding"},
            {"id": "alpha-free", "name": "Alpha Free", "type": "chat", "go": {"featured": True}},
            {"id": "zeta-chat", "name": "Duplicate", "type": "chat"},
            {"id": "other-endpoint", "name": "Other", "type": "chat", "api": {"chat-completions": {"base_url": "https://other.example/v1"}}},
            {"id": "beta", "name": "Beta", "type": "chat", "api": {"chat-completions": {"base_url": "https://opencode.ai/inference/go/openai/v1"}}},
        ],
    }

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    calls = []

    def fake_get(url, timeout=None, headers=None):
        calls.append((url, timeout, headers))
        return FakeResp()

    monkeypatch.setattr(providers.requests, "get", fake_get)
    models = providers._fetch_opencode_go_models()
    assert [m["id"] for m in models] == ["alpha-free", "beta", "zeta-chat"]
    assert [m["featured"] for m in models] == [True, False, False]
    assert calls and calls[0][0] == "https://opencode.ai/inference/go/v1/models"
    assert calls[0][2]["User-Agent"].startswith("PaperWeave/")


def test_opencode_go_models_endpoint(client, monkeypatch):
    sample = {
        "provider": "opencode_go",
        "base_url": "https://opencode.ai/inference/go/openai/v1",
        "default_model": "deepseek-v4.1-flash",
        "models": [{"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash 1214", "featured": True}],
        "source": "live",
    }
    monkeypatch.setattr(providers, "get_opencode_go_models", lambda force=False, **kw: sample)
    r = client.get("/api/providers/opencode-go/models")
    assert r.status_code == 200
    data = r.get_json()
    assert data["provider"] == "opencode_go" and data["models"][0]["id"] == "deepseek-v4.1-flash"
    assert data["base_url"].endswith("/openai/v1")


def test_llm_prepare_sets_opencode_go_url_auth_and_session_header(monkeypatch):
    s = dict(settings_mod.DEFAULTS)
    s.update({"base_url": "https://opencode.ai/inference/go/openai/v1", "model": "deepseek-v4.1-flash", "api_key": "oc-test-key"})
    url, headers, model = llm._prepare(s)
    assert url == "https://opencode.ai/inference/go/openai/v1/chat/completions"
    assert headers["Authorization"] == "Bearer oc-test-key"
    assert headers["x-opencode-session"].startswith("pw-")
    assert model == "deepseek-v4.1-flash"
    # Session header is only sent to OpenCode Go, not to other providers.
    s2 = dict(s, base_url="https://api.deepseek.com/v1", model="deepseek-chat")
    url2, headers2, _ = llm._prepare(s2)
    assert url2 == "https://api.deepseek.com/v1/chat/completions"
    assert "x-opencode-session" not in headers2


def test_opencode_go_env_key_alias_lookup(monkeypatch):
    monkeypatch.delenv("PAPERWEAVE_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "oc-env-key-123")
    assert settings_mod._env_key("opencode_go") == "oc-env-key-123"
    monkeypatch.delenv("OPENCODE_GO_API_KEY", raising=False)
    monkeypatch.setenv("OPENCODE_API_KEY", "oc-primary-key")
    assert settings_mod._env_key("opencode_go") == "oc-primary-key"
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    assert settings_mod._env_key("opencode_go") == ""


def test_stream_decodes_utf8_when_sse_content_type_has_no_charset(mock_llm_server):
    """Gateways sending `text/event-stream` without charset must not yield mojibake."""
    s = dict(settings_mod.DEFAULTS)
    s.update({"base_url": mock_llm_server, "model": "mock-nocharset", "api_key": "sk-test-123"})
    messages = [
        {"role": "system", "content": "你是学术双语翻译引擎。"},
        {"role": "user", "content": "【当前段落——请翻译为 简体中文】\nHello world.\n\n再次强调：只输出译文"},
    ]
    deltas: list[str] = []
    text = llm.complete(messages, s, on_delta=deltas.append, stream=True)
    assert text == "【中文】Hello world.（测试译文）"
    assert "".join(deltas) == text
    assert "æ" not in text and "â" not in text and "\\x" not in text
