from __future__ import annotations

import time

import qa


def _seg(en="", zh="", *, seq=1, kind="paragraph", state="synced", target=None, warn=None, error=None, section="1 Introduction"):
    return {
        "id": "s%d" % seq, "seq": seq, "kind": kind, "level": 1 if kind == "heading" else 0, "section": section,
        "en": en, "zh": zh, "en_source": en, "zh_source": zh,
        "sync_state": state, "sync_target": target, "error": error, "warn": warn, "rev": 1,
        "meta": {},
    }


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

def test_extract_numbers_normalizes_commas_percent_and_fullwidth():
    en = "Across 1,200 claims, 31.4% improved; 95\\% CI and [12] plus $n=3$ and \\cite{smith2024} and 0.79 F1."
    nums = qa.extract_numbers(en)
    # [12], n=3 and cite year are protected and must NOT be scanned.
    assert nums["1200"] == 1
    assert nums["31.4%"] == 1
    assert nums["95%"] == 1
    assert nums["0.79"] == 1
    assert "12" not in nums and "3" not in nums and "2024" not in nums
    zh = "在 １２００ 条陈述中，31.4％ 得到提升（95% 置信区间）。"
    z = qa.extract_numbers(zh)
    assert z["1200"] == 1 and z["31.4%"] == 1 and z["95%"] == 1
    missing, extra = qa.compare_numbers(en, zh)
    assert "1200" not in missing and "31.4%" not in missing and "95%" not in missing
    assert "0.79" in missing  # dropped in zh
    assert extra == []
    m2, e2 = qa.compare_numbers("We used 10 samples and 10 seeds.", "我们使用 12 个样本。")
    assert m2 == ["10"] and e2 == ["12"]
    m3, e3 = qa.compare_numbers("Qwen2.5 improves by 4 points.", "Qwen2.5 提升了 4 个点。")
    assert m3 == [] and e3 == []


def test_number_extra_and_repeated_counts():
    m, e = qa.compare_numbers("A 5 and another 5, plus 1,200.", "两个 5，另加 1200，还有 7。")
    assert m == ["5"] and e == ["7"]  # English has two 5s, Chinese only one
    m2, e2 = qa.compare_numbers("A 5 and another 5.", "只有一个 5。")
    assert m2 == ["5"] and e2 == []


# ---------------------------------------------------------------------------
# Terms
# ---------------------------------------------------------------------------

def test_glossary_checks_both_directions_and_language_switching():
    glossary = [
        {"en": "evidence span", "zh": "证据片段"},
        {"en": "retrieval-augmented generation", "zh": "检索增强生成（RAG）"},
        {"en": "citation faithfulness", "zh": "引用忠实性"},
    ]
    ok = _seg(en="Each evidence span is short. Citation faithfulness matters.", zh="每个证据片段都很短。引用忠实性很重要。")
    assert qa.check_segment_terms(ok, glossary) == []

    # Missing Chinese fixed rendering.
    bad_zh = _seg(en="The evidence span supports the claim.", zh="这段证据支持该陈述。")
    issues = qa.check_segment_terms(bad_zh, glossary)
    assert len(issues) == 1 and issues[0]["category"] == "term" and issues[0]["severity"] == "warn"
    assert issues[0]["detail"]["missing_side"] == "zh" and issues[0]["detail"]["zh"] == "证据片段"

    # Plural English form still counts as the term.
    plural = _seg(en="The evidence spans support the claim.", zh="这些证据片段支持该陈述。")
    assert qa.check_segment_terms(plural, glossary) == []

    # Chinese uses the glossary term but English avoids it.
    bad_en = _seg(en="The passage supports the claim.", zh="这段证据片段支持该陈述。")
    issues = qa.check_segment_terms(bad_en, glossary)
    assert len(issues) == 1 and issues[0]["detail"]["missing_side"] == "en"

    # An acronym-bearing term may legitimately stay in English on the zh side.
    rag_ok = _seg(en="We use retrieval-augmented generation here.", zh="我们在这里使用 RAG。")
    assert qa.check_segment_terms(rag_ok, glossary) == []
    rag_missing = _seg(en="We use retrieval-augmented generation here.", zh="我们在这里使用检索方法。")
    assert len(qa.check_segment_terms(rag_missing, glossary)) == 1

    # Hyphen/space variants are accepted for English terms.
    variant = _seg(en="Helping citation-faithfulness evaluation.", zh="有助于引用忠实性评估。")
    assert qa.check_segment_terms(variant, glossary) == []


# ---------------------------------------------------------------------------
# Segment + document checks
# ---------------------------------------------------------------------------

def test_segment_sync_states_and_identical_text():
    untranslated = _seg(en="An untranslated paragraph.", zh="", state="untranslated", target="zh")
    out = qa.check_segment(untranslated, [])
    assert [i["category"] for i in out] == ["untranslated"] and out[0]["severity"] == "error"

    pending = _seg(en="English text.", zh="中文文本。", state="zh_to_en", target="en")
    out = qa.check_segment(pending, [])
    assert [i["category"] for i in out] == ["pending"] and "中文 → 英文" in out[0]["message"]

    err = _seg(en="English text.", zh="", state="error", target="zh", error="HTTP 429 请求过于频繁")
    out = qa.check_segment(err, [])
    assert [i["category"] for i in out] == ["sync_error"] and "429" in out[0]["message"]

    translating = _seg(en="English text.", zh="", state="translating", target="zh")
    out = qa.check_segment(translating, [])
    assert [i["category"] for i in out] == ["pending"] and "正在生成中文译文" in out[0]["message"]

    # Identical long text is suspicious; short identical keeps (e.g. "CRISPR") are not.
    same = _seg(en="This paragraph was accidentally copied verbatim into both sides.", zh="This paragraph was accidentally copied verbatim into both sides.")
    out = qa.check_segment(same, [])
    assert [i["category"] for i in out] == ["identical"] and out[0]["severity"] == "warn"
    short_same = _seg(en="CRISPR", zh="CRISPR")
    assert qa.check_segment(short_same, []) == []

    # Persisted protected-span warning becomes an error.
    warned = _seg(en="See \\cite{a} and 42 results.", zh="见 42 个结果。", warn="同步已完成，但以下受保护片段可能缺失或被改动：\\cite{a}。请对照原文人工核对。")
    out = qa.check_segment(warned, [])
    cats = {i["category"]: i for i in out}
    assert set(cats) == {"protected"} and cats["protected"]["severity"] == "error"
    # A number mismatch alongside the warning is reported separately.
    warned2 = _seg(en=r"See \cite{a} and 42 results.", zh="见 41 个结果。", warn=r"同步已完成，但以下受保护片段可能缺失：\cite{a}。")
    cats2 = {i["category"] for i in qa.check_segment(warned2, [])}
    assert cats2 == {"protected", "number"}

    # Empty, locked and blank blocks are ignored.
    assert qa.check_segment(_seg(en="", zh=""), []) == []
    assert qa.check_segment(_seg(kind="locked", en="\\begin{equation}x\\end{equation}"), []) == []


def test_number_checks_skip_headings_and_empty_sides():
    heading = _seg(en="1 Introduction", zh="一、引言", kind="heading")
    assert [i["category"] for i in qa.check_segment(heading, [])] == []
    only_en = _seg(en="Text with 12 samples.", zh="")
    assert [i["category"] for i in qa.check_segment(only_en, [])] == ["untranslated"]
    # Paragraph numbers are checked.
    para = _seg(en="We use 12 samples.", zh="我们使用 10 个样本。")
    out = qa.check_segment(para, [])
    assert [i["category"] for i in out] == ["number"] and out[0]["detail"] == {"missing": ["12"], "extra": ["10"]}


def test_qa_document_aggregates_counts_and_status():
    glossary = [{"en": "evidence span", "zh": "证据片段"}]
    segments = [
        _seg(kind="title", seq=0, en="A Paper", zh="一篇论文"),
        _seg(kind="heading", seq=1, en="1 Introduction", zh="1 引言"),
        _seg(seq=2, en="We release 1,200 evidence spans; accuracy is 31.4%.", zh="我们发布 1,200 个证据片段，准确率为 31.4%。"),
        _seg(seq=3, en="An untranslated paragraph.", zh="", state="untranslated", target="zh"),
        _seg(seq=4, en="We use 12 samples.", zh="我们使用 10 个样本。"),
        _seg(seq=5, kind="locked", en="\\begin{figure}x\\end{figure}"),
        _seg(seq=6, en="", zh=""),
    ]
    res = qa.qa_document(segments, glossary)
    assert res["status"]["key"] == "blocked"
    s = res["summary"]
    assert s["errors"] == 2 and s["warnings"] == 0 and s["issues"] == 2
    assert s["segments_total"] == 5 and s["pairs_checked"] == 4 and s["terms_checked"] == 1
    assert s["segments_synced"] == 4
    cats = {c["key"]: c["count"] for c in res["categories"]}
    assert cats == {"untranslated": 1, "number": 1}
    # Errors come before warnings and are ordered by seq.
    assert [i["category"] for i in res["issues"]] == ["untranslated", "number"]
    assert [i["seq"] for i in res["issues"]] == [3, 4]
    assert "不是 AI 检测器" not in res["note"] and "不能判断论证" in res["note"]

    # Warnings only -> attention; no issues -> pass.
    clean = [
        _seg(seq=1, en="We report 95 \\% accuracy.", zh="我们报告 95% 的准确率。"),
        _seg(seq=2, en="A short claim.", zh="一个简短的论断。"),
    ]
    res_pass = qa.qa_document(clean, [])
    assert res_pass["status"]["key"] == "pass" and res_pass["issues"] == []
    assert res_pass["summary"]["pairs_clean"] == 2
    warn = [clean[0], _seg(seq=2, en="A claim without markers.", zh="A claim without markers.")]
    res_warn = qa.qa_document(warn, [])
    assert res_warn["status"]["key"] == "attention" and res_warn["summary"]["errors"] == 0 and res_warn["summary"]["warnings"] == 1
    # Empty document passes with zero stats.
    empty = qa.qa_document([], [])
    assert empty["status"]["key"] == "pass" and empty["summary"]["issues"] == 0


# ---------------------------------------------------------------------------
# API integration (uses Flask fixtures from conftest)
# ---------------------------------------------------------------------------

def _wait_synced(client, sid, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/segments/{sid}").get_json()["segment"]
        if s["sync_state"] in ("synced", "error"):
            return s
        time.sleep(0.05)
    raise AssertionError("segment did not finish syncing")


def test_qa_endpoint_reflects_paper_state(configured, client):
    r = client.post("/api/papers", json={"title": "QA Paper 2024"})
    pid = r.get_json()["paper"]["id"]
    d = client.get(f"/api/papers/{pid}").get_json()
    title, para = d["segments"][0], d["segments"][1]

    # Initially the title is untranslated -> blocked.
    r = client.get(f"/api/papers/{pid}/qa")
    assert r.status_code == 200
    q = r.get_json()
    assert q["status"]["key"] == "blocked" and q["summary"]["errors"] == 1
    assert q["issues"][0]["category"] == "untranslated" and q["issues"][0]["seq"] == 0

    # Translate the title explicitly, then write a paragraph with numbers.
    r = client.post(f"/api/segments/{title['id']}/sync")
    assert r.status_code == 200
    t = _wait_synced(client, title["id"])
    assert t["sync_state"] == "synced"
    paragraph = "We evaluate 1,200 samples and report a 31.4% improvement, citing \\cite{a2024}."
    r = client.patch(f"/api/segments/{para['id']}", json={"side": "en", "value": paragraph})
    assert r.status_code == 200
    p = _wait_synced(client, para["id"])
    assert p["sync_state"] == "synced" and p["warn"] is None
    q = client.get(f"/api/papers/{pid}/qa").get_json()
    assert q["status"]["key"] == "pass", q
    assert q["issues"] == [] and q["summary"]["pairs_checked"] == 2 and q["summary"]["numbers_checked"] >= 2

    # Add a glossary term that the mock Chinese does not use -> warning only.
    client.post(f"/api/papers/{pid}/glossary", json={"en": "samples", "zh": "样本集", "note": ""})
    q = client.get(f"/api/papers/{pid}/qa").get_json()
    assert q["status"]["key"] == "attention" and q["summary"]["warnings"] == 1
    assert q["issues"][0]["category"] == "term" and q["issues"][0]["segment_id"] == para["id"]

    # Paused auto-sync: edit Chinese to change the numbers and drop the English term use-case.
    client.post("/api/settings", json={"auto_sync": False})
    r = client.patch(f"/api/segments/{para['id']}", json={"side": "zh", "value": "我们评估 1,200 个样本，报告了 99.9% 的提升。"})
    assert r.status_code == 200
    q = client.get(f"/api/papers/{pid}/qa").get_json()
    cats = [i["category"] for i in q["issues"]]
    assert "pending" in cats and "number" in cats
    num_issue = next(i for i in q["issues"] if i["category"] == "number")
    assert num_issue["detail"]["missing"] == ["31.4%"] and num_issue["detail"]["extra"] == ["99.9%"]
    assert q["status"]["key"] == "blocked"

    # Identical source/target on a synced segment -> warning.
    client.post("/api/settings", json={"auto_sync": True})
    r = client.post("/api/papers/doesnotexist/qa") if False else client.get("/api/papers/doesnotexist/qa")
    assert r.status_code == 404
    assert client.delete(f"/api/papers/{pid}").status_code == 200
