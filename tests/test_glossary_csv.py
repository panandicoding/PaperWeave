from __future__ import annotations

import csv
import io

from tests.test_api import create_blank


def test_glossary_csv_export_import_roundtrip(client):
    pid = create_blank(client, "CSV Glossary Paper")
    r = client.post(f"/api/papers/{pid}/glossary", json={"en": "Evidence span", "zh": "证据片段", "note": "初始备注"})
    assert r.status_code == 201
    r = client.post(f"/api/papers/{pid}/glossary", json={"en": "claim-level", "zh": "陈述级", "note": ""})
    assert r.status_code == 201

    # --- export ---
    r = client.get(f"/api/papers/{pid}/glossary/export")
    assert r.status_code == 200
    assert r.headers["Content-Type"].startswith("text/csv")
    cd = r.headers["Content-Disposition"]
    assert "attachment" in cd and "filename*=UTF-8''" in cd and "glossary.csv" in cd
    assert r.data.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    text = r.data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["en", "zh", "note"]
    assert rows[1] == ["Evidence span", "证据片段", "初始备注"]
    assert rows[2] == ["claim-level", "陈述级", ""]

    # --- import UTF-8 CSV with BOM: update existing (case-insensitive), add new, skip invalid rows ---
    csv_text = (
        "\ufeffen,zh,note\r\n"
        "evidence span,证据片段,导入后更新的备注\r\n"
        "\"audit protocol\",\"审计流程\",\"含,逗号与\"\"引号\"\"\"\r\n"
        ",缺少英文\r\n"
        "onlyone\r\n"
    )
    r = client.post(f"/api/papers/{pid}/glossary/import", data={
        "file": (io.BytesIO(csv_text.encode("utf-8")), "terms.csv"),
    }, content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    res = r.get_json()
    assert res["added"] == 1 and res["updated"] == 1 and res["skipped"] == 2
    terms = res["glossary"]
    assert len(terms) == 3  # two original (one updated) + one new
    by_en = {t["en"].lower(): t for t in terms}
    assert by_en["evidence span"]["en"] == "evidence span" and by_en["evidence span"]["zh"] == "证据片段"
    assert by_en["evidence span"]["note"] == "导入后更新的备注"
    assert by_en["audit protocol"]["zh"] == "审计流程"
    assert by_en["audit protocol"]["note"] == '含,逗号与"引号"'

    # --- import GB18030 TSV with Chinese header, updating claim-level and adding another term ---
    tsv = "英文术语\t中文译名\t备注\r\nclaim-level\t陈述级（修订）\t\r\nnew term\t新术语\t来自 GB18030\r\n"
    r = client.post(f"/api/papers/{pid}/glossary/import", data={
        "file": (io.BytesIO(tsv.encode("gb18030")), "术语.tsv"),
    }, content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    res = r.get_json()
    assert res["added"] == 1 and res["updated"] == 1 and res["skipped"] == 0
    by_en = {t["en"].lower(): t for t in res["glossary"]}
    assert by_en["claim-level"]["zh"] == "陈述级（修订）"
    assert by_en["new term"]["note"] == "来自 GB18030"
    assert len(res["glossary"]) == 4

    # --- JSON text import without header, semicolon delimiter ---
    r = client.post(f"/api/papers/{pid}/glossary/import", json={"text": "third term;第三术语;备注"})
    assert r.status_code == 200, r.get_json()
    res = r.get_json()
    assert res["added"] == 1 and res["updated"] == 0 and res["skipped"] == 0
    assert any(t["en"] == "third term" for t in res["glossary"])

    # Idempotent re-import changes nothing.
    r = client.post(f"/api/papers/{pid}/glossary/import", json={"text": "third term;第三术语;备注"})
    assert r.status_code == 200
    res = r.get_json()
    assert res["added"] == 0 and res["updated"] == 0 and res["skipped"] == 0

    # --- error handling ---
    r = client.post(f"/api/papers/{pid}/glossary/import", data={"file": (io.BytesIO(b""), "empty.csv")}, content_type="multipart/form-data")
    assert r.status_code == 400
    r = client.post(f"/api/papers/{pid}/glossary/import", data={"file": (io.BytesIO(b"en,zh,note\n"), "header_only.csv")}, content_type="multipart/form-data")
    assert r.status_code == 400
    r = client.post(f"/api/papers/{pid}/glossary/import", data={"file": (io.BytesIO(b"x" * (1024 * 1024 + 5)), "huge.csv")}, content_type="multipart/form-data")
    assert r.status_code == 413
    assert client.get("/api/papers/nope/glossary/export").status_code == 404
    r = client.post("/api/papers/nope/glossary/import", json={"text": "a,b"})
    assert r.status_code == 404

    # Deleting the paper also removes CSVs' data (API now 404).
    assert client.delete(f"/api/papers/{pid}").status_code == 200
    assert client.get(f"/api/papers/{pid}/glossary/export").status_code == 404
