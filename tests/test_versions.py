"""End-to-end tests for manuscript versions and signed, selective rewriting."""
import pytest

import db
import engine
import sentence_review as review
from tests.test_api import create_blank, get_paper


def save(client, url, name="Before review"):
    res = client.post(url + "/snapshots", json={"name": name})
    assert res.status_code == 201
    return res.get_json()["snapshot"]["id"]


def restore(client, url, sid):
    current = client.get(url + "/snapshots").get_json()
    return client.post(f"{url}/snapshots/{sid}/restore", json={"fingerprint": current["fingerprint"]})


def test_rollback_and_undo(configured, client, monkeypatch):
    client.post("/api/settings", json={"auto_sync": False})
    pid = create_blank(client, "Version one", notes="Preferences")
    url = "/api/papers/" + pid
    seg = get_paper(client, pid)["segments"][-1]
    edit = "/api/segments/" + seg["id"]
    client.patch(edit, json={"side": "en", "value": "First."})
    client.patch(edit, json={"side": "zh", "value": "初稿。"})
    client.put(edit + "/note", json={"version": 0, "text": "private"})
    client.post(url + "/glossary", json={"en": "sample", "zh": "样本"})
    sid = save(client, url)
    info = client.get(url + "/snapshots").get_json()
    item = info["snapshots"][0]
    assert item["term_count"] == item["note_count"] == 1 and "payload" not in item
    client.patch(url, json={"title": "Version two", "notes": "New preferences"})
    client.post(url + "/glossary", json={"en": "sample", "zh": "样品"})
    client.patch(edit, json={"side": "en", "value": "Second."})
    client.put(edit + "/note", json={"version": 1, "text": "", "resolved": True})
    inserted = client.post(url + "/segments", json={"after_seq": 0}).get_json()["segment"]
    added = "/api/segments/" + inserted["id"]
    client.patch(added, json={"side": "zh", "value": "插入段落。"})
    monkeypatch.setattr(engine, "rewrite_segment", lambda *a, **kw: {"text": "Stale."})
    ticket = client.post(edit + "/rewrite/preview", json={"side": "en", "action": "concise"}).get_json()["ticket"]
    stale = client.post(f"{url}/snapshots/{sid}/restore", json={"fingerprint": info["fingerprint"]})
    assert stale.status_code == 409
    assert len(client.get(url + "/snapshots").get_json()["snapshots"]) == 1
    res = restore(client, url, sid)
    assert res.status_code == 200 and res.get_json()["backup"]["automatic"]
    now = get_paper(client, pid)
    assert now["paper"]["title"] == "Version one" and now["paper"]["notes"] == "Preferences"
    assert now["glossary"][0]["zh"] == "样本"
    block = now["segments"][-1]
    assert block["en"] == "First." and block["zh"] == "初稿。"
    assert block["meta"]["review_note"]["text"] == "private"
    assert client.get(added).status_code == 404
    assert client.post(edit + "/rewrite/accept", json={"ticket": ticket}).status_code == 409
    assert client.patch(edit, json={"side": "zh", "value": "stale", "restore_id": ""}).status_code == 409
    assert client.put(edit + "/note", json={"version": 2, "text": "stale"}).status_code == 409
    assert restore(client, url, res.get_json()["backup"]["id"]).status_code == 200
    after = get_paper(client, pid)
    assert after["segments"][1]["zh"] == "插入段落。"
    assert after["segments"][-1]["en"] == "Second."
    assert after["segments"][-1]["rev"] > block["rev"]
    assert after["glossary"][0]["zh"] == "样品"
    assert after["paper"]["title"] == "Version two"
    assert "private" not in client.get(url + "/export?format=json").get_data(as_text=True)


def test_snapshot_isolation_and_lifecycle(client, monkeypatch):
    import app
    pid = create_blank(client)
    url = "/api/papers/" + pid
    other = "/api/papers/" + create_blank(client)
    for bad in ["", "  ", None, "x" * 81]:
        assert client.post(url + "/snapshots", json={"name": bad}).status_code == 400
    sid = save(client, url)
    assert restore(client, other, sid).status_code == 404
    assert client.delete(f"{other}/snapshots/{sid}").status_code == 404
    assert client.get(f"{other}/export?format=docx&tracked=1&baseline={sid}").status_code == 404
    monkeypatch.setattr(app.coordinator, "active_job", lambda pid: {"status": "running"})
    assert restore(client, url, sid).status_code == 409
    assert client.delete(f"{url}/snapshots/{sid}").status_code == 200
    assert not client.get(url + "/snapshots").get_json()["snapshots"]
    sid = save(client, url)
    assert client.delete(url).status_code == 200
    with db.db() as conn:
        assert conn.execute("SELECT id FROM snapshots WHERE id=?", (sid,)).fetchone() is None


def test_rollback_atomic_and_hidden_blocks(client, monkeypatch):
    import snapshots
    pid = db.create_paper(title="Hidden", blocks=[
        {"kind": "locked", "text": r"\begin{document}", "meta": {"hidden": True}},
        {"kind": "paragraph", "text": "Visible", "sync_state": "translating", "sync_target": "zh"},
    ])
    url = "/api/papers/" + pid
    sid = save(client, url)
    client.patch(url, json={"title": "Changed"})
    original = snapshots.restore

    def broken(*args):
        original(*args)
        raise RuntimeError("simulate failed write")

    monkeypatch.setattr(snapshots, "restore", broken)
    assert restore(client, url, sid).status_code == 500
    assert get_paper(client, pid)["paper"]["title"] == "Changed"
    assert len(client.get(url + "/snapshots").get_json()["snapshots"]) == 1
    monkeypatch.setattr(snapshots, "restore", original)
    assert restore(client, url, sid).status_code == 200
    hidden, body = db.get_segments(pid, include_hidden=True)
    assert hidden["meta"]["hidden"] and hidden["en"] == r"\begin{document}"
    assert body["sync_state"] == "en_to_zh"


@pytest.mark.parametrize("before,after,count", [
    ("See Fig. 2 and Smith et al. (2021). A 3.14% gain. Done!", "See Fig. 2. A 4% gain. Done!", 3),
    ("文本含有 $x. y$。引文 [12]。“完成！”", "文本 $x. y$。参考 [12]。“完成！”", 3),
    ("We collect data and test it. Done.", "We collect data. We test it. Done.", 2),
    ("We collect data. We test it. Done.", "We collect data and test it. Done.", 2),
    ("First. Third.", "First. Second. Third.", 3),
    ("一。二。三。", "一。三。", 3),
])
def test_alignment(before, after, count):
    groups = review.groups(before, after)
    assert len(groups) == count
    assert "".join(g["before"] for g in groups) == before
    assert "".join(g["after"] for g in groups) == after
    assert review.select(before, after, [i for i, g in enumerate(groups) if g["changed"]])[0] == after


def test_sentence_acceptance_bound_to_ticket(configured, client, monkeypatch):
    client.post("/api/settings", json={"auto_sync": False})
    pid = create_blank(client)
    seg = get_paper(client, pid)["segments"][-1]
    url = "/api/segments/" + seg["id"]
    before = "We used 12 cases. We ran one test. Unchanged."
    after = "We analyzed 14 cases. We performed one test. Unchanged."
    client.patch(url, json={"side": "en", "value": before})
    monkeypatch.setattr(engine, "rewrite_segment", lambda *a, **kw: {"text": after})
    proposal = client.post(url + "/rewrite/preview", json={"side": "en", "action": "academic"}).get_json()
    assert proposal["groups"][0]["numbers_changed"]
    accept = url + "/rewrite/accept"
    for invalid in [None, True, [], [0, 0], [True], [2], [-1], ["1"], [9999]]:
        assert client.post(accept, json={"ticket": proposal["ticket"], "selected": invalid}).status_code == 400
    body = {"ticket": proposal["ticket"], "selected": [1], "text": "forged"}
    result = client.post(accept, json=body).get_json()
    assert result["segment"]["en"] == "We used 12 cases. We performed one test. Unchanged."
    assert client.post(accept, json=body).status_code == 409
    change = client.get(f"/api/papers/{pid}/revisions").get_json()["revisions"][0]
    assert change["meta"]["selected"] == [1] and change["meta"]["suggestion_count"] == 2


def test_partial_selection_must_keep_citations():
    before = "方法 [12]。结论。"
    after = "改进方法。验证结论 [12]。"
    for selection in ([0], [1]):
        with pytest.raises(ValueError):
            review.select(before, after, selection)
    assert review.select(before, after, [0, 1])[0] == after


def test_append_is_one_decision_and_letter_labels_end_sentences():
    groups = review.groups("First. Second.", "First. Second. Third.")
    assert [p["changed"] for p in groups] == [False, False, True]
    assert len(review.split("We chose A. Results follow.")) == 2
    assert len(review.split("J. Smith reported a gain. We confirmed it.")) == 2
    assert review.select("First. Second.", "Revised. Second. Third.", [2])[0] == "First. Second. Third."


def test_snapshot_comparison_is_read_only_and_maps_ids(client):
    pid = db.create_paper(title="Metrics", blocks=[
        {"en": "We used 20 samples.", "zh": "使用了 20 个样本。"},
        {"en": "Unchanged.", "zh": "未变。"},
        {"kind": "locked", "text": "hidden", "meta": {"hidden": True}},
    ])
    url = "/api/papers/" + pid
    seg = db.get_segments(pid)[0]
    edit = "/api/segments/" + seg["id"]
    sid = save(client, url)
    diff = f"{url}/snapshots/{sid}/compare"
    assert not client.get(diff).get_json()["changes"]
    client.patch(edit, json={"side": "en", "value": "We used 25 samples."})
    client.put(edit + "/note", json={"text": "Recheck data", "version": 0})
    client.patch(url, json={"venue": "Test venue"})
    client.post(url + "/glossary", json={"en": "sample", "zh": "样本"})
    inserted = client.post(url + "/segments", json={"after_seq": 0}).get_json()["segment"]
    other = save(client, url, "After")
    response = client.get(diff).get_json()
    result = response["changes"]
    assert [c["category"] for c in result] == ["text", "note", "text", "term", "info"]
    assert result[0]["fields"] == [{"key": "en", "before": seg["en"], "after": "We used 25 samples.", "numbers": True}]
    assert result[0]["selectable"] and result[0]["id"] == seg["id"]
    assert result[2]["action"] == "added" and not result[2]["selectable"]
    assert result[2]["id"] == inserted["id"]
    assert response["fingerprint"] == client.get(url + "/snapshots").get_json()["fingerprint"]
    client.patch(edit, json={"side": "en", "value": "Now 30 samples."})
    assert client.get(diff + "?against=" + other).get_json() == {"changes": result, "fingerprint": None}
    reverse = client.get(f"{url}/snapshots/{other}/compare?against={sid}").get_json()["changes"]
    assert any(r.get("action") == "removed" and not r["selectable"] for r in reverse)
    foreign = "/api/papers/" + create_blank(client)
    assert client.get(diff + "?against=" + save(client, foreign)).status_code == 404
    assert client.get(f"{foreign}/snapshots/{sid}/compare").status_code == 404
    assert len(client.get(url + "/snapshots").get_json()["snapshots"]) == 2


def test_selective_restore_atomic_no_sync_and_undo(client, monkeypatch):
    import app
    import snapshots
    pid = db.create_paper(title="Example", blocks=[
        {"en": "Original 1", "zh": "原文 1"}, {"en": "Original 2", "zh": "原文 2"},
        {"kind": "locked", "text": "locked"}, {"en": "hidden", "meta": {"hidden": True}}
    ])
    url = "/api/papers/" + pid
    sid = save(client, url)
    path = f"{url}/snapshots/{sid}"
    a, b, locked, hidden = db.get_segments(pid)
    edit = "/api/segments/" + a["id"]
    first = client.get(path + "/compare").get_json()["fingerprint"]
    client.patch(edit, json={"side": "en", "value": "New English"})
    client.patch(edit, json={"side": "zh", "value": "新中文"})
    client.patch("/api/segments/" + b["id"], json={"side": "en", "value": "Second"})
    client.put(edit + "/note", json={"text": "Retain me", "version": 0})
    client.post(url + "/glossary", json={"en": "term", "zh": "术语"})
    other = db.get_segments(create_blank(client))[0]["id"]
    before = db.get_segments(pid)
    fingerprint = client.get(path + "/compare").get_json()["fingerprint"]

    def apply(ids, fp=fingerprint):
        return client.post(path + "/restore-segments", json={"ids": ids, "fingerprint": fp, "en": "ignored"})

    assert apply([a["id"]], first).status_code == 409
    for bad in [None, "x", [], [False], [{}], [a["id"], a["id"]], [a["id"], other],
                [locked["id"]], [hidden["id"]]]:
        assert apply(bad).status_code == 400
    with monkeypatch.context() as m:
        m.setattr(app.coordinator, "active_job", lambda _: True)
        assert apply([a["id"]]).status_code == 409
    with monkeypatch.context() as m:
        original = snapshots.restore_selected

        def fail(*args):
            original(*args)
            raise RuntimeError("abort transaction")

        m.setattr(snapshots, "restore_selected", fail)
        assert apply([a["id"]]).status_code == 500
    assert db.get_segments(pid) == before
    assert len(client.get(url + "/snapshots").get_json()["snapshots"]) == 1
    monkeypatch.setattr(app.coordinator, "schedule_sync", lambda *_: pytest.fail("unexpected model sync"))
    result = apply([a["id"]]).get_json()
    assert result["count"] == 1 and result["backup"]["automatic"]
    restored = db.get_segments(pid)
    assert restored[1:] == before[1:]
    for key in ("en", "zh", "sync_state", "en_source", "zh_source"):
        assert restored[0][key] == a[key]
    assert restored[0]["meta"]["review_note"]["text"] == "Retain me"
    assert restored[0]["rev"] > before[0]["rev"]
    assert db.get_glossary(pid)[0]["zh"] == "术语"
    assert apply([a["id"]]).status_code == 409
    assert client.patch(edit, json={"side": "zh", "value": "stale", "restore_id": ""}).status_code == 409
    revisions = client.get(url + "/revisions").get_json()["revisions"]
    assert [r["action"] for r in revisions[:2]] == ["snapshot", "snapshot"]
    assert restore(client, url, result["backup"]["id"]).status_code == 200
    assert db.get_segment(a["id"])["en"] == "New English"


def test_multiple_selected_title_and_busy_state(client):
    pid = db.create_paper(title="First", blocks=[{"kind": "title", "en": "First"},
        {"en": "Baseline", "sync_state": "translating", "sync_target": "zh"}])
    url = "/api/papers/" + pid
    path = url + "/snapshots/" + save(client, url)
    title, body = db.get_segments(pid)
    client.patch(url, json={"title": "Second", "notes": "Keep my preference"})
    client.patch("/api/segments/" + body["id"], json={"side": "en", "value": "New"})
    fp = client.get(path + "/compare").get_json()["fingerprint"]
    res = client.post(path + "/restore-segments", json={"ids": [title["id"], body["id"]], "fingerprint": fp})
    assert res.get_json()["count"] == 2
    assert db.get_paper_row(pid)["title"] == "First"
    assert db.get_paper_row(pid)["notes"] == "Keep my preference"
    assert db.get_segment(body["id"])["sync_state"] == "en_to_zh"
