"""Document import parsers: PDF, DOCX, LaTeX, Markdown and plain text.

All parsers return a ParsedDoc with a flat list of blocks:
    kind: title | heading | paragraph | locked
Locked blocks carry raw text and are never translated.  For LaTeX, structural
commands and comments are kept as hidden locked blocks so that a single-language
.tex file can be reconstructed from the editable blocks.
"""
from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import richtables

MAX_FILE_BYTES = 40 * 1024 * 1024


class ParseError(Exception):
    pass


@dataclass
class ParsedDoc:
    title: str
    authors: str = ""
    venue: str = ""
    blocks: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    # Binary assets extracted during parsing (e.g. figure crops), each item:
    # {"path": "blocks/xxx.png", "data": <bytes>} relative to uploads/<paper_id>/.
    assets: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def clean_text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f]", "", value)
    return value.strip()


def stem_name(filename: str) -> str:
    base = Path(filename or "未命名").name
    stem = re.sub(r"\.[A-Za-z0-9]{1,8}$", "", base).strip()
    return stem or "未命名论文"


def valid_title(value: str | None) -> bool:
    if not value:
        return False
    v = value.strip()
    if len(v) < 4 or len(v) > 300:
        return False
    low = v.lower()
    bad = ("untitled", "microsoft word", "layout", "document1", "unknown", "researchgate")
    if low.endswith((".pdf", ".docx", ".doc", ".tex", ".dvi", ".tmp")):
        return False
    if any(b in low for b in bad) and len(v) < 40:
        return False
    if not re.search(r"[A-Za-z\u4e00-\u9fff]{3}", v):
        return False
    return True


def strip_span_commands(text: str) -> str:
    """Very small LaTeX-to-readable reducer used for labels and metadata."""
    out = text
    # Drop invisible / non-text arguments.
    for name in ("label", "vspace", "hspace", "cite", "citep", "citet", "ref", "eqref", "autoref", "thanks", "footnote"):
        out = re.sub(r"\\" + name + r"\*?(?:\[[^\]]*\])?\{[^{}]*\}", " ", out)
    # Keep the text argument of common formatting commands.
    for _ in range(4):
        out = re.sub(
            r"\\(?:textbf|textit|emph|textsc|texttt|textrm|textsf|underline|text|mathrm|mathbf|mathit|operatorname|textsuperscript|textsubscript)\s*\{([^{}]*)\}",
            r"\1",
            out,
        )
    out = out.replace("\\\\", " ").replace("\\&", "&").replace("\\%", "%").replace("\\_", "_")
    out = re.sub(r"\\[a-zA-Z@]+\*?(?:\[[^\]]*\])?", " ", out)
    out = out.replace("{", "").replace("}", "").replace("$", "").replace("~", " ")
    return re.sub(r"\s+", " ", out).strip()


def _is_refs_heading(text: str) -> bool:
    plain = strip_span_commands(text).strip().lower().rstrip(":：.。")
    return plain in {"references", "reference", "bibliography", "works cited", "参考文献"}


def assign_sections(blocks: list[dict]) -> None:
    """Fill ``section`` for every block from heading structure.

    The shallowest heading level actually present is treated as the top level,
    so documents whose sections start at ``##`` (Markdown) or a deeper
    LaTeX sectioning level still get correct section labels for their paragraphs.
    """
    current_label = ""
    current_level: int | None = None
    for b in blocks:
        if b.get("kind") == "heading":
            level = max(1, int(b.get("level") or 1))
            label = strip_span_commands(b.get("text", "")) or "正文"
            if current_level is None or level <= current_level:
                current_level = level
                current_label = label
            b["section"] = current_label
        else:
            b["section"] = b.get("section") or current_label


def _block(kind: str, text: str, **kw) -> dict:
    b = {"kind": kind, "text": clean_text(text)}
    b.update(kw)
    return b


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _pdf_blocks(page) -> list[dict]:
    pw, ph = float(page.rect.width), float(page.rect.height)
    d = page.get_text("dict")
    out: list[dict] = []
    for b in d.get("blocks", []):
        if b.get("type") != 0:
            continue
        spans = []
        raw_lines = []
        for line in b.get("lines", []):
            # Keep whitespace-only spans (they carry word spacing in many PDFs);
            # only skip lines that contain no visible characters at all.
            all_spans = [s for s in line.get("spans", []) if (s.get("text") or "") != ""]
            if not any((s.get("text") or "").strip() for s in all_spans):
                continue
            raw_lines.append(all_spans)
            spans.extend(all_spans)
        if not raw_lines:
            continue

        # Join lines, repairing hyphenated English line breaks.
        merged = ""
        for line_spans in raw_lines:
            lt = "".join(s.get("text", "") for s in line_spans).strip()
            if not lt:
                continue
            # Some span sequences already include a leading space.
            if not merged:
                merged = lt
            elif re.search(r"[A-Za-z]-$", merged) and re.match(r"[a-z]", lt):
                merged = merged[:-1] + lt
            elif re.search(r"[一-鿿]$", merged) and re.match(r"[一-鿿]", lt):
                merged += lt
            elif merged.endswith(" ") or lt.startswith(" "):
                merged += lt
            else:
                merged += " " + lt
        merged = re.sub(r"[ \t]+", " ", merged).strip()
        if not merged:
            continue

        size_weight: dict[float, int] = {}
        bold_chars = 0
        total_chars = 0
        for s in spans:
            txt = (s.get("text") or "").strip()
            if not txt:
                continue
            size = round(float(s.get("size") or 10.0), 1)
            size_weight[size] = size_weight.get(size, 0) + len(txt)
            flags = int(s.get("flags") or 0)
            font = (s.get("font") or "").lower()
            is_bold = bool(flags & 16) or any(k in font for k in ("bold", "black", "heavy", "semibold", "demi"))
            if is_bold:
                bold_chars += len(txt)
            total_chars += len(txt)
        dom_size = max(size_weight.items(), key=lambda kv: kv[1])[0] if size_weight else 10.0
        bold_ratio = bold_chars / max(total_chars, 1)
        x0, y0, x1, y1 = [float(v) for v in b.get("bbox", (0, 0, 0, 0))]
        line_heights = []
        for line in b.get("lines", []):
            try:
                lb = line.get("bbox", (0, 0, 0, 0))
                lh = float(lb[3]) - float(lb[1])
                if lh > 1:
                    line_heights.append(lh)
            except Exception:
                pass
        line_h = (sum(line_heights) / len(line_heights)) if line_heights else max(y1 - y0, 8.0)
        out.append(
            {
                "text": merged,
                "size": dom_size,
                "line_h": line_h,
                "n_lines": max(1, len(line_heights)),
                "bold": bold_ratio >= 0.62,
                "bold_ratio": bold_ratio,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "w": x1 - x0,
                "h": y1 - y0,
                "pw": pw,
                "ph": ph,
                "page": page.number,
            }
        )
    return out


def _margin_filter(pages_blocks: list[list[dict]]) -> None:
    """Remove page numbers, running headers and footers in place."""
    margin_keys: dict[tuple[int, str], set[int]] = {}
    for pi, blocks in enumerate(pages_blocks):
        for b in blocks:
            ph = b["ph"]
            in_margin = (b["y0"] < ph * 0.055 or b["y1"] > ph * 0.935) and not b.get("_rich")
            b["_margin"] = in_margin
            if in_margin:
                key = re.sub(r"\d+", "#", b["text"].lower())
                key = re.sub(r"\s+", " ", key).strip()[:80]
                margin_keys.setdefault((pi, key), set())
    # Count distinct pages for each normalized margin text.
    key_pages: dict[str, set[int]] = {}
    for pi, blocks in enumerate(pages_blocks):
        for b in blocks:
            if b.get("_margin"):
                key = re.sub(r"\d+", "#", b["text"].lower())
                key = re.sub(r"\s+", " ", key).strip()[:80]
                key_pages.setdefault(key, set()).add(pi)

    drop_ids: set[int] = set()
    for blocks in pages_blocks:
        for b in blocks:
            t = b["text"].strip()
            # Drop arXiv identifier stamps wherever they sit (often a vertical
            # block at the left margin that is not captured by y-range filters).
            if len(t) < 120 and re.match(r"^arxiv:\s*\d{4}\.\d{4,5}(?:v\d+)?\s*\[", t.lower()):
                drop_ids.add(id(b))
                continue
            if not b.get("_margin"):
                continue
            key = re.sub(r"\d+", "#", t.lower())
            key = re.sub(r"\s+", " ", key).strip()[:80]
            pages_seen = len(key_pages.get(key, ()))
            page_like = bool(
                re.fullmatch(r"(?:page\s*)?#(?:\s*(?:/|of)\s*#)?", key)
                or re.fullmatch(r"[ivxlcdm]+", key)
                or re.match(r"^arxiv:\s*\d", key)
                or re.match(r"^(?:preprint|under review|published as|proceedings of)\b", key) and len(key) < 90
            )
            arxiv_stamp = bool(re.match(r"^arxiv:\s*\d{4}\.\d{4,5}(?:v\d+)?\s*\[", t.strip().lower())) and len(t) < 120
            if page_like or arxiv_stamp or (len(t) < 120 and pages_seen >= 2):
                drop_ids.add(id(b))
    for blocks in pages_blocks:
        blocks[:] = [b for b in blocks if id(b) not in drop_ids]


def _reading_order(blocks: list[dict], pw: float) -> list[dict]:
    if len(blocks) <= 1:
        return list(blocks)
    narrow = [b for b in blocks if b["w"] < pw * 0.47 and len(b["text"]) > 2]
    left = [b for b in narrow if (b["x0"] + b["x1"]) / 2 < pw * 0.5 - pw * 0.015]
    right = [b for b in narrow if (b["x0"] + b["x1"]) / 2 > pw * 0.5 + pw * 0.015]
    two_col = (
        len(narrow) >= 4
        and len(left) >= 2
        and len(right) >= 2
        and min(len(left), len(right)) >= 0.25 * len(narrow)
        and len(left) + len(right) >= 0.55 * len(blocks)
    )
    if not two_col:
        return sorted(blocks, key=lambda b: (round(b["y0"], 1), b["x0"]))
    narrow_ids = {id(b) for b in narrow}
    body_top = min(b["y0"] for b in narrow)
    body_bottom = max(b["y1"] for b in narrow)
    above = [b for b in blocks if id(b) not in narrow_ids and b["y1"] <= body_top + 4]
    below = [b for b in blocks if id(b) not in narrow_ids and b["y0"] >= body_bottom - 4 and id(b) not in {id(a) for a in above}]
    middle = [b for b in blocks if id(b) not in narrow_ids and id(b) not in {id(a) for a in above} and id(b) not in {id(c) for c in below}]
    key = lambda b: (round(b["y0"], 1), b["x0"])  # noqa: E731
    return (
        sorted(above, key=key)
        + sorted(left, key=key)
        + sorted(right, key=key)
        + sorted(middle, key=key)
        + sorted(below, key=key)
    )


def _join_pdf_text(left: str, right: str) -> str:
    right = right.strip()
    if not left:
        return right
    if re.search(r"[A-Za-z]-$", left) and re.match(r"[a-z]", right):
        return left[:-1] + right
    return (left.rstrip() + " " + right).strip()


def _merge_pdf_lines(blocks: list[dict], body_size: float) -> list[dict]:
    """Merge adjacent line-blocks that belong to the same PDF paragraph.

    Many PDFs (including ReportLab output) emit one block per text line.  Lines
    are merged only when font size, page, column position and vertical leading
    all agree, while paragraph indentation and larger paragraph gaps split.
    """
    if not blocks:
        return blocks
    merged: list[dict] = []
    for cur in blocks:
        if not merged:
            merged.append(dict(cur))
            continue
        prev = merged[-1]
        can = False
        if (
            prev["page"] == cur["page"]
            and abs(prev["size"] - cur["size"]) <= 0.65
            and not prev.get("_rich")
            and not cur.get("_rich")
        ):
            gap = cur["y0"] - prev["y1"]
            line_h = max(float(prev.get("line_h") or 0), float(cur.get("line_h") or 0), 6.0)
            pw = float(prev.get("pw") or 612.0)
            pc = (prev["x0"] + prev["x1"]) / 2.0
            cc = (cur["x0"] + cur["x1"]) / 2.0
            centered_prev = abs(pc - pw / 2.0) <= pw * 0.075
            centered_cur = abs(cc - pw / 2.0) <= pw * 0.075
            if prev["size"] >= body_size * 1.15:
                # Multi-line display titles / headings.
                if -0.6 * line_h <= gap <= max(7.0, 0.42 * line_h):
                    if centered_prev and centered_cur and abs(pc - cc) <= pw * 0.08:
                        can = True
                    elif abs(cur["x0"] - prev["x0"]) <= 5.0:
                        can = True
            else:
                # Body paragraphs: wrapped lines share the margin (or return to it
                # after an indented first line); a further-indented line starts a
                # new paragraph, as does a larger vertical gap.
                if -0.75 * line_h <= gap <= max(4.0, 0.45 * line_h) + 0.6:
                    dx = cur["x0"] - prev["x0"]
                    if dx <= 4.5:
                        # A hanging-indent continuation line in smaller type
                        # (references, footnotes) moves right but keeps tight leading.
                        if not (prev["size"] < body_size * 0.93 and dx > 4.5):
                            can = True
                    if (
                        not can
                        and prev["size"] < body_size * 0.93
                        and 4.5 < dx <= 22.0
                        and gap <= 0.24 * line_h
                        and not re.match(r"^\s*(?:\[\d+\]|\(?\d+[.)]\s|[A-Z][a-z]+,\s+[A-Z])", cur["text"])
                    ):
                        can = True
        if can:
            prev["text"] = re.sub(r"[ 	]+", " ", _join_pdf_text(prev["text"], cur["text"])).strip()
            prev["x0"] = min(prev["x0"], cur["x0"])
            prev["x1"] = max(prev["x1"], cur["x1"])
            prev["y1"] = max(prev["y1"], cur["y1"])
            prev["w"] = prev["x1"] - prev["x0"]
            prev["h"] = prev["y1"] - prev["y0"]
            # Keep line_h / bold information representative for the merged paragraph.
            prev["line_h"] = max(float(prev.get("line_h") or 0), float(cur.get("line_h") or 0))
            prev["n_lines"] = int(prev.get("n_lines") or 1) + int(cur.get("n_lines") or 1)
            prev["bold"] = bool(prev.get("bold")) and bool(cur.get("bold"))
            prev["bold_ratio"] = min(float(prev.get("bold_ratio") or 0), float(cur.get("bold_ratio") or 0))
        else:
            merged.append(dict(cur))
    return merged


def _weighted_median_size(all_blocks: list[dict]) -> float:
    pairs = sorted((b["size"], len(b["text"])) for b in all_blocks if len(b["text"]) > 20)
    if not pairs:
        pairs = sorted((b["size"], len(b["text"])) for b in all_blocks)
    if not pairs:
        return 10.0
    total = sum(w for _, w in pairs)
    acc = 0
    for size, w in pairs:
        acc += w
        if acc >= total * 0.5:
            return size
    return pairs[-1][0]


def _looks_like_authors(text: str) -> bool:
    t = text.strip()
    if not t or len(t) > 320:
        return False
    if "@" in t:
        return True
    if re.search(r"\b(University|Institute|College|Department|Laboratory|School|Academy|Microsoft|Google|Meta|OpenAI|DeepMind|Research|Inc\.|Ltd\.)\b", t):
        return True
    words = re.findall(r"[A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff.'-]*", t)
    if not (2 <= len(words) <= 24):
        return False
    if t.endswith((".", "?", "!")) and len(words) > 6:
        return False
    caps = sum(1 for w in words if w[0].isupper())
    commas = t.count(",") + len(re.findall(r"\band\b", t))
    return caps / max(len(words), 1) >= 0.55 and commas >= 1


# --- Rich layout detection (PDF tables & figures) ---------------------------

_PDF_CAPTION_RE = re.compile(
    r"^(Table|Figure|Fig\.?)\s+([A-Za-z]?\d+[A-Za-z]?)(?:\s*[.:：]|\s+[—–-])\s+",
    re.IGNORECASE,
)


def _pdf_caption_kind(text: str) -> tuple[str, str] | None:
    m = _PDF_CAPTION_RE.match((text or "").strip())
    if not m:
        return None
    label_word = "Figure" if m.group(1).lower().startswith("fig") else "Table"
    return ("table" if label_word == "Table" else "figure"), "%s %s" % (label_word, m.group(2))


def _pdf_visual_lines(page, exclude_boxes=()) -> list[dict]:
    """Group page words into visual lines (cells in one PDF row may be separate blocks)."""
    try:
        words = page.get_text("words")
    except Exception:
        return []
    recs = []
    for item in words:
        x0, y0, x1, y1, text = item[0], item[1], item[2], item[3], item[4]
        if not (text or "").strip():
            continue
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if any(bx0 - 1 <= cx <= bx1 + 1 and by0 - 1 <= cy <= by1 + 1 for bx0, by0, bx1, by1 in exclude_boxes):
            continue
        recs.append([float(x0), float(y0), float(x1), float(y1), str(text)])
    recs.sort(key=lambda r: (r[1], r[0]))
    lines: list[dict] = []
    for r in recs:
        placed = False
        for ln in reversed(lines[-8:]):
            h = min(r[3] - r[1], ln["y1"] - ln["y0"])
            overlap = min(r[3], ln["y1"]) - max(r[1], ln["y0"])
            if (h > 0 and overlap > 0.45 * h) or abs((r[1] + r[3]) / 2 - (ln["y0"] + ln["y1"]) / 2) < 2.8:
                ln["ws"].append(r)
                ln["y0"] = min(ln["y0"], r[1])
                ln["y1"] = max(ln["y1"], r[3])
                ln["x0"] = min(ln["x0"], r[0])
                ln["x1"] = max(ln["x1"], r[2])
                placed = True
                break
        if not placed:
            lines.append({"ws": [r], "y0": r[1], "y1": r[3], "x0": r[0], "x1": r[2]})
    for ln in lines:
        ln["ws"].sort(key=lambda z: z[0])
        ln["text"] = " ".join(w[4] for w in ln["ws"])
    lines.sort(key=lambda z: (z["y0"], z["x0"]))
    return lines


def _pdf_split_cells(line: dict, gap: float = 8.0) -> list[dict]:
    ws = line.get("ws") or []
    if not ws:
        return []
    groups: list[list] = [[ws[0]]]
    for prev, w in zip(ws, ws[1:]):
        if w[0] - prev[2] >= gap:
            groups.append([w])
        else:
            groups[-1].append(w)
    cells = []
    for grp in groups:
        text = " ".join(str(w[4]) for w in grp).strip()
        cells.append({"text": text, "x0": grp[0][0], "x1": grp[-1][2]})
    return cells


def _pdf_detect_table(page, cap_bbox, lines: list[dict]) -> dict | None:
    """Find the tabular text block adjacent to a "Table N." caption."""
    cx0, cy0, cx1, cy1 = [float(v) for v in cap_bbox]
    ph = float(page.rect.height)

    def scan(seq: list[dict], upward: bool) -> list[tuple[dict, list[dict]]]:
        ordered = sorted(seq, key=lambda l: -l["y1"] if upward else l["y0"])
        out: list[tuple[dict, list[dict]]] = []
        prev_edge = cy0 if upward else cy1
        for ln in ordered:
            cells = _pdf_split_cells(ln, 8.0)
            if len(cells) < 2:
                break
            edge = ln["y1"] if upward else ln["y0"]
            gap = (prev_edge - edge) if upward else (edge - prev_edge)
            if gap > 30.0 or gap < -2.5:
                break
            out.append((ln, cells))
            prev_edge = ln["y0"] if upward else ln["y1"]
        return out

    above = [l for l in lines if l["y1"] <= cy0 + 0.8 and l["y1"] >= cy0 - min(440.0, ph * 0.55)]
    below = [l for l in lines if l["y0"] >= cy1 - 0.8 and l["y0"] <= cy1 + min(300.0, ph * 0.4)]
    up = scan(above, True)
    down = scan(below, False)
    if len(up) < len(down):
        chosen, caption_above = down, True
    else:
        chosen, caption_above = list(reversed(up)), False
    if len(chosen) < 2:
        return None

    raw_rows = [cells for _, cells in chosen]
    ncols = max(len(r) for r in raw_rows)
    if ncols < 2:
        return None
    min_cells = max(2, int(math.ceil(ncols * 0.6)))
    rows: list[list[str]] = []
    used_lines: list[dict] = []
    group_lines: list[tuple[dict, list[dict]]] = []
    for ln, cells in chosen:
        if len(cells) < min_cells:
            # A short spanning header row (e.g. "Development | Language holdouts")
            # stays as table metadata rather than leaking into body paragraphs.
            if not rows:
                group_lines.append((ln, cells))
            continue
        rows.append([re.sub(r"\s+", " ", c["text"]).strip() for c in cells] + [""] * (ncols - len(cells)))
        used_lines.append(ln)
    if len(rows) < 2:
        return None
    group_header = ""
    if group_lines:
        bits: list[str] = []
        for _ln, cells in group_lines:
            for c in cells:
                t = re.sub(r"\s+", " ", c["text"]).strip()
                if t:
                    bits.append(t)
        group_header = " · ".join(bits)
        used_lines = [ln for ln, _ in group_lines] + used_lines
    x0 = min(l["x0"] for l in used_lines)
    y0 = min(l["y0"] for l in used_lines)
    x1 = max(l["x1"] for l in used_lines)
    y1 = max(l["y1"] for l in used_lines)
    return {
        "type": "table",
        "bbox": (x0, y0, x1, y1),
        "markdown": richtables.grid_to_markdown(rows),
        "caption_above": caption_above,
        "rows": len(rows),
        "cols": ncols,
        "group_header": group_header,
    }


def _pdf_clusters(rects: list[tuple], gap: float = 16.0) -> list[list[float]]:
    clusters: list[list[float]] = []
    for r in rects:
        clusters.append([float(r[0]), float(r[1]), float(r[2]), float(r[3])])
    changed = True
    while changed:
        changed = False
        out: list[list[float]] = []
        for r in clusters:
            merged = False
            for c in out:
                if not (r[2] + gap < c[0] or r[0] - gap > c[2] or r[3] + gap < c[1] or r[1] - gap > c[3]):
                    c[0] = min(c[0], r[0]); c[1] = min(c[1], r[1])
                    c[2] = max(c[2], r[2]); c[3] = max(c[3], r[3])
                    merged = True
                    changed = True
                    break
            if not merged:
                out.append(r)
        clusters = out
    return clusters


def _pdf_crop_png(page, bbox: tuple) -> bytes:
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except Exception:  # pragma: no cover
        import fitz  # type: ignore
    try:
        clip = fitz.Rect(*bbox)
        zoom = 2.2
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
        if pix.width > 2000:
            zoom = zoom * 2000.0 / pix.width
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
        return pix.tobytes("png")
    except Exception:
        return b""


def _pdf_detect_figure(page, cap_bbox, lines: list[dict], table_boxes: list[tuple]) -> dict | None:
    """Locate a chart/figure graphic adjacent to a "Figure N." caption and crop it."""
    cx0, cy0, cx1, cy1 = [float(v) for v in cap_bbox]
    pw, ph = float(page.rect.width), float(page.rect.height)
    rects: list[tuple] = []
    try:
        for path in page.get_drawings():
            r = path.get("rect")
            if r is None:
                continue
            if (r.width < 0.08 and r.height < 0.08):
                continue
            if r.width > pw * 0.72 and r.height < 1.6:
                continue  # full-width header/footer rules
            mx, my = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            if any(tx0 <= mx <= tx1 and ty0 <= my <= ty1 for tx0, ty0, tx1, ty1 in table_boxes):
                continue
            if cx0 - 2 <= mx <= cx1 + 2 and cy0 - 2 <= my <= cy1 + 2:
                continue
            rects.append((r.x0, r.y0, r.x1, r.y1))
    except Exception:
        pass
    try:
        for info in page.get_image_info():
            r = info.get("bbox")
            if r and len(r) == 4:
                rects.append(tuple(float(v) for v in r))
    except Exception:
        pass
    if not rects:
        return None
    near = [
        r for r in rects
        if (cy0 - min(430.0, ph * 0.55) <= r[3] <= cy0 + 4) or (cy1 - 4 <= r[1] <= cy1 + min(300.0, ph * 0.4))
    ]
    best = None
    for c in _pdf_clusters(near, 16.0):
        w, h = c[2] - c[0], c[3] - c[1]
        if w < pw * 0.14 or h < 22.0 or w * h < 1100.0:
            continue
        if c[3] <= cy0 + 2 and -2 <= cy0 - c[3] <= 90:
            gap, side = cy0 - c[3], "above"
        elif c[1] >= cy1 - 2 and -2 <= c[1] - cy1 <= 90:
            gap, side = c[1] - cy1, "below"
        else:
            continue
        if best is None or gap < best[0]:
            best = (gap, side, c)
    if best is None:
        return None
    _, side, c = best
    bb = list(c)
    # Absorb closely adjacent text labels (panel letters, axis titles) just outside the graphic bbox.
    for _ in range(3):
        changed = False
        for l in lines:
            if side == "above" and l["y1"] > cy0 - 0.5:
                continue
            if side == "below" and l["y0"] < cy1 + 0.5:
                continue
            if l["x1"] < bb[0] - 12 or l["x0"] > bb[2] + 12:
                continue
            if l["y1"] < bb[1] - 5 or l["y0"] > bb[3] + 5:
                continue
            nb = [min(bb[0], l["x0"]), min(bb[1], l["y0"]), max(bb[2], l["x1"]), max(bb[3], l["y1"])]
            if nb != bb:
                bb = nb
                changed = True
        if not changed:
            break
    pad = 3.0
    x0, y0, x1, y1 = max(0.0, bb[0] - pad), max(0.0, bb[1] - pad), min(pw, bb[2] + pad), min(ph, bb[3] + pad)
    if side == "above":
        y1 = min(y1, cy0 - 1.0)
    else:
        y0 = max(y0, cy1 + 1.0)
    if x1 - x0 < 30 or y1 - y0 < 20:
        return None
    return {"type": "figure", "bbox": (x0, y0, x1, y1), "caption_above": side == "below"}


def _pdf_rich_items(page, pblocks: list[dict], page_index: int, assets: list[dict]) -> set[int]:
    """Tag caption blocks, create figure assets and return ids of text blocks to drop."""
    caps: list[tuple[dict, str, str]] = []
    for b in pblocks:
        kind_info = _pdf_caption_kind(b.get("text", ""))
        if kind_info:
            caps.append((b, kind_info[0], kind_info[1]))
    if not caps:
        return set()
    cap_boxes = [(b["x0"], b["y0"], b["x1"], b["y1"]) for b, _, _ in caps]
    lines = _pdf_visual_lines(page, cap_boxes)
    rich: list[tuple[dict, dict]] = []
    table_boxes: list[tuple] = []
    for b, kind, label in caps:
        if kind != "table":
            continue
        info = _pdf_detect_table(page, (b["x0"], b["y0"], b["x1"], b["y1"]), lines)
        if not info:
            continue
        info.update({"label": label, "caption_text": b.get("text", "")})
        table_boxes.append(info["bbox"])
        rich.append((b, info))
    fig_idx = 0
    for b, kind, label in caps:
        if kind != "figure":
            continue
        info = _pdf_detect_figure(page, (b["x0"], b["y0"], b["x1"], b["y1"]), lines, table_boxes)
        if not info:
            continue
        png = _pdf_crop_png(page, info["bbox"])
        if not png:
            continue
        fig_idx += 1
        rel = "blocks/pdf_p%d_fig%d.png" % (page_index + 1, fig_idx)
        assets.append({"path": rel, "data": png})
        info.update({"label": label, "caption_text": b.get("text", ""), "asset_path": rel})
        rich.append((b, info))
    if not rich:
        return set()
    drop_ids: set[int] = set()
    cap_ids = {id(b) for b, _, _ in caps}
    for b in pblocks:
        if id(b) in cap_ids:
            continue
        cx, cy = (b["x0"] + b["x1"]) / 2, (b["y0"] + b["y1"]) / 2
        for _, info in rich:
            x0, y0, x1, y1 = info["bbox"]
            if x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2:
                drop_ids.add(id(b))
                break
    for cap_b, info in rich:
        cap_b["_rich"] = info
    return drop_ids


def parse_pdf(data: bytes, filename: str) -> ParsedDoc:
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except Exception:  # pragma: no cover
        try:
            import fitz  # type: ignore
        except Exception as exc:
            raise ParseError("缺少 PyMuPDF，无法解析 PDF。") from exc

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ParseError("PDF 文件无法打开，可能已损坏或被加密。") from exc

    if doc.needs_pass:
        raise ParseError("PDF 已加密，请先移除密码保护后再导入。")
    if doc.page_count > 400:
        raise ParseError("PDF 页数超过 400 页，暂不支持。")

    md = doc.metadata or {}
    pages_blocks: list[list[dict]] = []
    assets: list[dict] = []
    for pi, page in enumerate(doc):
        pblocks = _pdf_blocks(page)
        drop_ids = _pdf_rich_items(page, pblocks, pi, assets)
        if drop_ids:
            pblocks = [b for b in pblocks if id(b) not in drop_ids]
        pages_blocks.append(pblocks)
    _margin_filter(pages_blocks)
    ordered: list[dict] = []
    for pi, blocks in enumerate(pages_blocks):
        pw = blocks[0]["pw"] if blocks else float(doc[pi].rect.width)
        ordered.extend(_reading_order(blocks, pw))

    if not ordered:
        raise ParseError("未能从 PDF 提取到文本。若为扫描版，请先做 OCR，或改传 DOCX / LaTeX。")

    # Drop a table-of-contents block (often generated on the first page of
    # arXiv/Preprint PDFs) so TOC entries are not mistaken for paper sections.
    toc_skip: set[int] = set()
    toc_start_idx = None
    toc_page = None
    for idx, b in enumerate(ordered):
        if b.get("page", 0) <= 2 and re.fullmatch(r"(?i)(?:table\s+of\s+)?contents", re.sub(r"\s+", " ", b["text"]).strip()):
            toc_start_idx = idx
            toc_page = b.get("page", 0)
            break
    if toc_start_idx is not None:
        end = toc_start_idx
        while end < len(ordered) and ordered[end].get("page") == toc_page:
            end += 1
        while end < len(ordered) and ordered[end].get("page", 0) <= toc_page + 1:
            t = re.sub(r"\s+", " ", ordered[end]["text"]).strip()
            if len(t) <= 190 and not t.endswith(".") and re.search(r"\s+\d{1,3}$", t):
                end += 1
            else:
                break
        toc_skip = set(range(toc_start_idx, end))
    if toc_skip:
        ordered = [b for idx, b in enumerate(ordered) if idx not in toc_skip]
    if not ordered:
        raise ParseError("未能从 PDF 提取到正文。")

    body_size = _weighted_median_size(ordered)
    ordered = _merge_pdf_lines(ordered, body_size)

    # --- Title detection on the first page -------------------------------
    first_blocks = [b for b in ordered if b["page"] == 0]
    title_candidate = None
    cands = [
        b for b in first_blocks
        if 4 <= len(b["text"]) <= 360
        and b["size"] >= body_size * 1.18
        and b["y0"] < b["ph"] * 0.48
        and not re.fullmatch(r"[\d\s./-]+", b["text"])
    ]
    if cands:
        title_candidate = sorted(cands, key=lambda b: (-b["size"], b["y0"]))[0]

    meta_title = md.get("title") if valid_title(md.get("title")) else ""
    title_text = title_candidate["text"] if title_candidate else (meta_title or stem_name(filename))
    title_text = re.sub(r"\s+", " ", title_text).strip()
    if len(title_text) > 280:
        title_text = meta_title or title_text[:280]

    authors = ""
    raw_author = (md.get("author") or "").strip()
    if raw_author and len(raw_author) < 250 and not re.search(r"microsoft word|admin|user|unknown", raw_author, re.I):
        authors = raw_author

    blocks: list[dict] = []
    if title_candidate:
        blocks.append(_block("title", title_text, meta={"source": "pdf_layout"}))
    elif valid_title(title_text):
        blocks.append(_block("title", title_text, meta={"virtual": True, "source": "metadata"}))

    # Authors line right below title (only if PDF metadata lacks authors).
    skip_ids: set[int] = set()
    if title_candidate:
        if not authors:
            below = sorted(
                [b for b in first_blocks if b is not title_candidate and b["y0"] >= title_candidate["y1"] - 2 and b["y0"] <= title_candidate["y1"] + 95],
                key=lambda b: b["y0"],
            )
            for b in below[:2]:
                if b["size"] <= title_candidate["size"] * 0.98 and _looks_like_authors(b["text"]):
                    authors = re.sub(r"\s+", " ", b["text"]).strip()
                    skip_ids.add(id(b))
                    break
        skip_ids.add(id(title_candidate))

    lock_refs = False
    saw_heading = False
    seen_abstract = False
    for b in ordered:
        if id(b) in skip_ids:
            continue
        text = re.sub(r"\s+", " ", b["text"]).strip()
        if not text:
            continue
        if len(text) > 12000:
            text = text[:12000].rsplit(" ", 1)[0]

        rich = b.get("_rich")
        if rich:
            label = rich.get("label") or ""
            if rich.get("type") == "table":
                tbl_block = _block(
                    "table", rich.get("markdown", ""),
                    meta={
                        "source": "pdf_layout", "table": True, "label": label,
                        "rows": rich.get("rows"), "cols": rich.get("cols"),
                        "group_header": rich.get("group_header") or "",
                    },
                )
                cap_block = _block(
                    "paragraph", text,
                    meta={"source": "pdf_layout", "caption": True, "caption_for": "table", "label": label},
                )
                if rich.get("caption_above"):
                    blocks.append(cap_block)
                    blocks.append(tbl_block)
                else:
                    blocks.append(tbl_block)
                    blocks.append(cap_block)
            elif rich.get("type") == "figure":
                blocks.append(
                    _block(
                        "figure", text,
                        meta={
                            "source": "pdf_layout", "figure": True, "caption": True,
                            "image": rich.get("asset_path", ""), "label": label,
                        },
                    )
                )
            continue

        if lock_refs:
            blocks.append(_block("locked", text, meta={"locked_type": "reference", "label": "参考文献"}))
            continue

        num_m = re.match(r"^(\d{1,2})(?:\.(\d{1,2}))?(?:\.(\d{1,2}))?\.?\s+[A-Z]", text)
        roman_m = re.match(r"^([IVXLC]+)\.\s+\S", text)
        letter_m = re.match(r"^([A-Z])\.\s+\S", text)
        heading = False
        words = len(re.findall(r"\S+", text))
        ends_bad = text.endswith((",", ";", ":", "，", "；", "："))
        ends_terminal = bool(re.search(r"[.?!。！？]$", text))
        looks_sentence = ends_terminal and len(text) > 55
        math_ratio = sum(1 for ch in text if ch in "=+^_√∑∫") / max(len(text), 1)
        if 2 <= len(text) <= 170 and words <= 26 and not ends_bad and math_ratio < 0.02:
            if num_m and len(text) <= 90 and words <= 14 and not ends_terminal:
                heading = True
            elif (roman_m or letter_m) and len(text) <= 100 and words <= 15 and not ends_terminal and not looks_sentence:
                heading = True
            elif (b["size"] > body_size * 1.09) and not looks_sentence:
                heading = True
            elif (b["bold"] or b["bold_ratio"] >= 0.7) and len(text) <= 100 and b["size"] >= body_size * 0.97 and not looks_sentence:
                heading = True
            elif re.match(r"^(Abstract|References|Acknowledg(e)?ments?|Appendix|Appendices|Keywords)\b", text) and len(text) <= 40 and not text.endswith("."):
                heading = True

        # "Abstract—text..." inline abstract opening without a separate heading.
        if not saw_heading and not heading and not seen_abstract:
            m_abs = re.match(r"^(?:Abstract|ABSTRACT)\s*[.:—–-]\s*(.+)$", text)
            if m_abs and len(text) > 80:
                blocks.append(_block("heading", "Abstract", level=1, meta={"virtual": True, "synthetic": True}))
                saw_heading = True
                seen_abstract = True
                blocks.append(_block("paragraph", m_abs.group(1).strip()))
                continue

        if heading:
            plain = strip_span_commands(text)
            if _is_refs_heading(plain):
                level = 1
                lock_refs = True
                blocks.append(_block("heading", text, level=level, meta={"synthetic": True}))
                saw_heading = True
                continue
            if num_m:
                level = 1 + sum(1 for g in num_m.groups()[1:] if g)
            elif roman_m:
                level = 2 if (len(roman_m.group(1)) == 1 and roman_m.group(1) not in ("I", "V", "X")) else 1
            elif letter_m:
                level = 2
            elif re.match(r"^(Abstract|Contents|Acknowledg(e)?ments?|Appendix|Appendices)\b", plain, re.I):
                level = 1
            elif b["size"] >= body_size * 1.2:
                level = 1
            elif b["size"] >= body_size * 1.07:
                level = 2
            else:
                level = 3 if (b["size"] >= body_size * 0.99 and text[:1].islower()) else 2
            if plain.lower() == "abstract":
                seen_abstract = True
            blocks.append(_block("heading", text, level=level))
            saw_heading = True
            continue

        blocks.append(_block("paragraph", text))

    assign_sections(blocks)
    # Remove a leading synthetic Abstract heading if no paragraph followed before next heading? harmless.
    if not any(b["kind"] in ("paragraph", "heading") for b in blocks):
        raise ParseError("PDF 中没有识别到可编辑的正文段落。")

    authors = authors or ""
    return ParsedDoc(
        title=title_text if valid_title(title_text) else stem_name(filename),
        authors=authors[:300],
        venue="",
        blocks=blocks,
        meta={"pages": doc.page_count, "pdf_title": meta_title, "preamble": "", "warnings": []},
        assets=assets,
    )


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _omml_text(el) -> str:
    """Turn a small OMML subtree into readable linear math text."""
    ln = _local(el.tag)
    if ln == "t":
        return el.text or ""
    children = list(el)
    if ln == "f" and len(children) >= 2:  # fraction
        return f"{_omml_text(children[0])}/{_omml_text(children[1])}"
    if ln in ("sSup", "sSub", "sSubSup"):
        parts = {_local(c.tag): _omml_text(c) for c in children}
        base = parts.get("e", "")
        sub = parts.get("sub", "")
        sup = parts.get("sup", "")
        return base + (f"_{sub}" if sub else "") + (f"^{sup}" if sup else "")
    if ln == "rad":
        parts = {_local(c.tag): _omml_text(c) for c in children}
        deg = parts.get("deg", "")
        return ("root(" + deg + "," if deg else "sqrt(") + parts.get("e", "") + ")"
    if ln == "d":  # delimiter
        beg = end = ""
        for c in children:
            if _local(c.tag) == "dPr":
                for p in c:
                    if _local(p.tag) == "begChr":
                        beg = p.get(f"{{{M_NS}}}val", p.get("val", "("))
                    if _local(p.tag) == "endChr":
                        end = p.get(f"{{{M_NS}}}val", p.get("val", ")"))
        inner = "".join(_omml_text(c) for c in children if _local(c.tag) == "e")
        return (beg or "(") + inner + (end or ")")
    if ln == "nary":
        parts = {_local(c.tag): _omml_text(c) for c in children}
        return parts.get("chr", "∑") + ("_" + parts["sub"] if parts.get("sub") else "") + ("^" + parts["sup"] if parts.get("sup") else "") + " " + parts.get("e", "")
    return "".join(_omml_text(c) for c in children)


def _paragraph_text(p) -> str:
    """Extract paragraph text while keeping inline OMML formulas as $...$."""
    root = p._p
    out: list[str] = []

    def walk(el):
        tag = el.tag
        if not isinstance(tag, str):
            return
        ln = _local(tag)
        ns = tag[1:].split("}", 1)[0] if tag.startswith("{") else ""
        if ns == W_NS:
            if ln == "pPr":
                return
            if ln == "t":
                out.append(el.text or "")
                return
            if ln == "tab":
                out.append(" ")
                return
            if ln in ("br", "cr"):
                out.append(" ")
                return
            if ln in ("instrText", "delText") or ln == "rPr":
                return
            for c in el:
                walk(c)
            return
        if ns == M_NS:
            if ln == "oMath":
                mt = _omml_text(el).strip()
                if mt:
                    out.append(" $" + mt + "$ ")
                return
            if ln == "oMathPara":
                for c in el:
                    walk(c)
                return
        if tag.startswith("{"):
            for c in el:
                walk(c)

    for child in root:
        walk(child)
    return clean_text("".join(out))


def _is_heading_style(name: str) -> int:
    low = name.strip().lower()
    m = re.match(r"(?:heading|标题)\s*(\d+)", low)
    if m:
        return max(1, min(int(m.group(1)), 6))
    if low in ("section", "chapter"):
        return 1
    return 0


def parse_docx(data: bytes, filename: str) -> ParsedDoc:
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except Exception as exc:  # pragma: no cover
        raise ParseError("缺少 python-docx，无法解析 Word 文档。") from exc

    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise ParseError("Word 文档无法打开，请确认是有效的 .docx 文件（不支持旧版 .doc）。") from exc

    core = doc.core_properties
    core_title = core.title if valid_title(core.title) else ""
    core_author = (core.author or "").strip()
    if re.search(r"microsoft|admin|user|unknown", core_author, re.I):
        core_author = ""

    raw_blocks: list[dict] = []
    assets: list[dict] = []
    img_counter = 0
    skip_children: set[int] = set()
    lock_refs = False
    has_title_style = False
    warnings: list[str] = []

    children = list(doc.element.body.iterchildren())
    for idx, child in enumerate(children):
        if id(child) in skip_children:
            continue
        if child.tag == qn("w:p"):
            p = Paragraph(child, doc)
            style_name = (p.style.name if p.style is not None else "") or ""
            style_low = style_name.strip().lower()
            text = _paragraph_text(p)
            has_omml_para = bool(child.findall(".//{%s}oMathPara" % M_NS))
            blips = child.findall(".//{%s}blip" % A_NS)
            if blips:
                rid = blips[0].get("{%s}embed" % R_NS)
                part = doc.part.related_parts.get(rid) if rid else None
                blob = getattr(part, "blob", None) if part is not None else None
                if blob:
                    suffix = Path(str(getattr(part, "partname", "image.png"))).suffix.lower()
                    if suffix not in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff"):
                        ct = str(getattr(part, "content_type", "")).lower()
                        suffix = ".jpg" if "jpeg" in ct else ".png"
                    img_counter += 1
                    rel = "blocks/docx_img_%d%s" % (img_counter, suffix)
                    assets.append({"path": rel, "data": blob})
                    cap_text = ""
                    cap_label = "Figure %d" % img_counter
                    attached_prev = False
                    prev_blk = raw_blocks[-1] if raw_blocks else None
                    if (
                        prev_blk
                        and prev_blk.get("kind") == "paragraph"
                        and (prev_blk.get("meta") or {}).get("caption_for") == "figure"
                    ):
                        prev = raw_blocks.pop()
                        cap_text = prev.get("text") or ""
                        cap_label = (prev.get("meta") or {}).get("label") or cap_label
                        attached_prev = True
                    ci_self = _pdf_caption_kind(text)
                    if not attached_prev and ci_self and ci_self[0] == "figure":
                        cap_text = text
                        cap_label = ci_self[1]
                    if not cap_text and idx + 1 < len(children) and children[idx + 1].tag == qn("w:p"):
                        np = Paragraph(children[idx + 1], doc)
                        ntext = _paragraph_text(np).strip()
                        nci = _pdf_caption_kind(ntext)
                        nstyle = ((np.style.name if np.style is not None else "") or "").strip().lower()
                        if nci and nci[0] == "figure":
                            cap_text = ntext
                            cap_label = nci[1]
                            skip_children.add(id(children[idx + 1]))
                        elif nstyle.startswith("caption") and ntext and re.match(r"^figure\b", ntext, re.I):
                            cap_text = ntext
                    raw_blocks.append(
                        _block(
                            "figure", cap_text,
                            meta={
                                "source": "docx_layout", "figure": True, "caption": True,
                                "image": rel, "label": cap_label,
                            },
                        )
                    )
                    if text and text != cap_text:
                        raw_blocks.append(_block("paragraph", text))
                    continue
            if not text:
                if has_omml_para:
                    math_blocks = child.findall(".//{%s}oMathPara" % M_NS)
                    mt = " ".join(_omml_text(m).strip() for m in math_blocks).strip()
                    if mt:
                        raw_blocks.append(_block("locked", mt, meta={"locked_type": "equation", "label": "Word 公式"}))
                continue

            if style_low in ("title",) or style_low == "标题":
                raw_blocks.append(_block("title", text, meta={"source": "docx_title"}))
                has_title_style = True
                continue
            level = _is_heading_style(style_name)
            if not level and re.match(r"^heading\s*\d", p.style.name if False else ""):
                level = 1
            if level:
                plain = text.strip()
                if _is_refs_heading(plain):
                    lock_refs = True
                else:
                    lock_refs = False
                raw_blocks.append(_block("heading", text, level=min(level, 4)))
                continue

            if lock_refs:
                raw_blocks.append(_block("locked", text, meta={"locked_type": "reference", "label": "参考文献"}))
                continue

            cap_info = _pdf_caption_kind(text)
            if style_low.startswith("caption") or cap_info:
                cap_meta: dict[str, Any] = {"caption": True}
                if cap_info:
                    cap_meta["caption_for"] = cap_info[0]
                    cap_meta["label"] = cap_info[1]
                raw_blocks.append(_block("paragraph", text, meta=cap_meta))
            else:
                raw_blocks.append(_block("paragraph", text))
        elif child.tag == qn("w:tbl"):
            try:
                table = Table(child, doc)
                rows = []
                for row in table.rows:
                    cells = []
                    seen = set()
                    for cell in row.cells:
                        if id(cell._tc) in seen:
                            continue
                        seen.add(id(cell._tc))
                        cells.append(re.sub(r"\s+", " ", cell.text).strip())
                    if any(cells):
                        rows.append(cells)
                if rows:
                    ncols = max(len(r) for r in rows)
                    rows = [r + [""] * (ncols - len(r)) for r in rows]
                    raw_blocks.append(
                        _block(
                            "table", richtables.grid_to_markdown(rows),
                            meta={"source": "docx_layout", "table": True, "rows": len(rows), "cols": ncols},
                        )
                    )
            except Exception:
                warnings.append("有一个 Word 表格未能读取，已跳过。")

    title_block = next((b for b in raw_blocks if b["kind"] == "title"), None)
    if title_block and title_block["text"]:
        title = title_block["text"]
    elif core_title:
        title = core_title
        raw_blocks.insert(0, _block("title", core_title, meta={"virtual": True, "source": "core_title"}))
    else:
        title = stem_name(filename)

    if not any(b["kind"] in ("paragraph", "heading", "table", "figure") for b in raw_blocks):
        raise ParseError("Word 文档中没有读取到正文段落。")

    assign_sections(raw_blocks)
    return ParsedDoc(
        title=title[:300],
        authors=core_author[:300],
        venue="",
        blocks=raw_blocks,
        warnings=warnings,
        meta={"preamble": "", "warnings": warnings, "has_title_style": has_title_style},
        assets=assets,
    )


# ---------------------------------------------------------------------------
# LaTeX
# ---------------------------------------------------------------------------

_TEX_SECTION_LEVELS = {
    "part": 1,
    "chapter": 1,
    "section": 1,
    "subsection": 2,
    "subsubsection": 3,
    "paragraph": 4,
    "subparagraph": 4,
}

_TEX_SIMPLE_COMMANDS = {
    "maketitle", "appendix", "tableofcontents", "listoffigures", "listoftables", "newpage", "clearpage",
    "pagebreak", "cleardoublepage", "centering", "noindent", "indent", "bigskip", "medskip", "smallskip",
    "hfill", "vfill", "par", "parindent", "parskip", "bfseries", "itshape", "normalfont", "large",
    "Large", "LARGE", "small", "footnotesize", "normalsize", "sloppy", "fussy", "printbibliography",
    "onecolumn", "twocolumn", "balance", "raggedbottom", "flushbottom",
}

_TEX_ARG_COMMANDS = {
    "label", "vspace", "hspace", "bibliographystyle", "bibliography", "addbibresource", "input", "include",
    "includeonly", "setlength", "addtolength", "setcounter", "addtocounter", "stepcounter", "newcommand",
    "renewcommand", "providecommand", "DeclareMathOperator", "newtheorem", "usepackage", "documentclass",
    "pagestyle", "thispagestyle", "pagenumbering", "linespread", "renewcommand", "captionsetup",
    "graphicspath", "hypersetup", "definecolor", "urlstyle", "setcitestyle", "citestyle", "bibstyle",
}

_TEX_TRANSLATABLE_ENVS = {"abstract"}

_TEX_LOCKED_ENVS = {
    "figure", "figure*", "subfigure", "table", "table*", "tabular", "tabular*", "tabularx", "longtable",
    "equation", "equation*", "align", "align*", "alignat", "alignat*", "gather", "gather*", "multline",
    "multline*", "flalign", "flalign*", "eqnarray", "eqnarray*", "displaymath", "math", "split",
    "algorithm", "algorithm*", "algorithmic", "algorithmicx", "lstlisting", "verbatim", "verbatim*",
    "minted", "tikzpicture", "thebibliography", "itemize", "enumerate", "description", "wrapfigure",
    "minipage", "center", "quote", "quotation", "verse", "titlepage", "comment", "filecontents",
}


def _skip_ws(s: str, i: int) -> int:
    n = len(s)
    while i < n and s[i] in " \t\r\n":
        i += 1
    return i


def _read_group(s: str, i: int, open_ch: str = "{", close_ch: str = "}") -> tuple[str, int] | None:
    """Read a balanced {...} group starting at s[i] == open_ch. Returns (inner, end_index)."""
    n = len(s)
    if i >= n or s[i] != open_ch:
        return None
    depth = 0
    j = i
    while j < n:
        c = s[j]
        if c == "\\" and j + 1 < n:
            j += 2
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
        j += 1
    return None


def _read_command_token(s: str, i: int) -> tuple[str, int]:
    """Read command name after backslash at s[i]; returns (name, index after name)."""
    j = i + 1
    n = len(s)
    if j < n and s[j].isalpha():
        while j < n and (s[j].isalpha() or s[j] == "@"):
            j += 1
    elif j < n:
        j += 1
    return s[i + 1 : j], j


def _parse_command_with_args(s: str, i: int) -> tuple[str, list[str], int, int] | None:
    """At backslash command: parse name, star, optional/mandatory groups.

    Returns (name, [raw optional/mandatory args including delimiters...], arg_start, end).
    raw_args keeps optional brackets as '[x]' and mandatory as '{x}'.
    """
    n = len(s)
    name, j = _read_command_token(s, i)
    star = ""
    if j < n and s[j] == "*":
        star = "*"
        j += 1
    raw_args: list[str] = []
    arg_start = j
    while True:
        k = _skip_ws(s, j)
        if k < n and s[k] == "[":
            g = _read_group(s, k, "[", "]")
            if not g:
                break
            raw_args.append("[" + g[0] + "]")
            j = g[1]
        elif k < n and s[k] == "{":
            g = _read_group(s, k, "{", "}")
            if not g:
                break
            if not raw_args:
                pass
            raw_args.append("{" + g[0] + "}")
            j = g[1]
            # Only one mandatory argument is consumed unless the command takes a star + optional...
            # For structural commands, a single brace group is enough; callers handle multi-arg.
            break
        else:
            break
    return name + star, raw_args, arg_start, j


def _find_env_end(s: str, start: int, env: str) -> tuple[int, int]:
    """Find matching \\end{env} for an environment whose body starts at ``start``.

    Returns (content_end_index, end_after_command_index).  Handles nested same-name envs.
    """
    pat = re.compile(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}")
    depth = 1
    for m in pat.finditer(s, start):
        if m.group(1) == "begin":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return m.start(), m.end()
    return -1, -1


def _extract_title_author(preamble: str) -> tuple[str, str, str, str]:
    """Extract \\title and \\author from preamble and return cleaned preamble."""
    title = ""
    authors = ""
    cleaned = preamble

    def extract(cmd: str, src: str) -> tuple[str, str]:
        m = re.search(r"\\" + cmd + r"\s*(?:\[[^\]]*\])?\s*\{", src)
        if not m:
            return "", src
        brace_start = m.end() - 1
        g = _read_group(src, brace_start)
        if not g:
            return "", src
        return g[0], src[: m.start()] + src[g[1] :]

    title, cleaned = extract("title", cleaned)
    authors, cleaned = extract("author", cleaned)
    return title, authors, cleaned


def _plain_author(raw: str) -> str:
    out = raw.replace("\\And", ", ").replace("\\\\", ", ")
    out = re.sub(r"\\thanks\s*\{", "{", out)  # keep thanks text? strip better
    out = re.sub(r"\\thanks\s*\{[^{}]*\}", "", out)
    out = re.sub(r"\\affil\w*\s*\{[^{}]*\}", "", out)
    out = re.sub(r"\\email\s*\{([^{}]*)\}", r" \1 ", out)
    plain = strip_span_commands(out)
    plain = re.sub(r"\s*,\s*", ", ", plain)
    return plain.strip(" ,")[:300]


def _strip_body_comments_for_scan(body: str) -> str:
    # Only used to detect \input/\include warnings, avoiding commented lines.
    lines = []
    for ln in body.splitlines():
        if re.match(r"^\s*%", ln):
            continue
        lines.append(ln)
    return "\n".join(lines)


def parse_tex(data: bytes, filename: str) -> ParsedDoc:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\ufeff", "")

    m_begin = re.search(r"\\begin\s*\{document\}", text)
    if not m_begin:
        raise ParseError(
            "LaTeX 文件缺少 \\begin{document}。请上传包含导言区和正文的完整主文件 .tex（暂不支持仅含片段的子文件）。"
        )
    begin_doc_end = m_begin.end()
    m_end = None
    for m in re.finditer(r"\\end\s*\{document\}", text[begin_doc_end:]):
        m_end = m
    if not m_end:
        raise ParseError("LaTeX 文件缺少 \\end{document}，可能不完整。")
    body_end = begin_doc_end + m_end.start()
    preamble = text[: m_begin.start()]
    body = text[begin_doc_end:body_end]

    warnings: list[str] = []
    scan = _strip_body_comments_for_scan(body)
    inputs = re.findall(r"\\(?:input|include)\s*\{([^{}]+)\}", scan)
    if inputs:
        uniq = []
        for x in inputs:
            x = x.strip()
            if x and x not in uniq:
                uniq.append(x)
        preview = "、".join(uniq[:4]) + (" 等" if len(uniq) > 4 else "")
        warnings.append(
            f"检测到 \\input / \\include（{preview}）：多文件项目暂不展开子文件，这些位置会按原样保留。"
            "如需逐段翻译全部内容，请上传合并后的单文件 .tex 或 PDF。"
        )

    raw_title, raw_author, preamble_wo_title = _extract_title_author(preamble)
    preamble_clean = preamble_wo_title.strip() + "\n"
    if not preamble.strip():
        preamble_clean = "\\documentclass{article}\n\\usepackage{amsmath}\n\\usepackage{graphicx}\n"

    blocks: list[dict] = []
    title_text = clean_text(raw_title) if raw_title else stem_name(filename)
    if raw_title:
        blocks.append(_block("title", title_text, meta={"source": "tex_title"}))
    else:
        blocks.append(_block("title", title_text, meta={"virtual": True, "source": "filename"}))

    state = {"lock_refs": False}

    def _parse_tex_content(src: str, env: str = "") -> list[dict]:
        out: list[dict] = []
        n = len(src)
        i = 0

        def emit_structural_command(raw: str, hidden: bool = True) -> None:
            out.append(_block("locked", raw, meta={"locked_type": "command", "hidden": hidden}))

        def push_para(raw_text: str) -> None:
            nonlocal out
            t = raw_text.strip()
            if not t:
                return
            meta = {}
            if env:
                meta["env"] = env
            if state["lock_refs"]:
                out.append(_block("locked", t, meta={"locked_type": "reference", "label": "参考文献"}))
            else:
                out.append(_block("paragraph", t, meta=meta))

        def flush_text(buf: list[str]) -> None:
            raw = "".join(buf)
            if raw.strip():
                push_para(raw)
            buf.clear()

        buf: list[str] = []
        while i < n:
            c = src[i]
            # --- Comment at top-level boundary or inside buffer -----------------
            if c == "%" and (i == 0 or src[i - 1] != "\\"):
                # A comment ends the current paragraph if at line start; otherwise keep paragraph raw until newline.
                line_start = src.rfind("\n", 0, i) + 1
                at_line_start = src[line_start:i].strip() == ""
                if at_line_start:
                    flush_text(buf)
                    eol = src.find("\n", i)
                    if eol == -1:
                        eol = n
                    raw_comment = src[line_start:eol]
                    out.append(_block("locked", raw_comment, meta={"locked_type": "comment", "hidden": True}))
                    i = eol + 1 if eol < n else n
                    continue
                # trailing comment: include up to newline in buffer (keeps raw fidelity), skip special parsing
                eol = src.find("\n", i)
                if eol == -1:
                    eol = n
                buf.append(src[i:eol])
                i = eol + 1 if eol < n else n
                if i < n and buf and buf[-1].strip():
                    # Look ahead: blank line?
                    j = i
                    while j < n and src[j] in " \t": j += 1
                    if j < n and src[j] == "\n":
                        pass
                    else:
                        buf.append("\n")
                continue

            # --- Blank line -> paragraph boundary ------------------------------
            if c == "\n":
                j = i + 1
                while j < n and src[j] in " \t":
                    j += 1
                if j < n and src[j] == "\n":
                    # Consume all blank lines.
                    flush_text(buf)
                    while j < n and src[j] in "\n \t":
                        j += 1
                    i = j
                    continue
                buf.append("\n")
                i += 1
                continue

            if c == "\\":
                # Determine command at current position.
                name_raw, after_name = _read_command_token(src, i)
                if name_raw in ("begin", "end"):
                    k = _skip_ws(src, after_name)
                    g = _read_group(src, k, "{", "}")
                    if g:
                        env_name = g[0].strip()
                        if name_raw == "begin":
                            # Only a boundary if buffer is empty/apart from whitespace; an inline \begin inside a paragraph in LaTeX is also top-level.
                            flush_text(buf)
                            if env_name in _TEX_TRANSLATABLE_ENVS:
                                content_end, end_after = _find_env_end(src, g[1], env_name)
                                if content_end == -1:
                                    raise ParseError(f"LaTeX 环境 \\begin{{{env_name}}} 缺少对应的 \\end{{{env_name}}}。")
                                inner = src[g[1]:content_end]
                                # Virtual heading + paragraphs.
                                out.append(
                                    _block("heading", "Abstract" if env_name == "abstract" else env_name.title(),
                                           level=1, meta={"virtual": True, "env": env_name})
                                )
                                out.extend(_parse_tex_content(inner, env=env_name))
                                i = end_after
                                continue
                            else:
                                content_end, end_after = _find_env_end(src, g[1], env_name)
                                if content_end == -1:
                                    # Unknown/unbalanced env: protect the remainder to avoid corrupting.
                                    out.append(
                                        _block("locked", src[i:], meta={"locked_type": "env", "env": env_name, "label": f"LaTeX 环境 · {env_name}"})
                                    )
                                    i = n
                                    continue
                                raw_env = src[i:end_after]
                                if env_name == "document":
                                    out.append(_block("locked", raw_env, meta={"locked_type": "command", "hidden": True}))
                                else:
                                    out.append(
                                        _block("locked", raw_env, meta={"locked_type": "env", "env": env_name, "label": f"LaTeX 环境 · {env_name}"})
                                    )
                                i = end_after
                                continue
                        else:
                            # stray \end{...} at top level
                            flush_text(buf)
                            emit_structural_command(src[i:g[1]], hidden=True)
                            i = g[1]
                            continue
                cmd_base = name_raw.rstrip("*")
                is_star = name_raw.endswith("*")
                if cmd_base in _TEX_SECTION_LEVELS:
                    flush_text(buf)
                    parsed = _parse_command_with_args(src, i)
                    if parsed:
                        cname, raw_args, _, end = parsed
                        opt = ""
                        title_arg = ""
                        for a in raw_args:
                            if a.startswith("["):
                                opt = a[1:-1]
                            elif a.startswith("{"):
                                title_arg = a[1:-1]
                        if title_arg != "" or raw_args:
                            level = _TEX_SECTION_LEVELS[cmd_base]
                            plain = strip_span_commands(title_arg)
                            if _is_refs_heading(plain):
                                state["lock_refs"] = True
                            elif cmd_base in ("section", "chapter", "part"):
                                state["lock_refs"] = False
                            out.append(
                                _block(
                                    "heading", title_arg, level=level, tex_cmd=cname, tex_opt=opt,
                                    meta={"starred": is_star} if is_star else {},
                                )
                            )
                            i = end
                            continue
                # Structural command token at current position (only when buffer is empty/whitespace).
                if not "".join(buf).strip() and cmd_base in (_TEX_SIMPLE_COMMANDS | _TEX_ARG_COMMANDS):
                    # Consume command plus its immediate arguments (up to 2 groups for setlength/newcommand-ish).
                    parsed = _parse_command_with_args(src, i)
                    if parsed:
                        cname, raw_args, _, end = parsed
                        full = src[i:end].rstrip()
                        # Additional mandatory group (e.g. \setlength{..}{..}, \newcommand{..}{..})
                        j = end
                        if cmd_base in ("setlength", "addtolength", "setcounter", "addtocounter", "newcommand", "renewcommand", "providecommand", "newtheorem", "definecolor"):
                            for _ in range(2):
                                k = _skip_ws(src, j)
                                if k < n and src[k] == "{":
                                    g2 = _read_group(src, k, "{", "}")
                                    if g2:
                                        j = g2[1]
                                        full = src[i:j].rstrip()
                                    else:
                                        break
                                else:
                                    break
                        # Structural commands that are followed by normal text on the same line remain separate blocks;
                        # this keeps raw LaTeX valid on export.
                        emit_structural_command(full, hidden=True)
                        i = j
                        # consume one trailing newline/space run
                        while i < n and src[i] in " \t":
                            i += 1
                        continue

            buf.append(c)
            i += 1

        flush_text(buf)
        return out

    body_blocks = _parse_tex_content(body, env="")
    # Fix virtual abstract heading environment marker and assign sections.
    for b in body_blocks:
        if b["kind"] == "heading" and b.get("meta", {}).get("env") == "abstract":
            b["meta"]["virtual"] = True
    blocks.extend(body_blocks)
    assign_sections(blocks)

    title = blocks[0]["text"] if blocks and blocks[0]["kind"] == "title" and blocks[0]["text"] else stem_name(filename)
    authors = _plain_author(raw_author) if raw_author else ""
    doc_meta = {
        "preamble": preamble_clean,
        "warnings": warnings,
        "raw_author": raw_author,
    }
    return ParsedDoc(title=title[:300], authors=authors, venue="", blocks=blocks, warnings=warnings, meta=doc_meta)


# ---------------------------------------------------------------------------
# Markdown / plain text
# ---------------------------------------------------------------------------

def _extract_abstract_heading(text: str) -> tuple[str, str] | None:
    m = re.match(r"^(?:Abstract|ABSTRACT)\s*[.:—–-]\s*(.+)$", text)
    return (m.group(1), m.group(2)) if m else None


def parse_markdown(data: bytes, filename: str) -> ParsedDoc:
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\ufeff", "")
    lines = text.split("\n")
    blocks: list[dict] = []
    title = ""
    i = 0
    n = len(lines)

    # YAML front matter
    if n and lines[0].strip() == "---":
        for j in range(1, min(n, 40)):
            if lines[j].strip() == "---":
                i = j + 1
                break

    paragraph_lines: list[str] = []

    def flush_para():
        nonlocal paragraph_lines
        if not paragraph_lines:
            return
        raw = "\n".join(paragraph_lines).strip()
        paragraph_lines = []
        if not raw:
            return
        if re.match(r"^#{1,6}\s+", raw):
            return
        # Join soft-wrapped lines; keep list markers and explicit hard breaks.
        parts = [ln.strip() for ln in raw.split("\n") if ln.strip()]
        if all(re.match(r"^(?:[-*+]|\d+[.)])\s+", p) for p in parts) and len(parts) > 1:
            for p in parts:
                blocks.append(_block("paragraph", p))
        else:
            joined = " ".join(parts)
            abs_m = _extract_abstract_heading(joined)
            blocks.append(_block("paragraph", joined, meta={"caption": True} if joined.lower().startswith(("table ", "figure ")) else {}))

    saw_heading = False
    while i < n:
        line = lines[i]
        stripped = line.strip()
        # fenced code block
        m_fence = re.match(r"^(```+|~~~+)(.*)$", stripped)
        if m_fence:
            flush_para()
            fence = m_fence.group(1)
            info = m_fence.group(2).strip()
            start = i
            i += 1
            while i < n and not lines[i].strip().startswith(fence):
                i += 1
            raw = "\n".join(lines[start : min(i + 1, n)]).rstrip()
            blocks.append(_block("locked", raw, meta={"locked_type": "code", "env": "code", "label": "代码块"}))
            i += 1
            continue
        # display math block
        if stripped.startswith("$$"):
            flush_para()
            start = i
            if stripped.count("$$") >= 2 and len(stripped) > 2:
                blocks.append(_block("locked", stripped, meta={"locked_type": "equation", "env": "math", "label": "公式"}))
                i += 1
                continue
            i += 1
            while i < n and "$$" not in lines[i]:
                i += 1
            i = min(i + 1, n)
            blocks.append(_block("locked", "\n".join(lines[start:i]).strip(), meta={"locked_type": "equation", "env": "math", "label": "公式"}))
            continue
        m_head = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", stripped)
        if m_head:
            flush_para()
            level = len(m_head.group(1))
            htext = m_head.group(2).strip()
            if level == 1 and not title and not any(b["kind"] in ("title", "heading") for b in blocks):
                title = htext
                blocks.append(_block("title", htext))
            else:
                blocks.append(_block("heading", htext, level=min(level, 4)))
                saw_heading = True
            i += 1
            continue
        if not stripped:
            flush_para()
            i += 1
            continue
        if re.match(r"^([-*_]\s*){3,}$", stripped):
            flush_para()
            i += 1
            continue
        # Blockquote markers belong to paragraph text; strip leading '>' for cleaner text.
        paragraph_lines.append(re.sub(r"^>\s?", "", line))
        i += 1
    flush_para()

    if not title:
        first = next((b for b in blocks if b["text"].strip()), None)
        if first and first["kind"] in ("heading", "paragraph"):
            title = first["text"][:120]
    if not blocks:
        raise ParseError("Markdown 文件中没有可读取的内容。")
    assign_sections(blocks)
    return ParsedDoc(title=title[:300] or stem_name(filename), blocks=blocks, meta={"preamble": "", "warnings": []})


def parse_txt(data: bytes, filename: str) -> ParsedDoc:
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    raw_paras = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    if not raw_paras:
        raise ParseError("文本文件为空。")
    blocks: list[dict] = []
    first = raw_paras[0]
    if len(first) <= 300 and "\n" not in first and len(raw_paras) > 1:
        title = first
        blocks.append(_block("title", first))
        rest = raw_paras[1:]
    else:
        title = stem_name(filename)
        rest = raw_paras
    for p in rest:
        blocks.append(_block("paragraph", p))
    assign_sections(blocks)
    return ParsedDoc(title=title[:300] or stem_name(filename), blocks=blocks, meta={"preamble": "", "warnings": []})


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".tex", ".md", ".markdown", ".txt"}
FORMAT_LABELS = {"pdf": "PDF", "docx": "DOCX", "tex": "LaTeX", "md": "Markdown", "txt": "TXT", "blank": "空白"}


def parse_document(filename: str, data: bytes) -> ParsedDoc:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ParseError("不支持的文件类型。请上传 PDF、DOCX、LaTeX (.tex)、Markdown (.md) 或 TXT 文件。")
    if len(data) == 0:
        raise ParseError("文件为空。")
    if len(data) > MAX_FILE_BYTES:
        raise ParseError(f"文件超过 {MAX_FILE_BYTES // (1024 * 1024)} MB 限制。")
    if ext == ".pdf":
        return parse_pdf(data, filename)
    if ext == ".docx":
        return parse_docx(data, filename)
    if ext == ".tex":
        return parse_tex(data, filename)
    if ext in (".md", ".markdown"):
        return parse_markdown(data, filename)
    return parse_txt(data, filename)


def format_from_filename(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return {".pdf": "pdf", ".docx": "docx", ".tex": "tex", ".md": "md", ".markdown": "md", ".txt": "txt"}.get(ext, "blank")


def make_blank_blocks() -> list[dict]:
    return [
        _block("title", "", meta={"virtual": True, "source": "blank"}),
        _block("paragraph", ""),
    ]
