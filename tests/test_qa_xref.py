from __future__ import annotations

import io
import re

import qa
from tests.test_qa import _seg


def _hidden(seq, raw):
    seg = _seg(seq=seq, kind="locked", en=raw, zh="")
    seg["meta"] = {"locked_type": "command", "hidden": True}
    return seg


def _locked(seq, raw, env):
    seg = _seg(seq=seq, kind="locked", en=raw, zh="")
    seg["meta"] = {"locked_type": "env", "env": env}
    return seg


def test_xref_detects_duplicate_labels_undefined_refs_and_cites():
    segs = [
        _seg(kind="title", seq=0, en="Paper", zh="论文"),
        _hidden(1, r"\label{sec:intro}"),
        _seg(kind="heading", seq=2, en="Introduction", zh="引言"),
        _hidden(3, r"\label{sec:intro}"),
        _seg(seq=4, en=r"See \ref{sec:intro}, \ref{sec:missing}, \cref{sec:a,sec:b} and \cite{known,missingkey}.",
             zh=r"见 \ref{sec:intro}、\ref{sec:missing}、\cref{sec:a,sec:b} 与 \cite{known,missingkey}。"),
        _hidden(5, r"\label{sec:a}"),
        _hidden(6, r"\label{sec:b}"),
        _locked(7, r"\begin{thebibliography}{9}" "\n" r"\bibitem{known} A. Author. 2024." "\n" r"\end{thebibliography}", "thebibliography"),
    ]
    issues = qa.check_tex_structure(segs)
    by_type = {i["detail"]["type"]: i for i in issues}
    assert set(by_type) == {"duplicate_label", "undefined_ref", "undefined_cite"}
    assert all(i["category"] == "xref" and i["severity"] == "error" for i in issues)
    assert by_type["duplicate_label"]["detail"]["label"] == "sec:intro" and by_type["duplicate_label"]["detail"]["count"] == 2
    assert by_type["undefined_ref"]["detail"]["label"] == "sec:missing" and by_type["undefined_ref"]["detail"]["count"] == 1
    assert by_type["undefined_cite"]["detail"]["key"] == "missingkey"
    # Anchors must be visible segments the UI can scroll to (hidden tokens map to the preceding visible block).
    assert by_type["duplicate_label"]["segment_id"] == segs[2]["id"]  # heading before the second hidden label
    assert by_type["undefined_ref"]["segment_id"] == segs[4]["id"]
    assert by_type["undefined_cite"]["segment_id"] == segs[4]["id"]
    assert "sec:missing" in by_type["undefined_ref"]["message"]
    assert "missingkey" in by_type["undefined_cite"]["message"]

    # Comments and verbatim blocks are ignored.
    ignored = [
        _seg(seq=0, en=r"Body text.", zh="正文。"),
        _locked(1, r"\begin{verbatim}\ref{not:real} \cite{not:real}\end{verbatim}", "verbatim"),
        _hidden(2, r"% \label{commented} \ref{also:missing}"),
    ]
    assert qa.check_tex_structure(ignored) == []


def test_xref_clean_external_bibliography_and_document_integration():
    # Clean internal bibliography and cross-references.
    clean = [
        _seg(kind="heading", seq=0, en="Introduction", zh="引言", state="untranslated", target="zh"),
        _hidden(1, r"\label{sec:intro}"),
        _seg(seq=2, en=r"See \ref{sec:intro} and \cite{known}.", zh=r"见 \ref{sec:intro} 与 \cite{known}。"),
        _locked(3, r"\begin{thebibliography}{1}" "\n" r"\bibitem{known} Known. 2024." "\n" r"\end{thebibliography}", "thebibliography"),
    ]
    assert qa.check_tex_structure(clean) == []

    # External bibliography: cite keys cannot be verified against \bibitem, so skip the citation check.
    external = [
        _seg(seq=0, en=r"See \ref{sec:intro} and \cite{whatever2025}.", zh=""),
        _hidden(1, r"\label{sec:intro}"),
        _hidden(2, r"\bibliography{refs}"),
    ]
    assert qa.check_tex_structure(external) == []

    # qa_document surfaces xref issues in the summary as errors.
    segs = [
        _seg(seq=0, en=r"See \ref{nope}.", zh=r"见 \ref{nope}。"),
    ]
    res = qa.qa_document(segs, [])
    assert res["summary"]["errors"] == 1 and res["issues"][0]["category"] == "xref"
    assert res["status"]["key"] == "blocked" and any(c["key"] == "xref" for c in res["categories"])


def test_qa_endpoint_reads_hidden_tex_structure(client):
    tex = "\n".join([
        r"\documentclass{article}",
        r"\title{Structure Check}\author{A}",
        r"\begin{document}",
        r"\maketitle",
        r"\section{Introduction}\label{sec:intro}",
        r"See \ref{sec:missing} and \cite{known,ghost}.",
        r"\section{Method}\label{sec:intro}",
        r"\begin{thebibliography}{9}",
        r"\bibitem{known} A. Author. 2024.",
        r"\end{thebibliography}",
        r"\end{document}",
    ])
    r = client.post("/api/papers/import", data={
        "file": (io.BytesIO(tex.encode("utf-8")), "xref.tex"), "auto_translate": "false",
    }, content_type="multipart/form-data")
    assert r.status_code == 201, r.get_json()
    pid = r.get_json()["paper"]["id"]
    visible_ids = {s["id"] for s in r.get_json()["segments"]}
    q = client.get(f"/api/papers/{pid}/qa").get_json()
    xref = [i for i in q["issues"] if i["category"] == "xref"]
    assert len(xref) == 3, xref
    assert {i["detail"]["type"] for i in xref} == {"duplicate_label", "undefined_ref", "undefined_cite"}
    # Every xref issue points at a visible, jumpable segment.
    assert all(i["segment_id"] in visible_ids for i in xref)
    cat = next(c for c in q["categories"] if c["key"] == "xref")
    assert cat["label"] == "交叉引用" and cat["severity"] == "error" and cat["count"] == 3
    # The hidden label duplicates are anchored at real heading rows.
    dup = next(i for i in xref if i["detail"]["type"] == "duplicate_label")
    assert dup["kind"] == "heading" and dup["seq"] > 0
    assert re.search(r"sec:intro", dup["message"])
    assert client.delete(f"/api/papers/{pid}").status_code == 200
