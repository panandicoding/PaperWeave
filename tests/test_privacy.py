"""Check data flow using synthetic values only. No network calls are needed."""
import json
import pytest
import llm
import settings


def test_local_boundary(client):
    assert client.get("/api/health", base_url="http://unexpected.invalid").status_code == 403
    for headers in ({"Origin": "null"}, {"Origin": "https://external.invalid"},
                    {"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://localhost:3000"}):
        assert client.post("/api/papers", headers=headers, json={}).status_code == 403
    assert client.get("/api/settings", headers={"Origin": "http://localhost"}).status_code == 200
    response = client.get("/api/health")
    assert "data_dir" not in response.get_json()
    assert response.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    for path in ["api/papers/../assets/settings.json", "api/papers/aaaaaaaaaaaa/assets/file.docx",
                 "api/papers/aaaaaaaaaaaa/assets/blocks/draft.html"]:
        assert client.get("/" + path).status_code == 404


def test_secret_does_not_follow_endpoint(client, configured):
    old = settings.load_settings()
    url = "https://gateway.invalid/v1"
    effective = settings.test_payload({"base_url": url})
    assert effective["api_key"] == ""
    assert settings.test_payload({"base_url": url, "api_key": "different"})["api_key"] == "different"
    assert client.post("/api/settings", json={"base_url": url}).status_code == 400
    assert settings.load_settings()["api_key"] == old["api_key"]
    assert client.post("/api/settings", json={"base_url": url, "clear_api_key": True}).status_code == 200
    assert not settings.load_settings()["api_key"]


def test_env_separation(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-example")
    monkeypatch.setenv("PAPERWEAVE_API_KEY", "independent-example")
    monkeypatch.setenv("PAPERWEAVE_BASE_URL", "https://gateway.invalid/v1")
    client.post("/api/settings", json={"base_url": "https://example.org", "provider": "openai", "clear_api_key": True})
    assert not settings.load_settings()["api_key"]
    client.post("/api/settings", json={"base_url": "https://api.openai.com/v1"})
    assert settings.load_settings()["api_key"] == "openai-example"
    client.post("/api/settings", json={"base_url": "https://gateway.invalid/v1"})
    assert settings.load_settings()["api_key"] == "independent-example"


@pytest.mark.parametrize("url", [
    "http://localhost.invalid/api", "http://127.0.0.10", "https://" + "user:password" + "@example.org",
    "https://example.org?token=example", "https://example.org/#secret", "https://[", "file:///tmp"
])
def test_bad_endpoint(client, url):
    for path in ("/api/settings", "/api/settings/test"):
        result = client.post(path, json={"base_url": url})
        assert result.status_code == 400 and url not in result.get_data(as_text=True)


def test_provider_error_body_private(monkeypatch):
    class Response:
        status_code = 400
        content = b'{"error":{"message":"private contents"}}'

    assert "private contents" not in llm._http_error(Response(), "model").message

    def redirect(*a, **kw):
        assert not kw["allow_redirects"]
        return type("Redirect", (), {"status_code": 307, "close": lambda self: None})()
    monkeypatch.setattr(llm.requests, "post", redirect)
    with pytest.raises(llm.LLMError, match="重定向"):
        llm._post("https://example.org", {}, {}, 1, False)


def test_clip_is_local_only(client, configured, monkeypatch):
    def nope(*a, **kw):
        pytest.fail("Clip should not call a model")

    monkeypatch.setattr(llm, "complete", nope)
    path = "/api/papers/clip"
    for payload in [{}, {"en": " "}, {"zh": ["invalid"]}, {"zh": "a" * 60001}]:
        assert client.post(path, json=payload).status_code == 400
    for payload, count in [
        ({"title": "测试", "zh": "第一段。\n\n第二段。"}, 2),
        ({"en": "One.\n\nTwo.", "zh": "一。二。"}, 1),
        ({"en": "One.\n\nTwo.", "zh": "一。\n\n二。"}, 2),
    ]:
        result = client.post(path, json=payload)
        assert result.status_code == 201
        data = client.get("/api/papers/" + result.get_json()["paper_id"]).get_json()
        assert len(data["segments"]) == count + 1 and not data["job"]
        assert "\n\n".join(s["zh"] for s in data["segments"][1:]) == payload["zh"]
        assert "api_key" not in json.dumps(data)
