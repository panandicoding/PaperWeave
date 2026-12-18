"""Lossless bilingual sentence alignment for selectively accepting a suggestion."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import re

import protected
import qa

_BOUNDARY = re.compile(r"""(?:[。！？!?]+|[.]+(?=[\s"'”’）)\]]|$))["'”’」』）)\]]*|\n+""")
_SHORT = re.compile(r"(?:\b(?:figs?|tab|eqs?|refs?|sec|vol|no|mr|mrs|dr|prof|vs|etc|cf|e\.g|i\.e|et al)|\b[A-Z](?:\.[A-Z])+)\.$", re.I)
_INITIAL = re.compile(r"(?:^|[,;:]\s*|\b(?:by|and|with)\s+)(?:[A-Z]\.\s*)*[A-Z]\.$")
_WORD = re.compile(r"[a-zA-Z0-9]+|[\u3400-\u9fff]")


def split(text):
    # Mask formulas, citations and URLs without changing character offsets.
    masked = protected.mask_protected(text)
    pieces = []
    start = 0
    for match in _BOUNDARY.finditer(masked):
        end = match.end()
        if end <= start:
            continue
        if match.group() == ".":
            tail = masked[max(0, end - 32):end]
            if _SHORT.search(tail):
                continue
            if _INITIAL.search(tail) and re.match(r"\s+[A-Z]", masked[end:end + 10]):
                continue
        while end < len(text) and text[end].isspace():
            end += 1
        if text[start:end].strip():
            pieces.append(text[start:end])
            start = end
    if start < len(text):
        pieces.append(text[start:])
    return pieces


def _align_gap(left, right):
    """Use nearby lexical overlap to place a split, merge, addition or removal."""
    m, n = len(left), len(right)
    if m == n:
        return list(zip(left, right))
    if not m or not n:
        return [(s, "") for s in left] + [("", s) for s in right]
    if m * n > 1600 or max(m, n) > 3 * min(m, n):
        return [("".join(left), "".join(right))]
    # The table stores cumulative cost and the size of the last alignment.
    a, b = [[set(_WORD.findall(s.lower())) for s in group] for group in (left, right)]
    dp = {(0, 0): (0., 0, 0)}
    for i in range(m + 1):
        for j in range(n + 1):
            if i == j == 0:
                continue
            choices = []
            for x, y in ((1, 1), (1, 2), (2, 1), (1, 3), (3, 1), (1, 0), (0, 1)):
                if x > i or y > j:
                    continue
                l = set().union(*a[i-x:i])
                r = set().union(*b[j-y:j])
                similarity = 2 * len(l & r) / max(1, len(l) + len(r))
                cost = 1 - similarity + .72 * abs(x - y) if x and y else .88
                choices.append((dp[i-x, j-y][0] + cost, x, y))
            dp[i, j] = min(choices)
    result = []
    while m or n:
        _, x, y = dp[m, n]
        result.append(("".join(left[m-x:m]), "".join(right[n-y:n])))
        m -= x
        n -= y
    return result[::-1]


def groups(before, after):
    left, right = split(before), split(after)
    if max(len(left), len(right)) > 500:
        pairs = [(before, after)]
    else:
        pairs = []
        anchors = SequenceMatcher(None, [s.strip() for s in left], [s.strip() for s in right], autojunk=False)
        for tag, i, j, k, l in anchors.get_opcodes():
            pairs.extend(_align_gap(left[i:j], right[k:l]))
    # When an English sentence is appended, its separator should not give
    # the former last sentence a spurious, whitespace-only suggestion.
    formatting_only = all(a.strip() == b.strip() for a, b in pairs)
    return [{"before": a, "after": b, "changed": a != b if formatting_only else a.strip() != b.strip(),
             "numbers_changed": a != b and qa.extract_numbers(a) != qa.extract_numbers(b)}
            for a, b in pairs]


def _protected_counts(text):
    return Counter(re.sub(r"\s+", "", s) for s in protected.protected_spans(text))


def select(before, after, selected):
    parts = groups(before, after)
    valid = {i for i, part in enumerate(parts) if part["changed"]}
    if (not isinstance(selected, list) or not selected
            or any(type(i) is not int or i not in valid for i in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("请至少选择一条有效的改写建议。")
    chosen = set(selected)
    if chosen == valid:
        return after, len(valid)
    # Keep original separators. If the former last sentence is now followed
    # by an insertion, provide the missing English space at the join.
    output = ""
    for i, part in enumerate(parts):
        chunk = part["after" if i in chosen else "before"]
        if chunk and output.endswith((".", "!", "?")) and not chunk[0].isspace():
            output += " "
        output += chunk
    output = output.strip()
    if not output or output == before.strip():
        raise ValueError("当前组合没有有效改动，请调整选择或保留原文。")
    if _protected_counts(before) != _protected_counts(output):
        raise ValueError("此组合会遗漏、重复或改变引用、公式等受保护内容。请一起勾选关联句，或保留原文。")
    return output, len(valid)
