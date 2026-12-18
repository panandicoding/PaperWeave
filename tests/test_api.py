from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

import pytest

from tests import mock_llm


def wait_for(fn, timeout=10.0, interval=0.05, desc="condition"):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {desc}; last={last!r}")


def get_paper(client, pid):
    r = client.get(f"/api/papers/{pid}")
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def seg_by_seq(client, pid, seq):
    d = get_paper(client, pid)
    return next(s for s in d["segments"] if s["seq"] == seq)


def create_blank(client, title="Test Paper", **kw):
    body = {"title": title, "authors": "A. Author", "venue": "Test Venue", "status": "draft", "notes": "", **kw}
    r = client.post("/api/papers", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["paper"]["id"]


def wait_segment_synced(client, pid, seg_id, timeout=10.0):
    def check():
        r = client.get(f"/api/segments/{seg_id}")
        s = r.get_json()["segment"]
        return s if s["sync_state"] in ("synced", "error") else None
    return wait_for(check, timeout=timeout, desc="segment sync")


def wait_job_done(client, job_id, timeout=15.0):
    def check():
        r = client.get(f"/api/jobs/{job_id}")
        if r.status_code != 200:
            return None
        j = r.get_json()["job"]
        return j if j["status"] != "running" else None
    return wait_for(check, timeout=timeout, desc="job completion")


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def test_settings_roundtrip_test_endpoint_and_key_handling(client, mock_llm_server):
    # Remote provider without a key is NOT configured and must not call the network.
    r = client.post("/api/settings", json={
        "provider": "openai", "base_url": "https://api.openai.com/v1", "model": "gpt-x",
        "clear_api_key": True, "auto_sync": True,
    })
    assert r.status_code == 200
    pub = r.get_json()
    assert pub["configured"] is False and pub["has_api_key"] is False
    assert "api_key" not in pub

    # Testing an unsaved form config works without persisting it.
    r = client.post("/api/settings/test", json={"base_url": mock_llm_server, "model": "mock-translator", "api_key": "sk-form-123"})
    assert r.status_code == 200, r.get_json()
    res = r.get_json()
    assert res["ok"] is True and res["reply"] == "OK" and res["latency_ms"] >= 0 and res["model"] == "mock-translator"
    assert client.get("/api/settings").get_json()["configured"] is False

    # Save a key; the API only exposes a masked hint.
    r = client.post("/api/settings", json={
        "provider": "custom", "base_url": mock_llm_server, "model": "mock-translator", "api_key": "mock7654",
        "temperature": 0.3, "concurrency": 2, "sync_delay_ms": 350, "auto_sync": True,
    })
    assert r.status_code == 200
    pub = r.get_json()
    assert pub["configured"] is True and pub["has_api_key"] is True
    assert pub["api_key_hint"].endswith("7654") and pub["api_key_hint"].startswith("••••")
    assert "api_key" not in pub and "mock7654" not in json.dumps(pub)
    key_file = Path(os.environ["PAPERWEAVE_DATA"]) / "settings.json"
    assert key_file.exists() and "mock7654" in key_file.read_text(encoding="utf-8")

    # Saved key is used by the test endpoint when the form leaves the key blank.
    r = client.post("/api/settings/test", json={"base_url": mock_llm_server, "model": "mock-translator"})
    assert r.status_code == 200 and r.get_json()["ok"] is True

    # Saving unrelated fields without an api_key keeps the stored key.
    r = client.post("/api/settings", json={"temperature": 0.35})
    assert r.status_code == 200 and r.get_json()["has_api_key"] is True and r.get_json()["temperature"] == 0.35

    # Invalid values are clamped / validated.
    r = client.post("/api/settings", json={"concurrency": 999, "sync_delay_ms": 1, "context_paragraphs": -3, "temperature": 5, "style_preset": "nope"})
    pub = r.get_json()
    assert pub["concurrency"] == 6 and pub["sync_delay_ms"] == 250 and pub["context_paragraphs"] == 0 and pub["temperature"] == 1.2
    assert pub["style_preset"] == "topconf"

    # Connection failure surfaces a friendly error.
    r = client.post("/api/settings/test", json={"base_url": "http://127.0.0.1:5998/v1", "model": "mock-translator", "api_key": "sk-x"})
    assert r.status_code == 502 and r.get_json()["code"] == "test_failed"

    # Clearing the key leaves a remote provider unconfigured.
    r = client.post("/api/settings", json={"base_url": "https://api.openai.com/v1", "model": "gpt-x", "clear_api_key": True})
    assert r.get_json()["configured"] is False and r.get_json()["has_api_key"] is False


# ---------------------------------------------------------------------------
# Blank paper, auto sync, revisions, metadata, duplicate & delete
# ---------------------------------------------------------------------------

def test_blank_paper_bidirectional_auto_sync_metadata_duplicate_delete(configured, client):
    r = client.post("/api/papers", json={"title": "Live Sync Paper", "authors": "Ada Lovelace", "venue": "Venue X", "status": "draft", "notes": "keep it short"})
    assert r.status_code == 201
    pid = r.get_json()["paper"]["id"]
    assert r.get_json()["paper"]["stats"]["total"] == 1  # title has content
    d = get_paper(client, pid)
    assert [s["kind"] for s in d["segments"]] == ["title", "paragraph"]
    assert d["segments"][0]["sync_state"] == "untranslated" and d["segments"][0]["sync_target"] == "zh"

    # Reference data for the returned paper id / segment IDs.
    seg0 = d["segments"][1]
    assert seg0["seq"] == 1 and seg0["en"] == ""

    # --- edit Chinese -> automatic English ---
    zh = "我们研究引用忠实性，并保留 \\cite{smith2024} 与公式 $x^2$。"
    r = client.patch(f"/api/segments/{seg0['id']}", json={"side": "zh", "value": zh})
    assert r.status_code == 200
    out = r.get_json()
    assert out["changed"] is True and out["scheduled"] is True
    assert out["segment"]["sync_state"] == "zh_to_en" and out["segment"]["sync_target"] == "en"
    assert out["segment"]["rev"] == 2
    synced = wait_segment_synced(client, pid, seg0["id"])
    assert synced["sync_state"] == "synced" and synced["warn"] is None and synced["error"] is None
    assert synced["en"].startswith("[EN] ") and synced["en"].endswith("[mock translation]")
    assert r"\cite{smith2024}" in synced["en"] and "$x^2$" in synced["en"]
    assert synced["zh"] == zh
    assert any(req["body"].get("stream") is True for req in mock_llm.REQUESTS)
    sent = [req for req in mock_llm.REQUESTS if "学术双语翻译引擎" in req["body"]["messages"][0]["content"]]
    assert sent and sent[-1]["body"]["model"] == "mock-translator"
    assert sent[-1]["body"]["messages"][0]["content"].count("受保护片段") >= 1

    # --- edit English directly -> automatic Chinese ---
    en2 = "We directly edit the English side and expect Chinese to follow."
    r = client.patch(f"/api/segments/{seg0['id']}", json={"side": "en", "value": en2})
    assert r.status_code == 200
    out = r.get_json()
    assert out["segment"]["sync_state"] == "en_to_zh" and out["segment"]["sync_target"] == "zh"
    assert out["scheduled"] is True
    synced = wait_segment_synced(client, pid, seg0["id"])
    assert synced["sync_state"] == "synced" and synced["en"] == en2
    assert synced["zh"] == f"【中文】{en2}（测试译文）"

    # Revision history includes manual edits and automatic translations, newest first.
    r = client.get(f"/api/papers/{pid}/revisions?segment_id={seg0['id']}&limit=20")
    revs = r.get_json()["revisions"]
    actions = [(x["action"], x["side"]) for x in revs]
    assert ("manual", "en") in actions and ("translate", "zh") in actions
    assert ("manual", "zh") in actions and ("translate", "en") in actions
    assert revs[0]["action"] in ("translate", "manual") and revs[0]["segment_seq"] == 1
    manual_en = next(x for x in revs if x["action"] == "manual" and x["side"] == "en")
    assert manual_en["prev"] == synced["en_source"] or manual_en["prev"].startswith("[EN]")
    assert manual_en["next"] == en2

    # No-op patch does not bump revision or schedule work.
    r = client.patch(f"/api/segments/{seg0['id']}", json={"side": "en", "value": en2})
    assert r.status_code == 200 and r.get_json()["changed"] is False

    # --- edit metadata: title updates title block and auto-translates it ---
    r = client.patch(f"/api/papers/{pid}", json={
        "title": "A Brand New Title", "authors": "Grace Hopper", "venue": "ACL 2027", "status": "review",
        "notes": "prefer concise prose",
    })
    assert r.status_code == 200
    body = r.get_json()
    assert body["paper"]["title"] == "A Brand New Title" and body["paper"]["status"] == "review"
    assert body["paper"]["authors"] == "Grace Hopper" and body["paper"]["venue"] == "ACL 2027"
    assert body["paper"]["notes"] == "prefer concise prose"
    ts = body["title_segment"]
    assert ts["en"] == "A Brand New Title" and ts["sync_state"] == "untranslated" and ts["sync_target"] == "zh"
    title_synced = wait_for(lambda: (lambda s: s if s["sync_state"] == "synced" else None)(seg_by_seq(client, pid, 0)), timeout=8, desc="title sync")
    assert title_synced["zh"].startswith("【中文】A Brand New Title")
    assert get_paper(client, pid)["paper"]["title"] == "A Brand New Title"

    # Invalid status rejected; unknown paper 404.
    assert client.patch(f"/api/papers/{pid}", json={"status": "bogus"}).status_code == 400
    assert client.patch("/api/papers/doesnotexist", json={"title": "x"}).status_code == 404
    assert client.get("/api/papers/doesnotexist").status_code == 404

    # --- add paragraph & English -> zh ---
    r = client.post(f"/api/papers/{pid}/segments")
    assert r.status_code == 201
    newseg = r.get_json()["segment"]
    assert newseg["seq"] == 2 and newseg["sync_state"] == "synced" and newseg["en"] == "" and newseg["zh"] == ""
    r = client.patch(f"/api/segments/{newseg['id']}", json={"side": "en", "value": "Only English was typed here."})
    assert r.status_code == 200 and r.get_json()["scheduled"] is True
    s2 = wait_segment_synced(client, pid, newseg["id"])
    assert s2["zh"] == "【中文】Only English was typed here.（测试译文）"

    # --- stats reflect synced content & revisions ---
    r = client.get("/api/papers")
    listed = next(p for p in r.get_json()["papers"] if p["id"] == pid)
    st = listed["stats"]
    assert st["total"] == 3 and st["synced"] == 3 and st["pending"] == 0 and st["errors"] == 0
    assert st["polished"] >= 2 and st["edited_en"] >= 1
    assert st["words_en"] > 0 and st["chars_zh"] > 0 and 0 <= st["ai_score"] <= 100

    # --- duplicate copies segments & glossary, delete cascades ---
    r = client.post(f"/api/papers/{pid}/duplicate")
    assert r.status_code == 201
    copy_id = r.get_json()["paper"]["id"]
    assert copy_id != pid and r.get_json()["paper"]["title"].endswith("（副本）")
    copy = get_paper(client, copy_id)
    assert len(copy["segments"]) == len(get_paper(client, pid)["segments"])
    copy_added = next(x for x in copy["segments"] if x["seq"] == 2)
    assert copy_added["zh"] == s2["zh"]
    r = client.delete(f"/api/papers/{copy_id}")
    assert r.status_code == 200 and client.get(f"/api/papers/{copy_id}").status_code == 404
    assert client.delete("/api/papers/doesnotexist").status_code == 404

    # Deleting the original makes exports and segments unreachable.
    r = client.delete(f"/api/papers/{pid}")
    assert r.status_code == 200
    assert client.get("/api/papers/" + pid).status_code == 404
    assert client.get("/api/papers/" + pid + "/export?format=docx&lang=en").status_code == 404
    assert not (Path(os.environ["PAPERWEAVE_DATA"]) / "uploads" / pid).exists()


# ---------------------------------------------------------------------------
# Batch job, paused auto-sync, cancellation
# ---------------------------------------------------------------------------

def test_batch_translation_manual_mode_and_cancel(configured, client):
    # Pause automatic sync, keep the stored key (omitted in payload).
    r = client.post("/api/settings", json={"auto_sync": False, "concurrency": 2})
    assert r.status_code == 200 and r.get_json()["auto_sync"] is False and r.get_json()["configured"] is True
    pid = create_blank(client, "Batch Paper")
    p = get_paper(client, pid)
    title_id = p["segments"][0]["id"]
    # Make title pending target zh (blank-paper title starts as untranslated already).
    assert p["segments"][0]["sync_state"] == "untranslated"
    ids = []
    for text in ("第一段中文，用于批量翻译。", "第二段中文，也用于批量翻译。"):
        r = client.post(f"/api/papers/{pid}/segments")
        sid = r.get_json()["segment"]["id"]
        ids.append(sid)
        r = client.patch(f"/api/segments/{sid}", json={"side": "zh", "value": text})
        assert r.status_code == 200
        j = r.get_json()
        assert j["changed"] is True and j["scheduled"] is False
        assert j["segment"]["sync_state"] == "zh_to_en"
    time.sleep(0.55)  # no auto translation should happen in paused mode
    assert len([q for q in mock_llm.REQUESTS if "学术双语翻译引擎" in q["body"]["messages"][0]["content"]]) == 0
    for sid in ids:
        assert client.get(f"/api/segments/{sid}").get_json()["segment"]["en"] == ""

    # Batch starts a job covering the pending title + two paragraphs.
    r = client.post(f"/api/papers/{pid}/translate")
    assert r.status_code == 202, r.get_json()
    job = r.get_json()["job"]
    assert job["total"] == 3 and job["status"] == "running" and job["paper_id"] == pid
    done = wait_job_done(client, job["id"])
    assert done["status"] == "done" and done["done"] == 3 and done["failed"] == 0 and done["percent"] == 100
    for sid in ids:
        s = client.get(f"/api/segments/{sid}").get_json()["segment"]
        assert s["sync_state"] == "synced" and s["en"].startswith("[EN] ")
    t = client.get(f"/api/segments/{title_id}").get_json()["segment"]
    assert t["sync_state"] == "synced" and t["zh"].startswith("【中文】Batch Paper")
    # A second batch with nothing pending is a no-op.
    r = client.post(f"/api/papers/{pid}/translate")
    assert r.status_code == 200 and r.get_json()["job"] is None

    # --- cancel a slow job ---
    r = client.post(f"/api/papers/{pid}/segments")
    sid3 = r.get_json()["segment"]["id"]
    slow_text = "[MOCK_SLOW] " + "很长的中文段落用于测试取消任务。" * 16
    r = client.patch(f"/api/segments/{sid3}", json={"side": "zh", "value": slow_text})
    assert r.status_code == 200 and r.get_json()["scheduled"] is False
    r = client.post(f"/api/papers/{pid}/translate")
    assert r.status_code == 202
    job2 = r.get_json()["job"]
    assert job2["total"] == 1
    time.sleep(0.02)  # cancel almost immediately to stress the start/cancel race
    r = client.post(f"/api/jobs/{job2['id']}/cancel")
    assert r.status_code == 200
    cancelled = wait_job_done(client, job2["id"], timeout=8)
    assert cancelled["status"] == "cancelled" and cancelled["done"] < cancelled["total"] or cancelled["status"] == "cancelled"
    time.sleep(0.25)
    s3 = client.get(f"/api/segments/{sid3}").get_json()["segment"]
    assert s3["sync_state"] in ("zh_to_en", "error") and s3["en"] == ""
    assert s3["sync_state"] != "translating"
    assert client.post("/api/jobs/nope/cancel").status_code == 404
    assert client.get("/api/jobs/nope").status_code == 404

    # Manual sync of the cancelled paragraph can be run on demand and succeeds.
    r = client.post(f"/api/segments/{sid3}/sync")
    assert r.status_code == 200
    s3 = wait_segment_synced(client, pid, sid3, timeout=25)
    assert s3["sync_state"] == "synced" and s3["en"].startswith("[EN] [MOCK_SLOW]")

    # Restore auto sync for later tests.
    client.post("/api/settings", json={"auto_sync": True})
    assert client.delete(f"/api/papers/{pid}").status_code == 200


# ---------------------------------------------------------------------------
# Rewrite, glossary, revisions restore, errors & protected tokens
# ---------------------------------------------------------------------------

def test_rewrite_glossary_and_restore(configured, client):
    pid = create_blank(client, "Rewrite Paper")
    r = client.post(f"/api/papers/{pid}/segments")
    sid = r.get_json()["segment"]["id"]
    zh = r"本文使用 \cite{a2024} 研究 $x^2$ 的影响。"
    r = client.patch(f"/api/segments/{sid}", json={"side": "zh", "value": zh})
    assert r.status_code == 200 and r.get_json()["scheduled"] is True
    s = wait_segment_synced(client, pid, sid)
    rev0 = s["rev"]
    assert s["zh"] == zh and s["en"].startswith("[EN] ")

    # Stale base_rev is rejected without calling the model.
    n_before = len(mock_llm.REQUESTS)
    r = client.post(f"/api/segments/{sid}/rewrite", json={"side": "zh", "action": "humanize", "intensity": "standard", "base_rev": 1})
    assert r.status_code == 409 and r.get_json()["code"] == "rev_conflict"
    assert len(mock_llm.REQUESTS) == n_before

    # Humanize zh; response is pending sync to English and auto sync completes.
    r = client.post(f"/api/segments/{sid}/rewrite", json={"side": "zh", "action": "humanize", "intensity": "standard", "base_rev": rev0})
    assert r.status_code == 200, r.get_json()
    out = r.get_json()
    assert out["unchanged"] is False and out["action"] == "humanize"
    assert out["segment"]["sync_state"] == "zh_to_en" and out["segment"]["sync_target"] == "en"
    assert "标准人工化" in out["segment"]["zh"] and out["segment"]["rev"] == rev0 + 1
    assert r"\cite{a2024}" in out["segment"]["zh"] and "$x^2$" in out["segment"]["zh"]
    s = wait_segment_synced(client, pid, sid)
    assert s["sync_state"] == "synced" and s["en"].startswith("[EN] ") and "标准人工化" in s["en"]
    revs = client.get(f"/api/papers/{pid}/revisions?segment_id={sid}").get_json()["revisions"]
    assert any(x["action"] == "humanize" and x["side"] == "zh" and x["meta"].get("intensity") == "standard" for x in revs)
    assert revs[0]["action"] == "translate" and revs[0]["side"] == "en"
    humanize_rev = next(x for x in revs if x["action"] == "humanize")
    old_zh = humanize_rev["prev"]
    assert old_zh == zh

    # Restore the zh humanize revision: zh returns to its previous text, then en resyncs.
    r = client.post(f"/api/revisions/{humanize_rev['id']}/restore")
    assert r.status_code == 200, r.get_json()
    restored = r.get_json()["segment"]
    assert restored["zh"] == zh and restored["sync_state"] == "zh_to_en" and restored["sync_target"] == "en"
    assert r.get_json()["scheduled"] is True
    s = wait_segment_synced(client, pid, sid)
    assert s["zh"] == zh and s["en"].startswith("[EN] ") and "标准人工化" not in s["zh"]
    revs = client.get(f"/api/papers/{pid}/revisions?segment_id={sid}").get_json()["revisions"]
    assert revs[0]["action"] == "translate" and revs[0]["side"] == "en"
    newest_restore = next(x for x in revs if x["action"] == "restore")
    assert newest_restore["side"] == "zh" and newest_restore["meta"]["restored_from"] == humanize_rev["id"]
    # Restoring a revision whose "before" value already equals the current text is a no-op (409).
    client.patch(f"/api/segments/{sid}", json={"side": "zh", "value": zh})
    wait_segment_synced(client, pid, sid)
    r = client.post(f"/api/revisions/{humanize_rev['id']}/restore")
    assert r.status_code == 409
    assert client.post("/api/revisions/999999/restore").status_code == 404

    # Quick polish and custom actions on English side.
    s = client.get(f"/api/segments/{sid}").get_json()["segment"]
    en_before = s["en"]
    r = client.post(f"/api/segments/{sid}/rewrite", json={"side": "en", "action": "concise", "base_rev": s["rev"]})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["segment"]["en"].startswith(en_before) and "[mock polished]" in r.get_json()["segment"]["en"] or "[mock revised]" in r.get_json()["segment"]["en"]
    s = wait_segment_synced(client, pid, sid)
    assert s["sync_state"] == "synced" and "（测试译文）" in s["zh"] or "【中文】" in s["zh"]
    # Restore previous zh so the Chinese is valid; then test custom rewrite.
    s = client.get(f"/api/segments/{sid}").get_json()["segment"]
    r = client.post(f"/api/segments/{sid}/rewrite", json={"side": "zh", "action": "custom", "instruction": "减少被动语态", "base_rev": s["rev"]})
    assert r.status_code == 200, r.get_json()
    assert "（按要求改写）" in r.get_json()["segment"]["zh"]
    s = wait_segment_synced(client, pid, sid)
    assert s["sync_state"] == "synced"
    # Validation errors.
    assert client.post(f"/api/segments/{sid}/rewrite", json={"side": "zh", "action": "custom", "instruction": "  ", "base_rev": s["rev"]}).status_code == 400
    assert client.post(f"/api/segments/{sid}/rewrite", json={"side": "zh", "action": "bogus", "base_rev": s["rev"]}).status_code == 400
    # English-side re-sync to Chinese (the mock zh output is Chinese-tagged).
    r = client.post(f"/api/segments/{sid}/rewrite", json={"side": "en", "action": "academic", "base_rev": s["rev"]})
    assert r.status_code == 200
    s2 = wait_segment_synced(client, pid, sid)
    assert s2["sync_state"] == "synced" and s2["en"].endswith("[mock revised]")

    # --- glossary CRUD ---
    r = client.post(f"/api/papers/{pid}/glossary", json={"en": "Evidence Span", "zh": "证据片段", "note": "核心术语"})
    assert r.status_code == 201 and len(r.get_json()["glossary"]) == 1
    gid = r.get_json()["glossary"][0]["id"]
    # Same English term in different case updates instead of duplicating.
    r = client.post(f"/api/papers/{pid}/glossary", json={"en": "evidence span", "zh": "证据区间", "note": "更新"})
    g = r.get_json()["glossary"]
    assert len(g) == 1 and g[0]["zh"] == "证据区间" and g[0]["note"] == "更新" and g[0]["id"] == gid
    assert client.post(f"/api/papers/{pid}/glossary", json={"en": "", "zh": "空"}).status_code == 400
    r = client.delete(f"/api/glossary/{gid}")
    assert r.status_code == 200 and r.get_json()["glossary"] == []
    assert client.delete(f"/api/glossary/{gid}").status_code == 404

    # --- extract glossary with the model ---
    r = client.post(f"/api/papers/{pid}/glossary/extract")
    assert r.status_code == 200, r.get_json()
    added = [t["en"] for t in r.get_json()["added"]]
    assert "audit protocol" in added and "adjudication round" in added
    assert "evidence span" in added  # existing was deleted above
    r2 = client.post(f"/api/papers/{pid}/glossary/extract")
    assert r2.status_code == 200 and r2.get_json()["added"] == []
    # Word-level glossary context is passed into the next translation request.
    r = client.patch(f"/api/segments/{sid}", json={"side": "zh", "value": "这是一段关于 audit protocol 的中文。"})
    assert r.status_code == 200
    s = wait_segment_synced(client, pid, sid)
    tr = [q for q in mock_llm.REQUESTS if "学术双语翻译引擎" in q["body"]["messages"][0]["content"]][-1]
    assert "audit protocol => 审计流程" in tr["body"]["messages"][1]["content"]
    assert client.delete(f"/api/papers/{pid}").status_code == 200


def test_sync_errors_retry_protected_tokens_and_unconfigured(configured, client):
    pid = create_blank(client, "Error Paper")
    sid = client.get(f"/api/papers/{pid}").get_json()["segments"][1]["id"]

    # Model error -> error state with message, no text damage.
    bad = "Trigger [MOCK_ERROR] for a 429 from the mock."
    r = client.patch(f"/api/segments/{sid}", json={"side": "en", "value": bad})
    assert r.status_code == 200 and r.get_json()["scheduled"] is True
    s = wait_segment_synced(client, pid, sid, timeout=8)
    assert s["sync_state"] == "error" and s["en"] == bad and s["zh"] == ""
    assert "429" in s["error"] or "频繁" in s["error"]
    # Retrying a broken segment returns to error, not stuck translating.
    r = client.post(f"/api/segments/{sid}/sync")
    assert r.status_code == 200
    s = wait_for(lambda: (lambda x: x if x["sync_state"] == "error" and "translating" not in x["sync_state"] else None)(client.get(f"/api/segments/{sid}").get_json()["segment"]),
                 timeout=8, interval=0.15, desc="retry error state")
    assert s["sync_state"] == "error"
    # Editing to a valid text recovers automatically; old error cleared.
    good = "Now the text is valid and should translate."
    r = client.patch(f"/api/segments/{sid}", json={"side": "en", "value": good})
    assert r.status_code == 200
    s = wait_segment_synced(client, pid, sid, timeout=10)
    assert s["sync_state"] == "synced" and s["error"] is None and s["zh"] == f"【中文】{good}（测试译文）"

    # Protected tokens dropped twice by the model -> saved with warning, not silently trusted.
    r = client.post(f"/api/papers/{pid}/segments")
    sid2 = r.get_json()["segment"]["id"]
    protected = r"See \cite{key} and $x^2$ in [MOCK_TOKENS] text."
    r = client.patch(f"/api/segments/{sid2}", json={"side": "en", "value": protected})
    assert r.status_code == 200
    s2 = wait_segment_synced(client, pid, sid2, timeout=10)
    assert s2["sync_state"] == "synced" and s2["warn"] is not None
    assert "受保护片段" in s2["warn"] and r"\cite{key}" in s2["warn"]
    assert r"\cite{key}" not in s2["zh"]

    # Patching a non-editable segment type / bad payload.
    assert client.patch(f"/api/segments/{sid}", json={"side": "fr", "value": "x"}).status_code == 400
    assert client.patch("/api/segments/nope", json={"side": "zh", "value": "x"}).status_code == 409
    assert client.patch(f"/api/segments/{sid2}", json={"side": "zh", "value": 123}).status_code == 400

    # Unconfigured mode: local edits become pending but no auto call; explicit sync says not configured.
    r = client.post("/api/settings", json={"base_url": "https://api.openai.com/v1", "model": "gpt-x", "clear_api_key": True, "auto_sync": True})
    assert r.get_json()["configured"] is False
    r = client.patch(f"/api/segments/{sid}", json={"side": "zh", "value": "未配置模型时的本地中文修改。"})
    assert r.status_code == 200
    j = r.get_json()
    assert j["scheduled"] is False and j["segment"]["sync_state"] == "zh_to_en"
    r = client.post(f"/api/segments/{sid}/sync")
    assert r.status_code == 400 and r.get_json()["code"] == "not_configured"
    r = client.post(f"/api/papers/{pid}/translate")
    assert r.status_code == 400 and r.get_json()["code"] == "not_configured"
    r = client.post(f"/api/segments/{sid}/rewrite", json={"side": "zh", "action": "humanize", "base_rev": j["segment"]["rev"]})
    assert r.status_code == 400 and r.get_json()["code"] == "not_configured"
    r = client.post(f"/api/papers/{pid}/glossary/extract")
    assert r.status_code == 400 and r.get_json()["code"] == "not_configured"
    assert client.delete(f"/api/papers/{pid}").status_code == 200


# ---------------------------------------------------------------------------
# Import formats, auto translation, validation, export
# ---------------------------------------------------------------------------

def test_import_formats_auto_translate_and_validation(configured, client):
    # Markdown import with auto translate.
    md = (
        "# Imported Markdown Paper\n\n## Introduction\n\n"
        "This is the first paragraph of the imported markdown file.\n\n"
        "This is the second paragraph, with a citation [@lee2025] and an equation $a^2+b^2=c^2$.\n"
    )
    r = client.post("/api/papers/import", data={
        "file": (io.BytesIO(md.encode("utf-8")), "imported.md"),
        "auto_translate": "true",
    }, content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    pid = j["paper"]["id"]
    assert j["paper"]["title"] == "Imported Markdown Paper" and j["paper"]["source_format"] == "md"
    job = j["job"]
    assert job and job["status"] == "running" and job["total"] >= 3
    done = wait_job_done(client, job["id"], timeout=15)
    assert done["status"] == "done" and done["failed"] == 0 and done["done"] == job["total"]
    d = get_paper(client, pid)
    assert all(s["sync_state"] == "synced" for s in d["segments"] if s["kind"] != "locked")
    p2 = next(s for s in d["segments"] if "second paragraph" in s["en"])
    assert p2["zh"].startswith("【中文】") and "[@lee2025]" in p2["zh"] and "$a^2+b^2=c^2$" in p2["zh"]
    # Unknown paper parse fails cleanly.
    r = client.post("/api/papers/import", data={"file": (io.BytesIO(b"nope"), "bad.exe")}, content_type="multipart/form-data")
    assert r.status_code == 400
    r = client.post("/api/papers/import", data={"file": (io.BytesIO(b""), "empty.txt")}, content_type="multipart/form-data")
    assert r.status_code == 400
    r = client.post("/api/papers/import", data={"file": (io.BytesIO(b"not a pdf"), "broken.pdf")}, content_type="multipart/form-data")
    assert r.status_code == 400 and r.get_json().get("code") == "parse_failed"
    assert client.delete(f"/api/papers/{pid}").status_code == 200

    # LaTeX import: hidden tokens excluded from API, warnings stored, title override respected.
    tex = (
        "\\documentclass{article}\n\\title{Original TeX Title}\n\\author{TeX Author}\n\\begin{document}\n\\maketitle\n"
        "\\begin{abstract}\nAn abstract paragraph.\n\\end{abstract}\n"
        "\\section{Introduction}\nA first paragraph with \\cite{k} and $x$.\n\n"
        "\\begin{equation}\na=b\n\\end{equation}\n"
        "\\section{References}\n\\end{document}\n"
    )
    r = client.post("/api/papers/import", data={
        "file": (io.BytesIO(tex.encode("utf-8")), "paper.tex"),
        "title": "Override TeX Title",
        "auto_translate": "false",
    }, content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    tj = r.get_json()
    tpid = tj["paper"]["id"]
    assert tj["paper"]["title"] == "Override TeX Title" and tj["paper"]["source_format"] == "tex"
    assert tj["paper"]["warnings"] == []
    segs = tj["segments"]
    assert all(not (s["meta"] or {}).get("hidden") for s in segs)
    assert any(s["kind"] == "locked" and "\\begin{equation}" in s["en"] for s in segs)
    assert not any("\\maketitle" in s["en"] for s in segs)  # hidden structure token
    # Locked segments are rejected for edit/rewrite/sync.
    locked = next(s for s in segs if s["kind"] == "locked")
    assert client.patch(f"/api/segments/{locked['id']}", json={"side": "en", "value": "x"}).status_code == 409
    assert client.post(f"/api/segments/{locked['id']}/sync").status_code == 409
    assert client.post(f"/api/segments/{locked['id']}/rewrite", json={"side": "en", "action": "academic"}).status_code == 409
    # Export tex retains structure commands & original title (with override in title block).
    r = client.get(f"/api/papers/{tpid}/export?format=tex&lang=en")
    assert r.status_code == 200
    out_tex = r.data.decode("utf-8")
    assert "\\maketitle" in out_tex and "\\begin{equation}" in out_tex and "\\cite{k}" in out_tex
    assert "\\title{Original TeX Title}" in out_tex and "\\author{TeX Author}" in out_tex
    assert out_tex.count("\\begin{abstract}") == 1 and out_tex.count("\\end{abstract}") == 1
    # Bilingual LaTeX is rejected with a clear message.
    r = client.get(f"/api/papers/{tpid}/export?format=tex&lang=bi")
    assert r.status_code == 400
    assert client.delete(f"/api/papers/{tpid}").status_code == 200

    # DOCX import.
    from tests.test_parsers import _make_docx_bytes
    r = client.post("/api/papers/import", data={
        "file": (io.BytesIO(_make_docx_bytes()), "word.docx"), "auto_translate": "false",
    }, content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    dj = r.get_json()
    assert dj["paper"]["title"] == "Test Word Paper" and dj["paper"]["source_format"] == "docx"
    assert any(s["kind"] == "table" and s["meta"].get("table") and "| Method | Score |" in s["en"] for s in dj["segments"])
    assert any(s["kind"] == "heading" and s["level"] == 2 for s in dj["segments"])
    assert client.delete(f"/api/papers/{dj['paper']['id']}").status_code == 200

    # PDF import.
    from tests.test_parsers import _pdf_bytes
    r = client.post("/api/papers/import", data={
        "file": (io.BytesIO(_pdf_bytes()), "paper.pdf"), "auto_translate": "false",
    }, content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    pj = r.get_json()
    assert pj["paper"]["title"].startswith("A PDF Test Paper") and pj["paper"]["source_format"] == "pdf"
    assert any("first paragraph" in s["en"] for s in pj["segments"])
    assert client.delete(f"/api/papers/{pj['paper']['id']}").status_code == 200


def test_export_all_formats_and_content(configured, client):
    pid = create_blank(client, "Export Check Paper")
    d = get_paper(client, pid)
    sid = d["segments"][1]["id"]
    en = "This export paragraph contains a citation \\cite{a2024} and an equation $x^2$."
    r = client.patch(f"/api/segments/{sid}", json={"side": "en", "value": en})
    assert r.status_code == 200
    s = wait_segment_synced(client, pid, sid)
    zh = s["zh"]
    assert zh.startswith("【中文】") and "\\cite{a2024}" in zh and "$x^2$" in zh
    # Title block translation.
    client.patch(f"/api/papers/{pid}", json={"title": "Export Check Paper"})

    # DOCX: en / zh / bi
    for lang in ("en", "zh", "bi"):
        r = client.get(f"/api/papers/{pid}/export?format=docx&lang={lang}")
        assert r.status_code == 200, r.get_json()
        assert r.data[:2] == b"PK" and len(r.data) > 5000
        cd = r.headers["Content-Disposition"]
        assert "attachment" in cd and "filename*=UTF-8''" in cd
        from docx import Document
        doc = Document(io.BytesIO(r.data))
        text = "\n".join(p.text for p in doc.paragraphs)
        if lang == "en":
            assert "This export paragraph" in text and "【中文】" not in text
        elif lang == "zh":
            assert "【中文】" in text
        else:
            assert "This export paragraph" in text and "【中文】" in text

    # PDF: all three modes, valid header
    for lang in ("en", "zh", "bi"):
        r = client.get(f"/api/papers/{pid}/export?format=pdf&lang={lang}")
        assert r.status_code == 200, r.get_json()
        assert r.data.startswith(b"%PDF") and len(r.data) > 1200
    # LaTeX en/zh, MD en/zh/bi, TXT, JSON
    r = client.get(f"/api/papers/{pid}/export?format=tex&lang=en")
    assert r.status_code == 200 and "\\documentclass" in r.data.decode("utf-8") and "This export paragraph" in r.data.decode("utf-8") and "\\cite{a2024}" in r.data.decode("utf-8")
    r = client.get(f"/api/papers/{pid}/export?format=tex&lang=zh")
    tx = r.data.decode("utf-8")
    assert "XeLaTeX" in tx and "【中文】" in tx and "\\cite{a2024}" in tx
    for lang in ("en", "zh", "bi"):
        r = client.get(f"/api/papers/{pid}/export?format=md&lang={lang}")
        assert r.status_code == 200 and len(r.data) > 60
        md = r.data.decode("utf-8")
        if lang == "bi":
            assert "This export paragraph" in md and "> 【中文】" in md
        elif lang == "zh":
            assert "【中文】" in md
        else:
            assert "This export paragraph" in md
    r = client.get(f"/api/papers/{pid}/export?format=txt&lang=bi")
    assert r.status_code == 200 and r.data[:3] == b"\xef\xbb\xbf"
    r = client.get(f"/api/papers/{pid}/export?format=json&lang=en")
    assert r.status_code == 200
    backup = json.loads(r.data.decode("utf-8"))
    assert backup["format"] == "paperweave-backup" and backup["paper"]["id"] == pid
    assert len(backup["segments"]) == 2 and backup["glossary"] == [] and len(backup["revisions"]) >= 2
    assert "api_key" not in json.dumps(backup)
    # Unsupported format/language errors.
    assert client.get(f"/api/papers/{pid}/export?format=exe&lang=en").status_code == 400
    assert client.get(f"/api/papers/{pid}/export?format=docx&lang=fr").status_code == 400
    # Missing zh fallback: add an English-only paragraph while auto sync is paused, then export zh.
    client.post("/api/settings", json={"auto_sync": False})
    en_only = "English only fallback sentence for export."
    r = client.post(f"/api/papers/{pid}/segments")
    sid_fallback = r.get_json()["segment"]["id"]
    r = client.patch(f"/api/segments/{sid_fallback}", json={"side": "en", "value": en_only})
    assert r.status_code == 200 and r.get_json()["scheduled"] is False
    r = client.get(f"/api/papers/{pid}/export?format=docx&lang=zh")
    from docx import Document
    doc = Document(io.BytesIO(r.data))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert en_only in text  # fallback to the other language instead of dropping content
    client.post("/api/settings", json={"auto_sync": True})
    assert client.delete(f"/api/papers/{pid}").status_code == 200


def test_analysis_endpoint_and_paper_listing(configured, client):
    pid = create_blank(client, "Analysis Paper")
    d = get_paper(client, pid)
    sid = d["segments"][1]["id"]
    heavy = (
        "In today's rapidly evolving landscape, it is worth noting that scholars must delve into pivotal questions. "
        "Furthermore, this comprehensive and seamless framework plays a crucial role. Moreover, it showcases a meticulous and multifaceted approach."
    )
    client.patch(f"/api/segments/{sid}", json={"side": "zh", "value": heavy})
    s = wait_segment_synced(client, pid, sid)
    r = client.get(f"/api/papers/{pid}/analysis")
    assert r.status_code == 200
    a = r.get_json()
    assert a["overall"]["score"] >= 50 and a["overall"]["level"] in ("medium", "heavy")
    assert a["flagged_segments"] and a["flagged_segments"][0]["segment_id"] == sid
    assert "changes" in a and isinstance(a["changes"]["changed_segments"], int)
    assert len(a["categories"]) == 5 and a["top_markers"]
    r = client.get(f"/api/papers/{pid}/revisions?limit=1")
    assert r.status_code == 200 and len(r.get_json()["revisions"]) == 1
    r = client.get("/api/papers")
    papers = r.get_json()["papers"]
    me = next(p for p in papers if p["id"] == pid)
    assert me["stats"]["total"] == 2 and "ai_score" in me["stats"]
    assert me["stats"]["polished"] >= 0
    assert client.get("/api/papers/nope/analysis").status_code == 404
    assert client.get("/api/papers/nope/revisions").status_code == 404
    assert client.delete(f"/api/papers/{pid}").status_code == 200
