"""Helpers for rich table blocks stored as Markdown pipe tables.

The workbench stores a table segment as a GitHub-flavoured Markdown table in
``en`` / ``zh``.  This module is the single parser/serializer used by the PDF /
DOCX importers, the translation engine (structure validation) and exporters.
"""
from __future__ import annotations

import re
from collections import Counter

_SEP_CELL_RE = re.compile(r"^:?-{1,}:?$")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*%?")


def _split_row(line: str) -> list[str]:
    """Split one Markdown table row on unescaped pipes, unescaping ``\\|``."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "|":
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _escape_cell(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text.replace("|", "\\|")


def grid_to_markdown(rows: list[list[str]]) -> str:
    """Serialize a rectangular grid (first row treated as header) to Markdown."""
    cleaned = [[_escape_cell(c) for c in row] for row in rows if row is not None]
    if not cleaned:
        return ""
    width = max((len(r) for r in cleaned), default=0)
    if width <= 0:
        return ""
    cleaned = [r + [""] * (width - len(r)) for r in cleaned]
    out = [
        "| " + " | ".join(cleaned[0]) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for row in cleaned[1:]:
        out.append("| " + " | ".join(row) + " |")
    return "\n".join(out)


def parse_table_markdown(text: str, strict: bool = False) -> dict | None:
    """Parse a Markdown pipe table.

    Returns ``{"rows": [[...]], "width": int, "has_separator": bool}`` or
    ``None`` when no table is found.  With ``strict=True`` every non-empty,
    non-fence line must belong to the table (no stray prose around it).
    """
    raw_lines = [ln.strip() for ln in (text or "").replace("\r\n", "\n").splitlines()]
    lines = [ln for ln in raw_lines if ln and not ln.startswith("```")]
    if not lines:
        return None
    rows: list[list[str]] = []
    has_separator = False
    for ln in lines:
        if "|" not in ln:
            if strict:
                return None
            continue
        cells = _split_row(ln)
        if not cells:
            continue
        if cells and all(_SEP_CELL_RE.match(c.replace(" ", "")) for c in cells if c != "") and any(c for c in cells):
            has_separator = True
            continue
        rows.append(cells)
    if not rows:
        return None
    width = max(len(r) for r in rows)
    if width <= 0:
        return None
    rows = [r + [""] * (width - len(r)) for r in rows]
    return {"rows": rows, "width": width, "has_separator": has_separator}


def extract_numbers(text: str) -> Counter:
    return Counter(_NUMBER_RE.findall(text or ""))


def validate_table_translation(source: str, output: str) -> dict:
    """Check that a translated Markdown table keeps grid shape and numbers."""
    src = parse_table_markdown(source)
    if not src:
        return {"ok": False, "reason": "源表格不是有效的 Markdown 表格。", "missing_numbers": [], "extra_numbers": []}
    out = parse_table_markdown(output, strict=True)
    if not out:
        return {"ok": False, "reason": "译文不是完整的 Markdown 表格（只能包含表格本身）。", "missing_numbers": [], "extra_numbers": []}
    if len(out["rows"]) != len(src["rows"]) or out["width"] != src["width"]:
        return {
            "ok": False,
            "reason": "译文表格的行列数与原文不一致（原 %d 行 × %d 列，译文 %d 行 × %d 列）。"
            % (len(src["rows"]), src["width"], len(out["rows"]), out["width"]),
            "missing_numbers": [],
            "extra_numbers": [],
        }
    if not out["has_separator"]:
        return {"ok": False, "reason": "译文缺少 Markdown 表头分隔行。", "missing_numbers": [], "extra_numbers": []}
    src_nums = extract_numbers(source)
    out_nums = extract_numbers(output)
    missing = src_nums - out_nums
    extra = out_nums - src_nums
    if missing or extra:
        detail = []
        if missing:
            detail.append("缺失 " + "、".join(list(missing)[:6]))
        if extra:
            detail.append("多出 " + "、".join(list(extra)[:6]))
        return {
            "ok": False,
            "reason": "译文表格中的数字或百分比与原文不一致（%s）。" % "；".join(detail),
            "missing_numbers": list(missing),
            "extra_numbers": list(extra),
        }
    return {"ok": True, "reason": "", "missing_numbers": [], "extra_numbers": [], "rows": out["rows"]}


def table_to_tsv(text: str) -> str:
    """Plain-text fallback for TXT export: one row per line, tab separated."""
    parsed = parse_table_markdown(text)
    if not parsed:
        return (text or "").strip()
    return "\n".join("\t".join(cell.replace("\t", " ").strip() for cell in row) for row in parsed["rows"])
