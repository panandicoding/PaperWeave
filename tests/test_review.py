"""Author review must never silently change the manuscript."""
from tests import mock_llm
from tests.test_api import create_blank, get_paper, wait_segment_synced


def test_preview_is_read_only_then_accept_once(configured, client):
    pid = create_blank(client, "Review")
    sid = get_paper(client, pid)["segments"][-1]["id"]
    url = f"/api/segments/{sid}"
    client.patch(url, json={"side": "zh", "value": r"本研究使用 12 个样本 \cite{test}。"})
    before = wait_segment_synced(client, pid, sid)
    history = f"/api/papers/{pid}/revisions"
    old_history = client.get(history).get_json()
    body = {"action": "humanize", "side": "zh", "base_rev": before["rev"]}
    suggestion = client.post(url + "/rewrite/preview", json=body).get_json()
    assert suggestion["before"] == before["zh"] and suggestion["after"] != before["zh"]
    assert not suggestion["numbers_changed"]
    assert client.get(url).get_json()["segment"] == before
    assert client.get(history).get_json() == old_history
    accept = url + "/rewrite/accept"
    ticket = {"ticket": suggestion["ticket"]}
    assert client.post(accept, json={"ticket": "x" + suggestion["ticket"]}).status_code == 400
    assert client.post("/api/segments/other/rewrite/accept", json=ticket).status_code == 409
    assert client.get(url).get_json()["segment"] == before
    calls = len(mock_llm.REQUESTS)
    result = client.post(accept, json=ticket).get_json()
    assert result["segment"]["zh"] == suggestion["after"] and result["scheduled"]
    after = wait_segment_synced(client, pid, sid)
    assert after["en"] != before["en"] and len(mock_llm.REQUESTS) == calls + 1
    assert client.post(accept, json=ticket).status_code == 409
    assert client.get(url).get_json()["segment"] == after
    assert client.get(history).get_json() != old_history


def test_stale_preview_and_paused_sync(configured, client, monkeypatch):
    import engine
    client.post("/api/settings", json={"auto_sync": False})
    pid = create_blank(client)
    sid = get_paper(client, pid)["segments"][0]["id"]
    url = f"/api/segments/{sid}"
    monkeypatch.setattr(engine, "rewrite_segment", lambda *a, **k: {"text": "12 samples"})
    body = {"action": "concise", "side": "en"}
    proposal = client.post(url + "/rewrite/preview", json=body).get_json()
    assert proposal["numbers_changed"]
    client.patch(url, json={"side": "en", "value": "Changed by the author"})
    accept = url + "/rewrite/accept"
    assert client.post(accept, json={"ticket": proposal["ticket"]}).status_code == 409
    assert get_paper(client, pid)["paper"]["title"] == "Changed by the author"
    proposal = client.post(url + "/rewrite/preview", json=body).get_json()
    response = client.post(accept, json={"ticket": proposal["ticket"]}).get_json()
    assert not response["scheduled"] and response["segment"]["sync_state"] == "en_to_zh"
    assert get_paper(client, pid)["paper"]["title"] == "12 samples"


def test_review_note_lifecycle_and_backup(client):
    pid = create_blank(client)
    seg = get_paper(client, pid)["segments"][-1]
    url = f"/api/segments/{seg['id']}/note"
    body = {"text": "核对样本量 <script>", "version": 0}
    assert client.put(url, json={"text": "x" * 2001, "version": 0}).status_code == 400
    assert client.put(url, json=body).get_json()["version"] == 1
    assert client.put(url, json=body).status_code == 409
    current = get_paper(client, pid)["segments"][-1]
    assert current["meta"]["review_note"]["text"] == body["text"]
    assert current["rev"] == seg["rev"] and current["sync_state"] == seg["sync_state"]
    assert "核对样本量" in client.get(f"/api/papers/{pid}/export?format=json").get_data(as_text=True)
    assert "核对样本量" not in client.get(f"/api/papers/{pid}/export?format=txt").get_data(as_text=True)
    for version, resolved in [(1, True), (2, False)]:
        note = client.put(url, json={**body, "version": version, "resolved": resolved}).get_json()["note"]
        assert note["resolved"] == resolved
    assert client.put(url, json={"text": "", "version": 3}).get_json()["note"] is None
    assert "review_note" not in get_paper(client, pid)["segments"][-1]["meta"]
    assert client.put(url, json=body).status_code == 409
