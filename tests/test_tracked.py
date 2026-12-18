"""Check what reviewers get after accepting/rejecting native DOCX revisions."""
from io import BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pytest
from docx import Document

import db
import exporters
from tests.test_versions import save, restore

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def unpack(data):
    Document(BytesIO(data))
    with ZipFile(BytesIO(data)) as doc:
        assert doc.testzip() is None
        return tuple(ET.fromstring(doc.read("word/" + name + ".xml")) for name in ("document", "settings"))


def read(root, accept):
    def collect(node):
        if node.tag == W + ("del" if accept else "ins"):
            return ""
        if node.tag in (W + "t", W + "delText"):
            return node.text or ""
        if node.tag in (W + "br", W + "tab"):
            return "\n" if node.tag == W + "br" else "\t"
        return "".join(collect(child) for child in node)
    return [text for p in root.iter(W + "p") if (text := collect(p))]


def example():
    return [
        dict(id="t", kind="title", en="A small study", zh="初步研究"),
        dict(id="h", kind="heading", level=1, en="Methods", zh="方法"),
        dict(id="p", kind="paragraph", en="We tested 12 cases.\nSee\t[1].", zh="本研究测试了 12 例。"),
        dict(id="d", kind="paragraph", en="Obsolete.", zh="已移除。"),
        dict(id="f", kind="figure", en="Figure 1. Data.", zh="图 1. 数据。"),
        dict(id="tbl", kind="table", en="| Item | Value |\n|---|---|\n| Accuracy | 70% |", zh=""),
    ], [
        dict(id="t", kind="title", en="A larger study", zh="扩大研究"),
        dict(id="h", kind="heading", level=1, en="Design", zh="研究设计"),
        dict(id="p", kind="paragraph", en="We analyzed 20 cases.\nSee\t[1].", zh="我们分析了 20 例。"),
        dict(id="a", kind="paragraph", en="New paragraph.", zh="新增段。"),
        dict(id="f", kind="figure", en="Figure 1. Results.", zh="图 1. 结果。"),
        dict(id="tbl", kind="table", en="| Item | Value |\n|---|---|\n| Accuracy | 80% |", zh=""),
    ]


@pytest.mark.parametrize("lang", ["bi", "zh", "en"])
def test_word_accept_reject_round_trip(lang):
    old, new = example()
    root, settings = unpack(exporters.export_docx(new, lang, {}, baseline=old))
    assert settings.find(W + "trackRevisions") is not None
    ids = set()
    for change in [*root.iter(W + "ins"), *root.iter(W + "del")]:
        cid = int(change.attrib[W + "id"])
        assert cid not in ids
        ids.add(cid)
        assert change.attrib[W + "author"] == "PaperWeave"
        assert change.attrib[W + "date"].endswith("Z")
        if change.tag == W + "del":
            assert not list(change.iter(W + "t"))
        for run in change.iter(W + "r"):
            assert run.find(W + "rPr") is not None
    assert ids and list(root.iter(W + "delText"))
    assert root.find(f".//{W}pPr/{W}rPr/{W}del") is not None
    assert root.find(f".//{W}pPr/{W}rPr/{W}ins") is not None
    for accept, blocks in ((True, new), (False, old)):
        clean, options = unpack(exporters.export_docx(blocks, lang, {}))
        assert not list(clean.iter(W + "ins")) and not list(clean.iter(W + "del"))
        assert options.find(W + "trackRevisions") is None
        assert read(root, accept) == read(clean, True)


def test_structural_table_changes():
    old, new = example()
    new[-1]["en"] += "\n| Recall | 92% |"
    root, _ = unpack(exporters.export_docx(new, "en", {}, baseline=old))
    assert root.find(f".//{W}trPr/{W}del") is not None
    assert root.find(f".//{W}trPr/{W}ins") is not None
    assert "92%" in read(root, True) and "92%" not in read(root, False)


def test_tracked_export_route(client):
    pid = db.create_paper(title="Test", blocks=[
        {"kind": "paragraph", "en_source": "Original.", "en": "Updated.", "zh": "更新。",
         "zh_source": "原稿。", "meta": {"review_note": {"text": "private"}}}
    ])
    url = f"/api/papers/{pid}"
    export = url + "/export?lang=bi&tracked=1"
    response = client.get(export)
    assert response.status_code == 200 and "tracked" in response.headers["Content-Disposition"]
    doc, _ = unpack(response.data)
    assert read(doc, False) == ["Original.", "原稿。"]
    assert read(doc, True) == ["Updated.", "更新。"]
    assert "private" not in ET.tostring(doc, encoding="unicode")
    assert client.get(export + "&format=pdf").status_code == 400
    baseline = save(client, url)
    inserted = client.post(url + "/segments", json={}).get_json()["segment"]
    client.patch("/api/segments/" + inserted["id"], json={"side": "en", "value": "Added."})
    doc, _ = unpack(client.get(export + "&baseline=" + baseline).data)
    assert read(doc, False) == ["Updated.", "更新。"]
    assert read(doc, True)[-1] == "Added."
    saved = save(client, url)
    assert restore(client, url, baseline).status_code == 200
    doc, _ = unpack(client.get(export + "&baseline=" + saved).data)
    assert read(doc, False)[-1] == "Added."
    assert read(doc, True) == ["Updated.", "更新。"]
