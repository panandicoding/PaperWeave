"""Extraction and validation of protected spans (citations, math, markup, URLs).

Protected spans must survive translation and rewriting verbatim.  The LLM
receives the explicit list; after generation we verify the multiset of spans
and retry once if anything was dropped or altered.
"""
from __future__ import annotations

import re
from collections import Counter

_NONMATH_PATTERNS = [
    # LaTeX commands whose braced argument is a key, label, URL or inline code.
    re.compile(
        r"\\(?:[cC]ite[a-zA-Z]*|ref|eqref|autoref|pageref|cref|Cref|nameref|label|url|href|texttt|verb|"
        r"lstinline|doi|includegraphics|input|include)\*?(?:\s*\[[^\]]*\])*\s*\{[^{}]*\}"
    ),
    re.compile(r"\\verb\*?([^\sA-Za-z])(.*?)\1"),
    # Markdown images / links / inline code.
    re.compile(r"!?\[[^\]\n]*\]\([^)\n]+\)"),
    re.compile(r"`[^`\n]+`"),
    # Bare URLs.
    re.compile(r"https?://[^\s\)\]\}>，。；、]+"),
    # Parenthetical author-year citations, e.g. (Bouton et al., 2021).
    re.compile(r"\([^()\n]{0,90}?\b(?:19|20)\d{2}[a-z]?(?:[^()\n]{0,50})?\)"),
    # Numeric citations, e.g. [12], [3, 4], [1-3].
    re.compile(r"\[\d+(?:\s*[–—\-,;]\s*\d+)*\]"),
    # Our own placeholder format.
    re.compile(r"⟦[^⟧]{1,40}⟧"),
]


def _find_math_spans(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    n = len(text)
    i = 0

    def escaped(idx: int) -> bool:
        k = idx - 1
        cnt = 0
        while k >= 0 and text[k] == "\\":
            cnt += 1
            k -= 1
        return cnt % 2 == 1

    while i < n:
        c = text[i]
        if c == "$" and not escaped(i):
            if text.startswith("$$", i):
                j = i + 2
                close = -1
                while j < n - 1:
                    if text.startswith("$$", j) and not escaped(j):
                        close = j
                        break
                    j += 1
                if close != -1:
                    spans.append((i, close + 2, text[i : close + 2]))
                    i = close + 2
                    continue
                i += 2
                continue
            # inline $...$
            j = i + 1
            close = -1
            while j < n:
                if text[j] == "$" and not escaped(j):
                    close = j
                    break
                if text[j] == "\n" and j + 1 < n and text[j + 1] == "\n":
                    break
                j += 1
            if close != -1 and text[i + 1 : close].strip():
                spans.append((i, close + 1, text[i : close + 1]))
                i = close + 1
                continue
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt in "([":
                close_seq = "\\)" if nxt == "(" else "\\]"
                end = text.find(close_seq, i + 2)
                if end != -1:
                    spans.append((i, end + 2, text[i : end + 2]))
                    i = end + 2
                    continue
            i += 2
            continue
        i += 1
    return spans


def _all_spans(text: str) -> list[tuple[int, int, str]]:
    """Return (start, end, value) protected spans ordered by position."""
    if not text:
        return []
    spans: list[tuple[int, int, str]] = []
    spans.extend(_find_math_spans(text))
    math_ranges = [(a, b) for a, b, _ in spans]
    for pat in _NONMATH_PATTERNS:
        for m in pat.finditer(text):
            # Ignore matches that live inside an existing math span.
            if any(a <= m.start() and m.end() <= b for a, b in math_ranges):
                continue
            val = m.group(0)
            end = m.end()
            if val.lower().startswith(("http://", "https://")):
                # Sentence punctuation attached to a URL is not part of the URL.
                stripped = val.rstrip(".,;:!?")
                end -= len(val) - len(stripped)
                val = stripped
            if val and len(val) <= 600:
                spans.append((m.start(), end, val))
    spans.sort(key=lambda t: (t[0], -(t[1] - t[0])))
    chosen: list[tuple[int, int, str]] = []
    last_end = -1
    for a, b, val in spans:
        if a < last_end:
            continue
        chosen.append((a, b, val))
        last_end = b
    return chosen


def protected_spans(text: str) -> list[str]:
    """Return protected spans ordered by their position in ``text``."""
    return [val for _, _, val in _all_spans(text)]


def mask_protected(text: str) -> str:
    """Replace protected spans with spaces of equal length (for safe scanning)."""
    spans = _all_spans(text or "")
    if not spans:
        return text or ""
    out = []
    last = 0
    for a, b, _ in spans:
        out.append(text[last:a])
        out.append(" " * (b - a))
        last = b
    out.append(text[last:])
    return "".join(out)


def protected_tokens(text: str) -> list[str]:
    """Deduplicated protected tokens, preserving first-appearance order."""
    seen = set()
    out = []
    for tok in protected_spans(text):
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def _norm(tok: str) -> str:
    return re.sub(r"\s+", "", tok)


def validate_protected(source: str, output: str, extra_tokens: list[str] | None = None) -> dict:
    """Check that every protected span in ``source`` appears in ``output``.

    Returns {"ok": bool, "missing": [tokens], "count": n}.
    """
    src_tokens = protected_spans(source)
    if extra_tokens:
        src_tokens.extend(extra_tokens)
    if not src_tokens:
        return {"ok": True, "missing": [], "count": 0}
    out_counter = Counter(_norm(t) for t in protected_spans(output))
    need = Counter(_norm(t) for t in src_tokens)
    missing_norm: set[str] = set()
    for tok_norm, count in need.items():
        if out_counter.get(tok_norm, 0) < count:
            missing_norm.add(tok_norm)
    if not missing_norm:
        return {"ok": True, "missing": [], "count": len(src_tokens)}
    missing: list[str] = []
    seen = set()
    for tok in src_tokens:
        n = _norm(tok)
        if n in missing_norm and n not in seen:
            seen.add(n)
            missing.append(tok)
    return {"ok": False, "missing": missing, "count": len(src_tokens)}
