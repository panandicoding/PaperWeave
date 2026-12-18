"""Export editable segments to DOCX, PDF, LaTeX, Markdown, TXT and JSON."""
from __future__ import annotations

import io
import json
import os
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

import richtables

ACCENT = "1F5D53"
INK = "1B2623"
MUTED = "6B736D"
SHADE = "F7F3EB"


class ExportError(Exception):
    pass


def _value(seg: dict, lang: str, fallback: bool = True) -> str:
    primary = (seg.get(lang) or "").strip()
    if primary:
        return seg.get(lang) or ""
    if not fallback:
        return ""
    other = "en" if lang == "zh" else "zh"
    return (seg.get(other) or "").strip()


def _visible_nonseg(seg: dict) -> bool:
    meta = seg.get("meta") or {}
    if meta.get("hidden"):
        return False
    if seg.get("kind") == "locked" and meta.get("locked_type") in ("command", "comment"):
        return False
    return True


def _asset_file(assets_dir: str | None, seg: dict) -> str | None:
    """Resolve a figure's relative asset path safely inside uploads/<paper_id>."""
    if not assets_dir:
        return None
    rel = str((seg.get("meta") or {}).get("image") or "").replace("\\", "/").lstrip("/")
    if not rel or ".." in rel.split("/"):
        return None
    base = os.path.abspath(assets_dir)
    target = os.path.abspath(os.path.join(base, *rel.split("/")))
    if not (target == base or target.startswith(base + os.sep)):
        return None
    return target if os.path.isfile(target) else None


def _strip_caption_label(text: str) -> str:
    return re.sub(r"^\s*(?:Figure|Fig\.?|Table|图|表)\s*[A-Za-z]?\d+[A-Za-z]?\s*[.:：]?\s*", "", text or "", count=1).strip() or (text or "").strip()


# ===========================================================================
# LaTeX
# ===========================================================================

_TEX_PROTECT_RE = re.compile(
    r"(\$\$[\s\S]*?\$\$|\\\[\s\S]*?\\\]|\\\([\s\S]*?\\\)|(?<!\\)\$[^$\n]*?(?<!\\)\$|\\[A-Za-z@]+\*?(?:\[[^\]]*\])?(?:\{[^{}]*\})*|\\.)"
)
_TEX_ESCAPE_MAP = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
    "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
}


def _tex_escape_plain(text: str) -> str:
    """Escape plain text (PDF/DOCX/Markdown source) for generated LaTeX while
    keeping existing math ($...$, and LaTeX commands intact."""
    parts = _TEX_PROTECT_RE.split(text or "")
    out = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            out.append(part)
        else:
            out.append("".join(_TEX_ESCAPE_MAP.get(ch, ch) for ch in part))
    return "".join(out)


def _tex_locked_generated(seg: dict) -> str:
    """Render a locked plain-text block (from PDF/DOCX/MD) as compilable LaTeX."""
    meta = seg.get("meta") or {}
    lt = meta.get("locked_type") or ""
    raw = (seg.get("en") or "").rstrip()
    if not raw.strip():
        return raw
    if lt in ("table", "code"):
        if raw.startswith("```") and raw.endswith("```"):
            raw = re.sub(r"^```[^\n]*\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
        if "\\end{verbatim}" in raw:
            return _tex_escape_plain(raw)
        return "\\begin{verbatim}\n" + raw + "\n\\end{verbatim}"
    return _tex_escape_plain(raw)


def render_tex(segments: list[dict], lang: str, paper_meta: dict | None = None) -> str:
    paper_meta = paper_meta or {}
    preamble = (paper_meta.get("preamble") or "").strip()
    if not preamble:
        preamble = (
            "\\documentclass[11pt]{article}\n"
            "\\usepackage{amsmath,amssymb}\n"
            "\\usepackage{graphicx}\n"
            "\\usepackage{booktabs}\n"
            "\\usepackage{hyperref}\n"
            "\\usepackage{xcolor}\n"
        )
    generated = not bool((paper_meta.get("preamble") or "").strip())

    def tv(seg, key: str) -> str:
        val = _value(seg, key)
        return _tex_escape_plain(val) if generated else val

    title_seg = next((s for s in segments if s.get("kind") == "title"), None)
    title_val = tv(title_seg, lang) if title_seg else ""
    has_maketitle = any(
        s.get("kind") == "locked"
        and (s.get("meta") or {}).get("locked_type") == "command"
        and re.search(r"\\maketitle\b", s.get("en") or "")
        for s in segments
    )

    lines: list[str] = [preamble, ""]
    if title_val.strip():
        lines.append("\\title{" + title_val + "}")
        lines.append("")
    raw_author = (paper_meta.get("raw_author") or "").strip()
    if raw_author and "\\author" not in preamble:
        lines.append("\\author{" + raw_author + "}")
        lines.append("")
    lines.append("\\begin{document}")
    lines.append("")
    if title_val.strip() and not has_maketitle:
        lines.append("\\maketitle")
        lines.append("")

    in_abstract = False
    for seg in segments:
        kind = seg.get("kind")
        meta = seg.get("meta") or {}
        if kind == "locked":
            lt = meta.get("locked_type")
            if lt == "comment" or meta.get("hidden"):
                raw = seg.get("en") or ""
                if raw.strip():
                    lines.append(raw)
                    lines.append("")
                continue
            if lt == "command":
                raw = seg.get("en") or ""
                if raw.strip():
                    lines.append(raw)
                    lines.append("")
                continue
            if in_abstract:
                lines.append("\\end{abstract}")
                lines.append("")
                in_abstract = False
            raw_locked = _tex_locked_generated(seg) if generated else (seg.get("en") or "")
            lines.append(raw_locked)
            lines.append("")
            continue
        if not _visible_nonseg(seg):
            continue
        if kind == "title":
            continue
        if kind == "heading":
            if meta.get("env") == "abstract" and meta.get("virtual"):
                continue
            if in_abstract:
                lines.append("\\end{abstract}")
                lines.append("")
                in_abstract = False
            cmd = seg.get("tex_cmd") or {1: "section", 2: "subsection", 3: "subsubsection", 4: "paragraph"}.get(int(seg.get("level") or 1), "section")
            opt = ("[" + seg["tex_opt"] + "]") if seg.get("tex_opt") else ""
            val = tv(seg, lang)
            lines.append("\\" + cmd + opt + "{" + val + "}")
            lines.append("")
            continue
        if kind == "table":
            parsed = richtables.parse_table_markdown(_value(seg, lang))
            if parsed and parsed.get("rows"):
                rows = parsed["rows"]
                lines.append("\\begin{table}[htbp]")
                lines.append("\\centering")
                lines.append("\\begin{tabular}{" + "l" * parsed["width"] + "}")
                lines.append("\\toprule")
                for i, row in enumerate(rows):
                    lines.append(" & ".join(_tex_escape_plain(c) for c in row) + " \\\\")
                    if i == 0:
                        lines.append("\\midrule")
                lines.append("\\bottomrule")
                lines.append("\\end{tabular}")
                lines.append("\\end{table}")
                lines.append("")
            continue
        if kind == "figure":
            caption = _strip_caption_label(_value(seg, lang))
            lines.append("\\begin{figure}[htbp]")
            lines.append("\\centering")
            lines.append("\\fbox{\\parbox{0.82\\linewidth}{\\centering\\vspace{2.2em}插图\\vspace{2.2em}}}")
            if caption:
                lines.append("\\caption{" + _tex_escape_plain(caption) + "}")
            lines.append("\\end{figure}")
            lines.append("")
            continue
        # paragraph / other translatable
        is_abs = meta.get("env") == "abstract"
        if is_abs and not in_abstract:
            lines.append("\\begin{abstract}")
            lines.append("")
            in_abstract = True
        elif not is_abs and in_abstract:
            lines.append("\\end{abstract}")
            lines.append("")
            in_abstract = False
        val = tv(seg, lang)
        if val.strip():
            lines.append(val)
            lines.append("")
    if in_abstract:
        lines.append("\\end{abstract}")
        lines.append("")
    lines.append("\\end{document}")
    lines.append("")
    out = "\n".join(lines)
    if lang == "zh" and "ctex" not in preamble.lower() and "xecjk" not in preamble.lower():
        out = (
            "% PaperWeave 中文 LaTeX 稿：请使用 XeLaTeX 编译，并确认导言区已加载 ctex 或 xeCJK 宏包以支持中文。\n"
            + out
        )
    return out


# ===========================================================================
# DOCX
# ===========================================================================

def _set_style_font(style, latin: str, east: str, size=None, bold=None, color: str | None = None):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    style.font.name = latin
    if size is not None:
        style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    if color:
        style.font.color.rgb = RGBColor.from_string(color)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        rfonts.set(qn(attr), latin)
    rfonts.set(qn("w:eastAsia"), east)


def _fmt_run(run, latin: str = "Times New Roman", east: str = "Microsoft YaHei", size=None, bold=None, color: str | None = None, italic=None):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run.font.name = latin
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic
    if color:
        run.font.color.rgb = RGBColor.from_string(color)
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        rfonts.set(qn(attr), latin)
    rfonts.set(qn("w:eastAsia"), east)


def _shade_paragraph(par, fill: str = SHADE):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = par._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    ppr.append(shd)


def _left_border(par, color: str = ACCENT, size: int = 18, space: int = 8):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = par._p.get_or_add_pPr()
    pbdr = ppr.find(qn("w:pBdr"))
    if pbdr is None:
        pbdr = OxmlElement("w:pBdr")
        ppr.append(pbdr)
    left = OxmlElement("w:left")
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), str(size))
    left.set(qn("w:space"), str(space))
    left.set(qn("w:color"), color)
    pbdr.append(left)


def _add_page_field(par):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = par.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    txt = OxmlElement("w:t")
    txt.text = "1"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_sep)
    run._r.append(txt)
    run._r.append(fld_end)
    _fmt_run(run, size=9, color=MUTED)


def export_docx(segments: list[dict], lang: str, paper: dict, assets_dir: str | None = None,
                baseline: list[dict] | None = None) -> bytes:
    try:
        import docx_revisions
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches, Pt
    except Exception as exc:  # pragma: no cover
        raise ExportError("缺少 python-docx，无法导出 Word。") from exc

    bilingual = lang == "bi"
    doc = Document()
    writer = docx_revisions.Writer(doc) if baseline is not None else None
    for sec in doc.sections:
        sec.top_margin = Inches(0.95)
        sec.bottom_margin = Inches(0.95)
        sec.left_margin = Inches(1.05)
        sec.right_margin = Inches(1.05)

    styles = doc.styles
    _set_style_font(styles["Normal"], "Times New Roman", "Microsoft YaHei", 10.8, False, INK)
    pf = styles["Normal"].paragraph_format
    pf.line_spacing = 1.32
    pf.space_after = Pt(6)

    head_sizes = {1: 15.5, 2: 13.2, 3: 12.0, 4: 11.2}
    for lvl, size in head_sizes.items():
        try:
            st = styles["Heading %d" % lvl]
        except KeyError:
            continue
        _set_style_font(st, "Times New Roman", "Microsoft YaHei", size, True, INK)
        st.paragraph_format.space_before = Pt(14 if lvl == 1 else 10)
        st.paragraph_format.space_after = Pt(5)
        st.paragraph_format.keep_with_next = True
        st.paragraph_format.line_spacing = 1.16

    core = doc.core_properties
    core.title = paper.get("title") or ""
    core.author = paper.get("authors") or ""
    core.comments = "Exported by PaperWeave"

    def add_title(text: str, is_zh: bool = False):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(4)
        p.paragraph_format.space_after = Pt(5)
        p.paragraph_format.line_spacing = 1.18
        run = p.add_run(text)
        if is_zh:
            _fmt_run(run, "Times New Roman", "Microsoft YaHei", 15.5, True, ACCENT)
        else:
            _fmt_run(run, "Times New Roman", "Microsoft YaHei", 20, True, INK)
        return run

    def add_heading(text: str, level: int, is_zh: bool = False):
        level = max(1, min(int(level or 1), 4))
        p = doc.add_heading("", level=level)
        run = p.add_run(text)
        size = head_sizes[level] - (1.2 if is_zh and bilingual else 0)
        _fmt_run(run, "Times New Roman", "Microsoft YaHei", size, True, ACCENT if (is_zh and bilingual) else INK)
        return run

    def add_body(text: str, is_zh: bool = False, zh_in_bi: bool = False):
        p = doc.add_paragraph()
        pf2 = p.paragraph_format
        pf2.space_after = Pt(6 if not zh_in_bi else 9)
        pf2.line_spacing = 1.32 if not is_zh else 1.38
        if zh_in_bi:
            pf2.left_indent = Inches(0.16)
            pf2.space_before = Pt(1)
            _shade_paragraph(p, SHADE)
            _left_border(p, ACCENT, 18, 8)
        run = p.add_run(text)
        _fmt_run(run, "Times New Roman", "Microsoft YaHei", 10.8 if not is_zh else (10.4 if zh_in_bi else 10.8), False, INK)
        return run

    def add_locked(seg: dict):
        meta = seg.get("meta") or {}
        lt = meta.get("locked_type") or "locked"
        raw = (seg.get("en") or "").rstrip()
        if not raw.strip():
            return
        if lt == "reference":
            for chunk in _split_chunks(raw, 3000):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Inches(0.2)
                p.paragraph_format.first_line_indent = Inches(-0.2)
                p.paragraph_format.space_after = Pt(3)
                p.paragraph_format.line_spacing = 1.15
                run = p.add_run(chunk)
                _fmt_run(run, "Times New Roman", "Microsoft YaHei", 9.2, False, "303A36")
            return
        label = {
            "equation": "公式 · 保留原样",
            "table": "表格 · 保留原样",
            "code": "代码块 · 保留原样",
            "env": "LaTeX 环境 · 保留原样",
        }.get(lt, "锁定内容 · 保留原样")
        p_label = doc.add_paragraph()
        p_label.paragraph_format.space_before = Pt(3)
        p_label.paragraph_format.space_after = Pt(1)
        p_label.paragraph_format.keep_with_next = True
        r = p_label.add_run("— " + label + " —")
        _fmt_run(r, "Times New Roman", "Microsoft YaHei", 8.2, False, MUTED, italic=True)
        for chunk in _split_chunks(raw, 2600):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.12)
            p.paragraph_format.space_after = Pt(7)
            p.paragraph_format.line_spacing = 1.08
            _shade_paragraph(p, "F5F2EA")
            _left_border(p, "B9B2A4", 12, 6)
            run = p.add_run(chunk)
            _fmt_run(run, "Consolas", "Microsoft YaHei", 8.2, False, "3D4541")

    def add_table(before, after, is_zh):
        old = richtables.parse_table_markdown(before) if before else None
        new = richtables.parse_table_markdown(after) if after else None
        if (before and not old) or (after and not new):
            # Even temporarily malformed Markdown should remain reviewable.
            run = add_body(after, is_zh)
            if writer:
                writer.write(run, before, after)
            return
        if writer and old and new and (old["width"], len(old["rows"])) != (new["width"], len(new["rows"])):
            add_table(before, "", is_zh)
            add_table("", after, is_zh)
            return
        parsed = new or old
        if not parsed or not parsed.get("rows"):
            return
        rows = parsed["rows"]
        ncols = parsed["width"]
        table = doc.add_table(rows=len(rows), cols=ncols)
        try:
            table.style = "Table Grid"
        except Exception:
            pass
        table.autofit = True
        for i, row in enumerate(rows):
            if writer and (not old or not new):
                writer.row(table.rows[i], "ins" if new else "del")
            previous = old["rows"][i] if old else []
            for j in range(ncols):
                text = row[j] if j < len(row) else ""
                cell = table.cell(i, j)
                cell.text = ""
                p = cell.paragraphs[0]
                p.paragraph_format.space_after = Pt(1)
                p.paragraph_format.space_before = Pt(1)
                p.paragraph_format.line_spacing = 1.12
                run = p.add_run(text)
                _fmt_run(run, "Times New Roman", "Microsoft YaHei", 8.8 if not is_zh else 8.6, i == 0, INK)
                if writer:
                    prior = previous[j] if j < len(previous) else ""
                    writer.write(run, prior, text if new else "", paragraph=False)
        spacer = doc.add_paragraph()
        spacer.paragraph_format.space_after = Pt(3)

    def add_figure(seg: dict):
        path = _asset_file(assets_dir, seg)
        if path:
            p_img = doc.add_paragraph()
            p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_img.paragraph_format.space_before = Pt(6)
            p_img.paragraph_format.space_after = Pt(4)
            p_img.paragraph_format.keep_with_next = True
            width_in = 5.9
            try:
                from PIL import Image as PILImage  # optional
                with PILImage.open(path) as im:
                    iw, ih = im.size
                if iw and ih and (ih / iw) * width_in > 6.4:
                    width_in = 6.4 * iw / ih
            except Exception:
                pass
            try:
                p_img.add_run().add_picture(path, width=Inches(width_in))
            except Exception:
                pass

    def display_value(seg, side):
        if not seg:
            return ""
        if bilingual:
            value = seg.get(side) or ""
            if side == "zh" and value.strip() == (seg.get("en") or "").strip():
                return ""
        else:
            value = _value(seg, side)
        if not value.strip():
            return ""
        return value.strip() if seg.get("kind") == "figure" else value

    for old, new in docx_revisions.pairs(baseline, segments):
        seg = new or old
        if not _visible_nonseg(seg):
            continue
        kind = seg.get("kind")
        if kind == "locked":
            if new:
                add_locked(new)
            continue
        if kind == "figure" and new:
            add_figure(new)
        for side in (("en", "zh") if bilingual else (lang,)):
            before, after = display_value(old, side), display_value(new, side)
            if not before and not after:
                continue
            zh = side == "zh"
            if kind == "table":
                add_table(before, after, zh)
                continue
            if kind == "title":
                run = add_title(after, zh)
            elif kind == "heading":
                run = add_heading(after, int(seg.get("level") or 1), zh)
            elif kind == "paragraph":
                run = add_body(after, zh, zh_in_bi=zh and bilingual)
            elif kind == "figure":
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_after = Pt(3 if bilingual else 9)
                p.paragraph_format.line_spacing = 1.25
                run = p.add_run(after)
                _fmt_run(run, "Times New Roman", "Microsoft YaHei", 9.0, False, "4A554F", italic=not zh)
            else:
                continue
            if writer:
                writer.write(run, before, after)

    footer = doc.sections[0].footer
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _add_page_field(fp)

    bio = io.BytesIO()
    doc.save(bio)
    return bio.getvalue()


def _split_chunks(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks, cur = [], []
    size = 0
    for line in text.splitlines(keepends=True):
        if size + len(line) > limit and cur:
            chunks.append("".join(cur).rstrip("\n"))
            cur, size = [], 0
        cur.append(line)
        size += len(line)
    if cur:
        chunks.append("".join(cur).rstrip("\n"))
    return chunks or [text]


# ===========================================================================
# PDF (ReportLab)
# ===========================================================================

_PDF_FONTS: dict[str, str] | None = None


def _ensure_pdf_fonts() -> dict[str, str]:
    global _PDF_FONTS
    if _PDF_FONTS is not None:
        return _PDF_FONTS
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont

    cjk = "STSong-Light"
    candidates = [
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\Deng.ttf",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    for path in candidates:
        if path.lower().endswith(".ttc"):
            continue
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("PWHei", path))
                cjk = "PWHei"
                break
            except Exception:
                continue
    if cjk == "STSong-Light":
        try:
            pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        except Exception:
            pass
    _PDF_FONTS = {"cjk": cjk, "en": "Times-Roman", "en_bold": "Times-Bold", "mono": "Courier"}
    return _PDF_FONTS


def _pdf_escape(text: str) -> str:
    t = xml_escape(text or "", {'"': "&quot;"})
    t = t.replace("\t", "    ")
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    t = t.replace("\n", "<br/>")
    return t


def export_pdf(segments: list[dict], lang: str, paper: dict, assets_dir: str | None = None) -> bytes:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.lib.utils import ImageReader
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, KeepTogether, Table, TableStyle, Image as RLImage
    except Exception as exc:  # pragma: no cover
        raise ExportError("缺少 reportlab，无法导出 PDF。") from exc

    fonts = _ensure_pdf_fonts()
    cjk = fonts["cjk"]
    bilingual = lang == "bi"

    def st(name, **kw):
        base = dict(fontName=fonts["en"], fontSize=10.4, leading=16.2, textColor=colors.HexColor("#" + INK), spaceAfter=6)
        base.update(kw)
        return ParagraphStyle(name, **base)

    s_title_en = st("TitleEN", fontName=fonts["en_bold"], fontSize=19, leading=25, alignment=1, spaceBefore=4, spaceAfter=5)
    s_title_zh = st("TitleZH", fontName=cjk, fontSize=16, leading=23, alignment=1, textColor=colors.HexColor("#" + ACCENT), spaceAfter=10)
    head = {
        1: dict(fontName=fonts["en_bold"], fontSize=14.4, leading=19),
        2: dict(fontName=fonts["en_bold"], fontSize=12.6, leading=17.2),
        3: dict(fontName=fonts["en_bold"], fontSize=11.4, leading=15.8),
        4: dict(fontName=fonts["en_bold"], fontSize=10.7, leading=15),
    }
    s_heads_en = {lv: st("H%dEN" % lv, spaceBefore=11 if lv == 1 else 8, spaceAfter=4, keepWithNext=1, **kw) for lv, kw in head.items()}
    s_heads_zh = {lv: st("H%dZH" % lv, fontName=cjk, fontSize=kw["fontSize"] - 1.0, leading=kw["leading"] - 1, spaceBefore=2 if bilingual else 11, spaceAfter=5, keepWithNext=1, textColor=colors.HexColor("#" + (ACCENT if bilingual else INK)), wordWrap="CJK") for lv, kw in head.items()}
    s_body_en = st("BodyEN", fontSize=10.4, leading=16.2, spaceAfter=6.5)
    s_body_zh = st("BodyZH", fontName=cjk, fontSize=10.2, leading=17.2, spaceAfter=6.5, wordWrap="CJK", textColor=colors.HexColor("#1E2A27"))
    s_body_zh_bi = st("BodyZHBI", fontName=cjk, fontSize=9.9, leading=16.6, spaceAfter=9, leftIndent=9, rightIndent=2, wordWrap="CJK", textColor=colors.HexColor("#26332F"), backColor=colors.HexColor("#F8F5EE"), borderColor=colors.HexColor("#1F5D53"), borderWidth=0, borderPadding=(4, 5, 4, 7))
    s_label = st("Label", fontSize=7.8, leading=10, textColor=colors.HexColor("#" + MUTED), spaceBefore=2, spaceAfter=2, keepWithNext=1)
    s_locked = st("Locked", fontName=fonts["mono"], fontSize=7.2, leading=9.8, textColor=colors.HexColor("#3D4541"), backColor=colors.HexColor("#F5F2EA"), borderPadding=(5, 6, 5, 6), leftIndent=2, rightIndent=1, spaceAfter=8, splitLongWords=1)
    s_ref = st("Ref", fontSize=8.8, leading=12.4, leftIndent=11, firstLineIndent=-11, spaceAfter=3.5, textColor=colors.HexColor("#303A36"), splitLongWords=1)

    story = []

    def para(text: str, style):
        if not (text or "").strip():
            return
        story.append(Paragraph(_pdf_escape(text), style))

    def para_locked(seg: dict):
        meta = seg.get("meta") or {}
        lt = meta.get("locked_type") or "locked"
        raw = (seg.get("en") or "").rstrip()
        if not raw.strip():
            return
        if lt == "reference":
            for chunk in _split_chunks(raw, 3200):
                story.append(Paragraph(_pdf_escape(chunk), s_ref))
            story.append(Spacer(1, 2))
            return
        label = {"equation": "公式 · 保留原样", "table": "表格 · 保留原样", "code": "代码块 · 保留原样", "env": "LaTeX 环境 · 保留原样"}.get(lt, "锁定内容 · 保留原样")
        chunks = _split_chunks(raw, 1800)
        for i, chunk in enumerate(chunks):
            if i == 0:
                story.append(Paragraph(_pdf_escape("— " + label + " —"), s_label))
            story.append(Paragraph(_pdf_escape(chunk), s_locked))

    s_cap_en = st("CapEN", fontSize=8.8, leading=12.2, alignment=1, textColor=colors.HexColor("#4A554F"), spaceBefore=3, spaceAfter=9)
    s_cap_zh = st("CapZH", fontName=cjk, fontSize=8.6, leading=13.0, alignment=1, textColor=colors.HexColor("#4A554F"), wordWrap="CJK", spaceBefore=1, spaceAfter=9)

    def add_table(md: str, is_zh: bool):
        parsed = richtables.parse_table_markdown(md or "")
        if not parsed or not parsed.get("rows"):
            return
        rows = parsed["rows"]
        ncols = parsed["width"]
        cstyle = ParagraphStyle(
            "TC", fontName=cjk if is_zh else fonts["en"], fontSize=7.6, leading=9.8,
            textColor=colors.HexColor("#" + INK), wordWrap="CJK" if is_zh else None,
        )
        data = [[Paragraph(_pdf_escape(row[j] if j < len(row) else ""), cstyle) for j in range(ncols)] for row in rows]
        tbl = Table(data, repeatRows=1, hAlign="LEFT")
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F3EFE5")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CFC7B5")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3.5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]))
        story.append(KeepTogether([tbl, Spacer(1, 7)]))

    def add_figure(seg: dict, lang_: str, bilingual_: bool):
        path = _asset_file(assets_dir, seg)
        if path:
            try:
                iw, ih = ImageReader(path).getSize()
                max_w, max_h = 170.0 * mm, 150.0 * mm
                scale = min(max_w / max(iw, 1), max_h / max(ih, 1))
                img = RLImage(path, width=iw * scale, height=ih * scale)
                img.hAlign = "CENTER"
                story.append(KeepTogether([Spacer(1, 3), img, Spacer(1, 3)]))
            except Exception:
                pass
        en_cap = (seg.get("en") or "").strip()
        zh_cap = (seg.get("zh") or "").strip()
        caps: list[tuple[str, bool]] = []
        if bilingual_:
            if en_cap:
                caps.append((en_cap, False))
            if zh_cap and zh_cap != en_cap:
                caps.append((zh_cap, True))
        elif lang_ == "zh":
            val = zh_cap or en_cap
            if val:
                caps.append((val, True))
        else:
            val = en_cap or zh_cap
            if val:
                caps.append((val, False))
        for text, is_zh in caps:
            story.append(Paragraph(_pdf_escape(text), s_cap_zh if is_zh else s_cap_en))

    for seg in segments:
        if not _visible_nonseg(seg):
            continue
        kind = seg.get("kind")
        if kind == "locked":
            para_locked(seg)
            continue
        en_val = _value(seg, "en")
        zh_val = _value(seg, "zh")
        if kind == "table":
            add_table(en_val, False)
            if bilingual and zh_val.strip() and zh_val.strip() != en_val.strip():
                add_table(zh_val, True)
            continue
        if kind == "figure":
            add_figure(seg, lang, bilingual)
            continue
        if bilingual:
            if kind == "title":
                if (seg.get("en") or "").strip():
                    para(seg.get("en"), s_title_en)
                if (seg.get("zh") or "").strip():
                    para(seg.get("zh"), s_title_zh)
            elif kind == "heading":
                lv = max(1, min(int(seg.get("level") or 1), 4))
                if (seg.get("en") or "").strip():
                    story.append(Paragraph(_pdf_escape(seg.get("en")), s_heads_en[lv]))
                if (seg.get("zh") or "").strip():
                    story.append(Paragraph(_pdf_escape(seg.get("zh")), s_heads_zh[lv]))
            else:
                if (seg.get("en") or "").strip():
                    story.append(Paragraph(_pdf_escape(seg.get("en")), s_body_en))
                if (seg.get("zh") or "").strip() and (seg.get("zh") or "").strip() != (seg.get("en") or "").strip():
                    story.append(Paragraph(_pdf_escape(seg.get("zh")), s_body_zh_bi))
                elif (seg.get("zh") or "").strip():
                    story.append(Paragraph(_pdf_escape(seg.get("zh")), s_body_zh))
        elif lang == "zh":
            val = zh_val
            if kind == "title":
                para(val, s_title_zh)
            elif kind == "heading":
                lv = max(1, min(int(seg.get("level") or 1), 4))
                story.append(Paragraph(_pdf_escape(val), s_heads_zh[lv]))
            else:
                para(val, s_body_zh)
        else:
            val = en_val
            if kind == "title":
                para(val, s_title_en)
            elif kind == "heading":
                lv = max(1, min(int(seg.get("level") or 1), 4))
                story.append(Paragraph(_pdf_escape(val), s_heads_en[lv]))
            else:
                para(val, s_body_en)

    bio = io.BytesIO()
    try:
        doc = SimpleDocTemplate(
            bio, pagesize=A4,
            leftMargin=20 * mm, rightMargin=20 * mm, topMargin=19 * mm, bottomMargin=18 * mm,
            title=paper.get("title") or "PaperWeave export", author=paper.get("authors") or "",
        )

        def on_page(canvas, d):
            canvas.saveState()
            canvas.setFont(fonts["en"], 8)
            canvas.setFillColor(colors.HexColor("#8A8F88"))
            canvas.drawCentredString(A4[0] / 2.0, 10 * mm, str(d.page))
            canvas.restoreState()

        doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    except Exception as exc:
        raise ExportError("生成 PDF 失败：%s" % str(exc)[:160]) from exc
    return bio.getvalue()


# ===========================================================================
# Markdown / TXT / JSON
# ===========================================================================

def export_markdown(segments: list[dict], lang: str, paper: dict) -> str:
    bilingual = lang == "bi"
    out: list[str] = []

    def blockquote(text: str) -> str:
        return "\n".join("> " + line if line else ">" for line in text.splitlines())

    def emit_locked(seg: dict):
        meta = seg.get("meta") or {}
        lt = meta.get("locked_type") or "locked"
        raw = (seg.get("en") or "").rstrip()
        if not raw.strip():
            return
        if lt == "reference":
            out.append(raw)
        else:
            fence = "```"
            label = {"equation": "latex", "table": "text", "code": "", "env": "latex"}.get(lt, "text")
            if "```" in raw:
                fence = "~~~~"
            out.append(fence + label + "\n" + raw + "\n" + fence)

    for seg in segments:
        if not _visible_nonseg(seg):
            continue
        if seg.get("kind") == "locked":
            emit_locked(seg)
            out.append("")
            continue
        kind = seg.get("kind")
        en_val = _value(seg, "en")
        zh_val = _value(seg, "zh")
        if bilingual:
            if kind == "title":
                out.append("# " + en_val if en_val.strip() else "")
                if (seg.get("zh") or "").strip():
                    out.append("## " + seg["zh"])
            elif kind == "heading":
                lv = max(1, min(int(seg.get("level") or 1), 6))
                out.append("#" * lv + " " + (seg.get("en") or "").strip())
                if (seg.get("zh") or "").strip():
                    out.append("**" + seg["zh"].strip() + "**")
            elif kind == "table":
                if (seg.get("en") or "").strip():
                    out.append(seg["en"].strip())
                if (seg.get("zh") or "").strip() and (seg.get("zh") or "").strip() != (seg.get("en") or "").strip():
                    out.append(seg["zh"].strip())
            elif kind == "figure":
                if (seg.get("en") or "").strip():
                    out.append(seg["en"].strip())
                if (seg.get("zh") or "").strip() and (seg.get("zh") or "").strip() != (seg.get("en") or "").strip():
                    out.append(blockquote(seg["zh"].strip()))
            else:
                if (seg.get("en") or "").strip():
                    out.append(seg["en"].strip())
                if (seg.get("zh") or "").strip() and (seg.get("zh") or "").strip() != (seg.get("en") or "").strip():
                    out.append(blockquote(seg["zh"].strip()))
                elif (seg.get("zh") or "").strip():
                    out.append(seg["zh"].strip())
        elif lang == "zh":
            if kind == "title":
                out.append("# " + zh_val if zh_val.strip() else "")
            elif kind == "heading":
                lv = max(1, min(int(seg.get("level") or 1), 6))
                out.append("#" * lv + " " + zh_val.strip())
            else:
                out.append(zh_val.strip())
        else:
            if kind == "title":
                out.append("# " + en_val if en_val.strip() else "")
            elif kind == "heading":
                lv = max(1, min(int(seg.get("level") or 1), 6))
                out.append("#" * lv + " " + en_val.strip())
            else:
                out.append(en_val.strip())
        out.append("")
    return "\n".join(out).strip() + "\n"


def export_txt(segments: list[dict], lang: str, paper: dict) -> str:
    bilingual = lang == "bi"
    out: list[str] = []

    def emit_locked(seg: dict):
        meta = seg.get("meta") or {}
        lt = meta.get("locked_type") or "locked"
        raw = (seg.get("en") or "").rstrip()
        if not raw.strip():
            return
        if lt == "reference":
            out.append(raw)
        else:
            label = {"equation": "公式（保留原样）", "table": "表格（保留原样）", "code": "代码（保留原样）", "env": "LaTeX 内容（保留原样）"}.get(lt, "锁定内容（保留原样）")
            out.append("[" + label + "]\n" + raw)

    for i, seg in enumerate(segments):
        if not _visible_nonseg(seg):
            continue
        if seg.get("kind") == "locked":
            emit_locked(seg)
            out.append("")
            continue
        kind = seg.get("kind")
        en_val = _value(seg, "en")
        zh_val = _value(seg, "zh")
        if kind == "table":
            en_val = richtables.table_to_tsv(en_val)
            zh_val = richtables.table_to_tsv(zh_val)
        if bilingual:
            if kind == "title":
                if (seg.get("en") or "").strip():
                    out.append(seg["en"].strip())
                if (seg.get("zh") or "").strip():
                    out.append(seg["zh"].strip())
            elif kind == "heading":
                if (seg.get("en") or "").strip():
                    out.append(seg["en"].strip())
                if (seg.get("zh") or "").strip():
                    out.append(seg["zh"].strip())
            elif kind == "table":
                if en_val.strip():
                    out.append(en_val.strip())
                if zh_val.strip() and zh_val.strip() != en_val.strip():
                    out.append(zh_val.strip())
            else:
                if (seg.get("en") or "").strip():
                    out.append(seg["en"].strip())
                if (seg.get("zh") or "").strip() and (seg.get("zh") or "").strip() != (seg.get("en") or "").strip():
                    out.append(seg["zh"].strip())
        elif lang == "zh":
            if zh_val.strip():
                out.append(zh_val.strip())
        else:
            if en_val.strip():
                out.append(en_val.strip())
        out.append("")
    text = "\n".join(out)
    text = re.sub(r"\n{4,}", "\n\n\n", text).strip() + "\n"
    if bilingual:
        head = "《%s》双语对照稿（PaperWeave 导出）\n\n" % (paper.get("title") or "未命名论文")
        text = head + text
    return text


def export_json(paper: dict, segments: list[dict], glossary: list[dict], revisions: list[dict]) -> str:
    payload = {
        "format": "paperweave-backup",
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "paper": paper,
        "segments": segments,
        "glossary": glossary,
        "revisions": revisions,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
