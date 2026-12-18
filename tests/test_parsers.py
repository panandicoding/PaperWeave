from __future__ import annotations

import io
import re

import pytest

import exporters
import parsers
from protected import protected_spans, protected_tokens, validate_protected


# ---------------------------------------------------------------------------
# Protected tokens
# ---------------------------------------------------------------------------

def test_protected_tokens_extract_and_validate():
    src = (
        r"As shown in \cite{smith2024}, the effect $E = mc^2$ is robust [12] "
        r"(Bouton et al., 2021); see \ref{fig:overview} and https://example.org/a_b?x=1. "
        r"Use \texttt{softmax} and $\alpha_i$ \citep[see][p. 2]{lee2025}."
    )
    toks = protected_tokens(src)
    assert r"\cite{smith2024}" in toks
    assert "$E = mc^2$" in toks
    assert "[12]" in toks
    assert "(Bouton et al., 2021)" in toks
    assert r"\ref{fig:overview}" in toks
    assert "https://example.org/a_b?x=1" in toks
    assert r"\texttt{softmax}" in toks
    assert r"\citep[see][p. 2]{lee2025}" in toks
    # A faithful copy passes; spacing differences inside a token do not matter.
    out = "如前所述" + src
    res = validate_protected(src, out)
    assert res["ok"] is True and res["missing"] == []

    broken = r"As shown in \cite{smith2024}, the effect is robust [12] (Bouton et al., 2021)."
    res2 = validate_protected(src, broken)
    assert res2["ok"] is False
    joined = " ".join(res2["missing"])
    assert "E = mc^2" in joined or "$E = mc^2$" in joined
    assert r"\ref{fig:overview}" in joined
    # A repeated token count must be preserved.
    src_twice = r"\cite{a} and \cite{a}"
    out_once = r"\cite{a}"
    assert validate_protected(src_twice, out_once)["ok"] is False
    assert validate_protected(src_twice, r"\cite{a} 与 \cite{a}")["ok"] is True


def test_protected_math_scanning_edge_cases():
    assert protected_tokens("cost is \\$5 not math") == []
    src = r"inline \(a+b\) and display \[ x^2 \] and $$y = 1$$."
    toks = protected_tokens(src)
    assert r"\(a+b\)" in toks and r"\[ x^2 \]" in toks and "$$y = 1$$" in toks
    # Escaped dollars are not treated as math delimiters.
    assert protected_tokens(r"price \$5 and \$6") == []
    # Duplicate tokens appear once.
    assert protected_tokens(r"\ref{a} and \ref{a}") == [r"\ref{a}"]


# ---------------------------------------------------------------------------
# LaTeX
# ---------------------------------------------------------------------------

SAMPLE_TEX = r"""\documentclass[11pt]{article}
\usepackage{amsmath}
\usepackage{graphicx}
\newcommand{\model}{\textsc{Weave}}
\title{A Study of \model{} Systems\\for Testing}
\author{Ada Lovelace \and Alan Turing}
\begin{document}
\maketitle
% A leading comment
\begin{abstract}
We study \model{} systems in a controlled setting. Results hold at $p<0.05$ with \cite{ref1}.

A second abstract paragraph cites \citep{ref2}.
\end{abstract}

\section{Introduction}
\label{sec:intro}
This is the first paragraph with a citation \cite{a2024} and a reference to Table~\ref{tab:x}. It spans
multiple source lines.

This paragraph has an inline equation $x_i = \alpha_i + \beta$ and \textbf{bold text}.

\section{Method}
\subsection{Setup}
\begin{equation}
\label{eq:main}
L(\theta) = \sum_{i=1}^{n} \ell(x_i, y_i; \theta)
\end{equation}
The objective in Equation~\ref{eq:main} is minimized by gradient descent.

\begin{figure}[t]
\centering
\includegraphics[width=\linewidth]{plot.pdf}
\caption{A demo figure that should remain locked.}
\label{fig:plot}
\end{figure}

\paragraph{Run-in heading.} Text following a paragraph heading.
\begin{itemize}
\item First item
\item Second item
\end{itemize}

\section*{Acknowledgments}
Thanks to everyone.

\section{References}
\input{refs.tex}
\end{document}
"""


def test_tex_parse_structure_and_roundtrip():
    doc = parsers.parse_document("sample.tex", SAMPLE_TEX.encode("utf-8"))
    assert doc.title == r"A Study of \model{} Systems\\for Testing"
    assert "Ada Lovelace" in doc.authors and "Alan Turing" in doc.authors
    assert any("input" in w or "子文件" in w for w in doc.warnings)
    blocks = doc.blocks
    kinds = [b["kind"] for b in blocks]
    assert kinds[0] == "title"
    headings = [b for b in blocks if b["kind"] == "heading"]
    intro = next(b for b in headings if b["text"] == "Introduction")
    assert intro["level"] == 1 and intro["tex_cmd"] == "section"
    setup = next(b for b in headings if b["text"] == "Setup")
    assert setup["level"] == 2 and setup["tex_cmd"] == "subsection"
    ack = next(b for b in headings if b["text"] == "Acknowledgments")
    assert ack["tex_cmd"] == "section*"
    runin = next(b for b in headings if b["text"].startswith("Run-in heading"))
    assert runin["level"] == 4 and runin["tex_cmd"] == "paragraph"

    # Abstract: virtual heading + two paragraphs tagged env=abstract.
    abs_blocks = [b for b in blocks if (b.get("meta") or {}).get("env") == "abstract"]
    assert len(abs_blocks) == 3  # virtual heading + 2 paragraphs
    assert any(b["kind"] == "paragraph" and "second abstract" in b["text"] for b in abs_blocks)

    # Locked environments survive verbatim.
    eq = next(b for b in blocks if b["kind"] == "locked" and "\\begin{equation}" in b["text"])
    assert eq["text"].rstrip().endswith("\\end{equation}") and "L(\\theta)" in eq["text"]
    fig = next(b for b in blocks if b["kind"] == "locked" and "\\begin{figure}" in b["text"])
    assert "\\includegraphics" in fig["text"] and fig["meta"]["env"] == "figure"
    item = next(b for b in blocks if b["kind"] == "locked" and "\\begin{itemize}" in b["text"])
    assert fig["text"].rstrip().endswith("\\end{figure}") and item["meta"]["env"] == "itemize"

    # Hidden structural tokens: \maketitle, labels, \input; comments are hidden too.
    hidden = [b for b in blocks if b["kind"] == "locked" and (b.get("meta") or {}).get("hidden")]
    hidden_text = "\n".join(b["text"] for b in hidden)
    assert "\\maketitle" in hidden_text
    assert "\\label{sec:intro}" in hidden_text
    assert "\\input{refs.tex}" in hidden_text
    assert "% A leading comment" in hidden_text

    # References section locks following paragraphs (here \input only); acknowledgment isn't locked.
    ack_idx = blocks.index(ack)
    assert blocks[ack_idx + 1]["kind"] == "paragraph" and "Thanks" in blocks[ack_idx + 1]["text"]

    # Round-trip English export.
    tex = exporters.render_tex(blocks_as_segments(blocks), "en", doc.meta)
    assert tex.count("\\title{") == 1
    assert tex.count("\\maketitle") == 1
    assert tex.count("\\begin{abstract}") == 1 and tex.count("\\end{abstract}") == 1
    assert "\\section*{Acknowledgments}" in tex
    assert "\\paragraph{Run-in heading.}" in tex
    assert "\\begin{figure}[t]" in tex and "\\includegraphics[width=\\linewidth]{plot.pdf}" in tex
    assert "\\label{eq:main}" in tex and "\\label{sec:intro}" in tex
    assert "\\input{refs.tex}" in tex and "% A leading comment" in tex
    assert tex.count("\\end{document}") == 1
    assert tex.count("\\begin{document}") == 1
    # Title was removed from preamble then re-added once before \begin{document}.
    pre = tex.split("\\begin{document}")[0]
    assert pre.count("\\title{") == 1 and "\\author{Ada Lovelace" in pre

    # The export is itself parseable and keeps the same key structure.
    doc2 = parsers.parse_document("roundtrip.tex", tex.encode("utf-8"))
    h2 = [(b.get("level"), b.get("tex_cmd"), b["text"]) for b in doc2.blocks if b["kind"] == "heading"]
    assert (1, "section", "Introduction") in h2
    assert (2, "subsection", "Setup") in h2
    assert (1, "section*", "Acknowledgments") in h2
    # \input is preserved verbatim, so the import warning correctly repeats.
    assert any("refs.tex" in w for w in doc2.warnings)


def blocks_as_segments(blocks):
    out = []
    for b in blocks:
        seg = {
            "kind": b.get("kind"),
            "en": b.get("text", ""),
            "zh": b.get("text", ""),
            "tex_cmd": b.get("tex_cmd", "") or "",
            "tex_opt": b.get("tex_opt", "") or "",
            "level": b.get("level", 0) or 0,
            "meta": b.get("meta") or {},
            "en_source": b.get("text", ""),
        }
        out.append(seg)
    return out


def test_tex_missing_document_raises():
    with pytest.raises(parsers.ParseError):
        parsers.parse_document("bad.tex", b"\\section{No document env}")


def test_tex_translated_zh_render_note():
    doc = parsers.parse_document("sample.tex", SAMPLE_TEX.encode("utf-8"))
    segs = blocks_as_segments(doc.blocks)
    for s in segs:
        if s["kind"] == "paragraph" and "first paragraph" in s["en"]:
            s["zh"] = "这是第一段译文，引用 \\cite{a2024} 与表~\\ref{tab:x} 保持不变。"
    tex = exporters.render_tex(segs, "zh", doc.meta)
    assert "XeLaTeX" in tex and "ctex" in tex
    assert "这是第一段译文" in tex and "\\cite{a2024}" in tex
    # English remains in the locked figure and hidden commands.
    assert "\\includegraphics[width=\\linewidth]{plot.pdf}" in tex


# ---------------------------------------------------------------------------
# Markdown / TXT
# ---------------------------------------------------------------------------

def test_markdown_and_txt_parsing():
    md = (
        "---\ntitle: Front matter\n---\n\n# A Markdown Paper\n\n"
        "## Introduction\n\nFirst paragraph with a citation [@lee2025] and an equation $a^2+b^2=c^2$.\n\n"
        "```python\nprint('locked')\n```\n\n"
        "$$\nE = mc^2\n$$\n\n"
        "## References\n\n- Ref one\n- Ref two\n"
    )
    doc = parsers.parse_document("paper.md", md.encode("utf-8"))
    kinds = [(b["kind"], b.get("level"), b.get("text", "")[:30]) for b in doc.blocks]
    assert kinds[0][0] == "title" and kinds[0][2].startswith("A Markdown Paper")
    assert any(k[0] == "heading" and k[1] == 2 and "Introduction" in k[2] for k in kinds)
    locked = [b for b in doc.blocks if b["kind"] == "locked"]
    assert any("print('locked')" in b["text"] and b["meta"]["locked_type"] == "code" for b in locked)
    assert any("E = mc^2" in b["text"] and b["meta"]["locked_type"] == "equation" for b in locked)
    assert any("First paragraph" in b["text"] for b in doc.blocks if b["kind"] == "paragraph")

    txt = "A Plain Text Paper\n\nFirst paragraph.\n\nSecond paragraph with two lines\nstill one paragraph.\n"
    doc2 = parsers.parse_document("draft.txt", txt.encode("utf-8"))
    assert doc2.title == "A Plain Text Paper"
    assert [b["kind"] for b in doc2.blocks] == ["title", "paragraph", "paragraph"]
    assert "\n" in doc2.blocks[2]["text"]


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------

def _make_docx_bytes():
    from docx import Document

    d = Document()
    d.add_heading("Test Word Paper", level=0)  # Title style
    d.add_heading("Abstract", level=1)
    p = d.add_paragraph()
    p.add_run("This is an abstract with a citation (Smith, 2024) and an inline formula ")
    # A normal paragraph acts as the abstract text (no special abstract env in docx).
    d.add_heading("1 Introduction", level=1)
    d.add_paragraph("A paragraph with ")
    p2 = d.add_paragraph()
    r = p2.add_run("bold text")
    r.bold = True
    d.add_heading("1.1 Details", level=2)
    d.add_paragraph("First details paragraph.")
    table = d.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Method"
    table.cell(0, 1).text = "Score"
    table.cell(1, 0).text = "Ours"
    table.cell(1, 1).text = "91.2"
    d.add_heading("References", level=1)
    d.add_paragraph("[1] A. Author. A reference entry. 2024.")
    bio = io.BytesIO()
    d.save(bio)
    return bio.getvalue()


def test_docx_parse_and_export_roundtrip():
    data = _make_docx_bytes()
    doc = parsers.parse_document("word.docx", data)
    assert doc.title == "Test Word Paper"
    kinds = [b["kind"] for b in doc.blocks]
    assert kinds[0] == "title"
    headings = [(b.get("level"), b["text"]) for b in doc.blocks if b["kind"] == "heading"]
    assert (1, "1 Introduction") in headings and (2, "1.1 Details") in headings
    table = next(b for b in doc.blocks if b["kind"] == "table")
    assert "| Method | Score |" in table["text"] and "| Ours | 91.2 |" in table["text"]
    ref = next(b for b in doc.blocks if b["kind"] == "locked" and b["meta"]["locked_type"] == "reference")
    assert "A reference entry" in ref["text"]

    segs = blocks_as_segments(doc.blocks)
    for s in segs:
        if s["kind"] == "paragraph":
            s["zh"] = "中文译文：" + s["en"][:20]
    out = exporters.export_docx(segs, "bi", {"title": doc.title, "authors": doc.authors})
    from docx import Document

    d2 = Document(io.BytesIO(out))
    all_text = "\n".join(p.text for p in d2.paragraphs)
    assert "Test Word Paper" in all_text
    assert "中文译文：" in all_text
    table_rows = [[c.text for c in row.cells] for t in d2.tables for row in t.rows]
    assert any("Method" in row and "Score" in row for row in table_rows)
    assert any("Ours" in row and "91.2" in row for row in table_rows)
    assert any(p.style.name.startswith("Heading") for p in d2.paragraphs)
    # Export of a zh-only version should contain Chinese and not Chinese subtitle duplication.
    out_zh = exporters.export_docx(segs, "zh", {"title": doc.title, "authors": doc.authors})
    d3 = Document(io.BytesIO(out_zh))
    text3 = "\n".join(p.text for p in d3.paragraphs)
    assert "中文译文：" in text3


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _pdf_bytes():
    from reportlab.lib.pagesizes import letter
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    bio = io.BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=letter, title="A PDF Test Paper", author="Jane Doe")
    st = getSampleStyleSheet()
    story = [
        Paragraph("A PDF Test Paper Prepared for Parsing", st["Title"]),
        Spacer(1, 10),
        Paragraph("Jane Doe and John Roe", st["Normal"]),
        Spacer(1, 14),
        Paragraph("1 Introduction", st["Heading1"]),
        Paragraph("This is the first paragraph of the PDF paper. It should be merged from several lines into one paragraph and keep its words separated correctly.", st["BodyText"]),
        Spacer(1, 8),
        Paragraph("This is the second paragraph. It contains enough words to wrap across multiple lines so that the parser has to merge them back together correctly.", st["BodyText"]),
        Spacer(1, 10),
        Paragraph("2 Method", st["Heading1"]),
        Paragraph("We describe the method in a single paragraph. The method works well and has several properties that we discuss below in detail.", st["BodyText"]),
    ]
    doc.build(story)
    return bio.getvalue()


def test_pdf_parse_title_paragraph_merge_and_margin_filter():
    data = _pdf_bytes()
    doc = parsers.parse_document("paper.pdf", data)
    assert doc.title == "A PDF Test Paper Prepared for Parsing"
    assert doc.authors and "Jane" in doc.authors
    headings = [b["text"] for b in doc.blocks if b["kind"] == "heading"]
    assert "1 Introduction" in headings and "2 Method" in headings
    paragraphs = [b["text"] for b in doc.blocks if b["kind"] == "paragraph"]
    first = next(p for p in paragraphs if p.startswith("This is the first paragraph"))
    assert "words separated correctly" in first and first.count(".") >= 2
    second = next(p for p in paragraphs if p.startswith("This is the second paragraph"))
    assert "merge them back together correctly" in second
    # No page number leaks into the body.
    assert all(not p.strip().isdigit() for p in paragraphs)


def test_pdf_unknown_corrupt_raises():
    with pytest.raises(parsers.ParseError):
        parsers.parse_document("broken.pdf", b"not a pdf")


def test_dispatch_rejects_unknown_extension_and_empty():
    with pytest.raises(parsers.ParseError):
        parsers.parse_document("a.exe", b"xx")
    with pytest.raises(parsers.ParseError):
        parsers.parse_document("empty.txt", b"")


def test_generated_tex_escapes_plain_source_but_keeps_math_and_commands():
    segs = [
        {"kind": "title", "en": "Rates & Limits: 50% of x_y", "zh": "", "meta": {}, "level": 0},
        {"kind": "paragraph", "en": r"Rate is 95% & x_i with $x_i^2$ and \cite{a}.", "zh": "", "meta": {}, "level": 0},
        {"kind": "locked", "en": "[1] Smith & Jones (2024). 50% of x_y. http://example.org/a_b", "zh": "", "meta": {"locked_type": "reference"}, "level": 0},
        {"kind": "locked", "en": "a | b\nc | d", "zh": "", "meta": {"locked_type": "table"}, "level": 0},
    ]
    tex = exporters.render_tex(segs, "en", {"preamble": ""})
    assert r"\title{Rates \& Limits: 50\% of x\_y}" in tex
    assert r"Rate is 95\% \& x\_i with $x_i^2$ and \cite{a}." in tex
    assert r"Smith \& Jones (2024). 50\% of x\_y. http://example.org/a\_b" in tex
    assert r"\begin{verbatim}" in tex and "a | b" in tex and "c | d" in tex
    native = exporters.render_tex([{"kind": "paragraph", "en": r"50% & $x$ \textbf{ok}", "zh": "", "meta": {}, "level": 0}], "en", {"preamble": "\\documentclass{article}"})
    assert r"50% & $x$ \textbf{ok}" in native
