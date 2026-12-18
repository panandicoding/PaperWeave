from __future__ import annotations

import io

import pytest

import engine
import exporters
import llm
import parsers
import richtables
import settings as settings_mod


def _rich_pdf_bytes() -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, 720, "A Rich Layout Test Paper")
    c.setFont("Helvetica", 10)
    c.drawString(72, 690, "This is the opening paragraph of the paper with enough words to be recognized as body text.")
    c.drawString(72, 676, "It continues on a second line to verify paragraph merging works as expected.")
    # Table (three aligned columns, caption below).
    cols = [72, 190, 300]
    c.setFont("Helvetica-Bold", 9)
    for x, head in zip(cols, ["Method", "Score", "Notes"]):
        c.drawString(x, 600, head)
    c.setFont("Helvetica", 9)
    y = 580
    for row in (["Baseline", "81.20", "first"], ["Ours", "90.47", "second"], ["Ablation", "76.92", "third"]):
        for x, val in zip(cols, row):
            c.drawString(x, y, val)
        y -= 18
    c.drawString(72, y - 8, "Table 1. Results on the test set.")
    # Figure (vector shapes, caption below).
    c.setFont("Helvetica-Bold", 9)
    c.drawString(72, 345, "Chart panel")
    c.rect(72, 280, 120, 60, stroke=1, fill=0)
    c.rect(210, 300, 90, 40, stroke=1, fill=0)
    c.line(72, 275, 330, 275)
    c.setFont("Helvetica", 9)
    c.drawString(72, 250, "Figure 1. A simple chart caption.")
    c.drawString(72, 210, "After the figure the paper continues with a closing paragraph.")
    c.showPage()
    c.save()
    return buf.getvalue()


def test_qa_numbers_reconcile_spelled_out_english_numbers():
    import qa

    assert qa.compare_numbers("one or two tokens become one", "1 或 2 个词元变为 1 个") == ([], [])
    missing, extra = qa.compare_numbers("score 5", "得分 9")
    assert missing == ["5"] and extra == ["9"]


def test_richtables_roundtrip_and_validation():
    grid = [["Method", "Score", "Note"], ["Ours", "91.2", "a | b"], ["Base", "81.0", "—"]]
    md = richtables.grid_to_markdown(grid)
    parsed = richtables.parse_table_markdown(md)
    assert parsed and parsed["width"] == 3 and len(parsed["rows"]) == 3
    assert parsed["rows"][1][2] == "a | b"
    ok = richtables.validate_table_translation(
        md,
        "| 方法 | 分数 | 备注 |\n| --- | --- | --- |\n| Ours | 91.2 | a \\| b |\n| Base | 81.0 | — |",
    )
    assert ok["ok"] is True
    bad_shape = richtables.validate_table_translation(md, "| 方法 | 分数 |\n| --- | --- |\n| Ours | 91.2 |")
    assert bad_shape["ok"] is False and "行列数" in bad_shape["reason"]
    bad_num = richtables.validate_table_translation(
        md,
        "| 方法 | 分数 | 备注 |\n| --- | --- | --- |\n| Ours | 99.9 | a \\| b |\n| Base | 81.0 | — |",
    )
    assert bad_num["ok"] is False and "91.2" in bad_num["missing_numbers"]
    stray = richtables.validate_table_translation(md, "说明：\n" + md)
    assert stray["ok"] is False


def test_pdf_parser_detects_rich_table_and_figure():
    data = _rich_pdf_bytes()
    doc = parsers.parse_document("rich.pdf", data)
    kinds = [b["kind"] for b in doc.blocks]
    assert "figure" in kinds and "table" in kinds
    table = next(b for b in doc.blocks if b["kind"] == "table")
    assert "| Method | Score | Notes |" in table["text"]
    assert "| Ours | 90.47 | second |" in table["text"]
    cap = next(b for b in doc.blocks if (b.get("meta") or {}).get("caption_for") == "table")
    assert cap["kind"] == "paragraph" and cap["text"].startswith("Table 1.")
    fig = next(b for b in doc.blocks if b["kind"] == "figure")
    assert fig["text"].startswith("Figure 1.")
    assert fig["meta"]["image"].startswith("blocks/") and fig["meta"]["label"] == "Figure 1"
    asset = next(a for a in doc.assets if a["path"] == fig["meta"]["image"])
    assert asset["data"].startswith(b"\x89PNG")
    # Table rows and in-figure labels are no longer leaked as loose paragraphs.
    plain = "\n".join(b["text"] for b in doc.blocks if b["kind"] == "paragraph")
    assert "Baseline" not in plain and "Ours 90.47" not in plain
    assert "Chart panel" not in plain or "Closing" not in plain
    assert "closing paragraph" in plain


def test_docx_parser_extracts_figure_and_caption():
    import base64
    from docx import Document
    from docx.shared import Inches

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z2xkAAAAASUVORK5CYII="
    )
    d = Document()
    d.core_properties.title = "Word Figure Paper"
    d.add_paragraph("Intro paragraph before the figure.")
    d.add_picture(io.BytesIO(png), width=Inches(1))
    d.add_paragraph("Figure 1. A test diagram.")
    d.add_paragraph("Paragraph after the figure.")
    buf = io.BytesIO()
    d.save(buf)
    doc = parsers.parse_document("fig.docx", buf.getvalue())
    fig = next(b for b in doc.blocks if b["kind"] == "figure")
    assert fig["text"] == "Figure 1. A test diagram." and fig["meta"]["label"] == "Figure 1"
    asset = next(a for a in doc.assets if a["path"] == fig["meta"]["image"])
    assert asset["data"].startswith(b"\x89PNG")
    texts = [b["text"] for b in doc.blocks if b["kind"] == "paragraph"]
    assert "Figure 1. A test diagram." not in texts
    assert "Paragraph after the figure." in texts


def test_table_translation_retries_when_structure_breaks(monkeypatch):
    seg = {
        "id": "s1", "kind": "table", "seq": 1, "level": 0, "section": "Results",
        "en": "| Method | Score |\n| --- | --- |\n| Ours | 91.2 |\n| Base | 81.0 |",
        "zh": "", "meta": {"table": True},
    }
    messages_seen = []
    replies = [
        "| 方法 | 分数 |\n| --- | --- |\n| Ours | 91.2 |",  # missing row -> rejected
        "| 方法 | 分数 |\n| --- | --- |\n| Ours | 91.2 |\n| Base | 81.0 |",
    ]

    def fake_complete(messages, settings, **kwargs):
        messages_seen.append(messages)
        return replies[len(messages_seen) - 1]

    monkeypatch.setattr(engine.llm, "complete", fake_complete)
    s = dict(settings_mod.DEFAULTS)
    out = engine.translate_segment(seg, "zh", [seg], {"title": "T", "notes": ""}, [], s)
    assert len(messages_seen) == 2
    assert "行列数" in messages_seen[1][1]["content"]
    assert "| 方法 | 分数 |" in out["text"] and "| Base | 81.0 |" in out["text"]
    # The table-specific system rules are included in the first request.
    assert "Markdown 管道表格" in messages_seen[0][0]["content"]

    # Persistent structural damage cancels the write instead of saving a broken table.
    monkeypatch.setattr(engine.llm, "complete", lambda *a, **k: "| 方法 | 分数 |\n| --- | --- |\n| Ours | 91.2 |")
    with pytest.raises(llm.LLMError) as err:
        engine.translate_segment(seg, "zh", [seg], {"title": "T", "notes": ""}, [], s)
    assert "表格译文" in str(err.value)

    # Rewrite/humanize refuses table segments.
    with pytest.raises(engine.EngineError):
        engine.rewrite_segment(seg, "zh", "humanize", [seg], {"title": "T", "notes": ""}, [], s)


def test_rich_pdf_import_assets_and_exports(configured, client):
    data = _rich_pdf_bytes()
    r = client.post(
        "/api/papers/import",
        data={"file": (io.BytesIO(data), "rich.pdf"), "auto_translate": "false"},
        content_type="multipart/form-data",
    )
    assert r.status_code == 201, r.get_json()
    payload = r.get_json()
    pid = payload["paper"]["id"]
    segs = payload["segments"]
    table = next(s for s in segs if s["kind"] == "table")
    fig = next(s for s in segs if s["kind"] == "figure")
    assert table["meta"]["table"] is True
    assert fig["meta"]["image"].startswith("blocks/")
    # Figure asset is served from the paper's upload directory.
    r = client.get(f"/api/papers/{pid}/assets/{fig['meta']['image']}")
    assert r.status_code == 200 and r.data.startswith(b"\x89PNG")
    assert client.get(f"/api/papers/{pid}/assets/../layout-sample.pdf").status_code == 404
    # Translate everything with the mock LLM: table keeps its grid and numbers.
    r = client.post(f"/api/papers/{pid}/translate")
    assert r.status_code == 202, r.get_json()
    job = r.get_json()["job"]
    import time

    for _ in range(100):
        jj = client.get(f"/api/jobs/{job['id']}").get_json()["job"]
        if jj["status"] != "running":
            break
        time.sleep(0.05)
    assert jj["status"] == "done" and jj["failed"] == 0, jj
    d = client.get(f"/api/papers/{pid}").get_json()
    table = next(s for s in d["segments"] if s["kind"] == "table")
    assert table["sync_state"] == "synced"
    tsrc = richtables.parse_table_markdown(table["en"])
    tzh = richtables.parse_table_markdown(table["zh"])
    assert tsrc and tzh and len(tzh["rows"]) == len(tsrc["rows"]) and tzh["width"] == tsrc["width"]
    assert richtables.validate_table_translation(table["en"], table["zh"])["ok"]
    # All export formats succeed with rich blocks (and Word contains a real table).
    for fmt, lang in (("docx", "bi"), ("pdf", "bi"), ("tex", "en"), ("md", "bi"), ("txt", "bi")):
        rr = client.get(f"/api/papers/{pid}/export?format={fmt}&lang={lang}")
        assert rr.status_code == 200, (fmt, rr.get_json())
        assert len(rr.data) > 200
    from docx import Document

    d2 = Document(io.BytesIO(client.get(f"/api/papers/{pid}/export?format=docx&lang=bi").data))
    rows = [[c.text for c in row.cells] for t in d2.tables for row in t.rows]
    assert any("Method" in row and "Score" in row for row in rows)
    assert any(any("（译）" in c for c in row) for row in rows)
    assert client.delete(f"/api/papers/{pid}").status_code == 200
