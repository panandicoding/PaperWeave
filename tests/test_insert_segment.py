from __future__ import annotations

import io


def _import_md(client):
    md = (
        "# Flow Paper\n\n"
        "## Introduction\n\n"
        "First paragraph.\n\n"
        "Second paragraph.\n\n"
        "## Method\n\n"
        "Method paragraph.\n"
    )
    r = client.post("/api/papers/import", data={
        "file": (io.BytesIO(md.encode("utf-8")), "flow.md"),
        "auto_translate": "false",
    }, content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    return r.get_json()["paper"]["id"]


def _paper(client, pid):
    return client.get(f"/api/papers/{pid}").get_json()


def test_insert_paragraph_after_segment_shifts_following_rows(client):
    pid = _import_md(client)
    d = _paper(client, pid)
    segs = d["segments"]
    assert [(s["seq"], s["kind"], s["en"][:16]) for s in segs] == [
        (0, "title", "Flow Paper"),
        (1, "heading", "Introduction"),
        (2, "paragraph", "First paragraph."),
        (3, "paragraph", "Second paragraph"),
        (4, "heading", "Method"),
        (5, "paragraph", "Method paragraph"),
    ]
    by_text = {s["en"][:18]: s for s in segs}
    first_id = by_text["First paragraph."]["id"]
    second_id = next(s["id"] for s in segs if s["en"].startswith("Second paragraph"))

    # Insert right after the first Introduction paragraph -> it must inherit the Introduction section.
    r = client.post(f"/api/papers/{pid}/segments", json={"after_seq": 2})
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    new_seg = body["segment"]
    assert new_seg["seq"] == 3 and new_seg["kind"] == "paragraph"
    assert new_seg["en"] == "" and new_seg["zh"] == "" and new_seg["sync_state"] == "synced"
    assert new_seg["section"] == "Introduction"
    updates = {u["id"]: u["seq"] for u in body["seq_updates"]}
    assert len(updates) == 3
    assert updates[second_id] == 4
    assert sorted(updates.values()) == [4, 5, 6]

    d = _paper(client, pid)
    assert [s["seq"] for s in d["segments"]] == [0, 1, 2, 3, 4, 5, 6]
    assert [s["en"][:16] for s in d["segments"]] == [
        "Flow Paper", "Introduction", "First paragraph.", "", "Second paragraph", "Method", "Method paragraph"
    ]
    assert d["segments"][4]["id"] == second_id and d["segments"][4]["seq"] == 4
    assert d["segments"][6]["section"] == "Method" and d["segments"][6]["seq"] == 6

    # Insert after a heading: the new empty paragraph inherits that heading's section.
    r = client.post(f"/api/papers/{pid}/segments", json={"after_seq": 1})
    assert r.status_code == 201
    body = r.get_json()
    assert body["segment"]["seq"] == 2 and body["segment"]["section"] == "Introduction"
    assert len(body["seq_updates"]) == 5  # everything after the heading shifts by one
    d = _paper(client, pid)
    assert [s["seq"] for s in d["segments"]] == list(range(8))
    assert d["segments"][2]["en"] == "" and d["segments"][2]["section"] == "Introduction"
    assert d["segments"][3]["en"] == "First paragraph."

    # Insert after the last paragraph (no following rows): no shifts, seq = max + 1.
    last_seq = max(s["seq"] for s in d["segments"])
    r = client.post(f"/api/papers/{pid}/segments", json={"after_seq": last_seq})
    assert r.status_code == 201
    body = r.get_json()
    assert body["segment"]["seq"] == last_seq + 1 and body["seq_updates"] == []

    # Append without after_seq still appends at the very end.
    r = client.post(f"/api/papers/{pid}/segments", json={})
    assert r.status_code == 201 and r.get_json()["segment"]["seq"] == last_seq + 2
    assert r.get_json()["seq_updates"] == []

    # Invalid anchors / values.
    assert client.post(f"/api/papers/{pid}/segments", json={"after_seq": 9999}).status_code == 404
    assert client.post(f"/api/papers/{pid}/segments", json={"after_seq": "abc"}).status_code == 400
    assert client.post(f"/api/papers/{pid}/segments", json={"after_seq": True}).status_code == 400
    assert client.post("/api/papers/nope/segments", json={"after_seq": 0}).status_code == 404

    # Titles and headings keep their seq; title remains first after all the insertions.
    d = _paper(client, pid)
    assert d["segments"][0]["kind"] == "title" and d["segments"][0]["seq"] == 0
    assert client.delete(f"/api/papers/{pid}").status_code == 200
