"""Deterministic pre-submission QA for bilingual papers.

Checks structural and consistency issues that should be resolved (or consciously
accepted) before export/submission: pending sync states, missing translations,
sync errors, protected-span warnings, numeric mismatches, glossary compliance
and suspiciously identical source/target text.  It does NOT judge whether a
citation truly supports a claim; that remains a human (or LLM review) task.
"""
from __future__ import annotations

import re
from collections import Counter

from protected import mask_protected

CATEGORY_META = {
    "pending": {"label": "同步状态", "severity": "error"},
    "untranslated": {"label": "缺失译文", "severity": "error"},
    "sync_error": {"label": "同步失败", "severity": "error"},
    "number": {"label": "数字一致性", "severity": "error"},
    "protected": {"label": "受保护片段", "severity": "error"},
    "xref": {"label": "交叉引用", "severity": "error"},
    "term": {"label": "术语一致性", "severity": "warn"},
    "identical": {"label": "内容雷同", "severity": "warn"},
}

CATEGORY_ORDER = ["pending", "untranslated", "sync_error", "number", "protected", "xref", "term", "identical"]
SEVERITY_ORDER = {"error": 0, "warn": 1}
SEVERITY_LABEL = {"error": "错误", "warn": "提醒"}

_NUMBER_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(\s*\\?[%％])?")


def _normalize_text_for_numbers(text: str) -> str:
    t = mask_protected(text or "")
    table = str.maketrans("０１２３４５６７８９％", "0123456789%")
    t = t.translate(table)
    t = t.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2009", " ")
    return t


def extract_numbers(text: str) -> Counter:
    """Normalized numeric tokens (percentages flagged) outside protected spans."""
    out: Counter = Counter()
    for m in _NUMBER_RE.finditer(_normalize_text_for_numbers(text)):
        raw = m.group(1).replace(",", "")
        # Strip redundant leading zeros for integer-like values ("007" -> "7") only when decimal is absent.
        if "." not in raw and len(raw) > 1 and raw.startswith("0"):
            raw = raw.lstrip("0") or "0"
        if m.group(2):
            raw += "%"
        out[raw] += 1
    return out


_EN_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}


def _en_number_word_counts(en_text: str) -> Counter:
    """Count spelled-out English numbers (one/two/...) in the English side.

    A faithful Chinese translation legitimately turns "one or two" into "1 或 2";
    these word counts reconcile such extra digits so QA does not flag them.
    """
    masked = _normalize_text_for_numbers(en_text).lower()
    out: Counter = Counter()
    for m in re.finditer(r"[a-z]+", masked):
        val = _EN_NUMBER_WORDS.get(m.group(0))
        if val is not None:
            out[str(val)] += 1
    return out


def compare_numbers(en_text: str, zh_text: str) -> tuple[list[str], list[str]]:
    en = extract_numbers(en_text)
    zh = extract_numbers(zh_text)
    word_counts = _en_number_word_counts(en_text)
    missing = sorted(k for k in en if en[k] > zh.get(k, 0))
    extra = []
    for k in zh:
        extra_n = zh[k] - en.get(k, 0) - word_counts.get(k, 0)
        if extra_n > 0:
            extra.append(k)
    extra.sort()
    return missing, extra


def _en_term_present(text: str, term: str) -> bool:
    term = (term or "").strip()
    if not term:
        return False
    parts = [re.escape(p) for p in re.split(r"[\s\-]+", term) if p]
    if not parts:
        return False
    pattern = r"(?<![A-Za-z0-9])" + r"[\s\-]+".join(parts)
    if not term.lower().endswith("s"):
        pattern += r"(?:s|es)?"
    pattern += r"(?![A-Za-z0-9])"
    try:
        return re.search(pattern, text or "", flags=re.IGNORECASE) is not None
    except re.error:
        return term.lower() in (text or "").lower()


def _zh_term_present(text: str, zh_term: str) -> bool:
    text = text or ""
    for alt in re.split(r"[/／]", zh_term or ""):
        alt = alt.strip()
        if alt and alt in text:
            return True
    return False


def check_segment_terms(seg: dict, glossary: list[dict]) -> list[dict]:
    """Return glossary-compliance issues for one segment (both directions)."""
    en = seg.get("en") or ""
    zh = seg.get("zh") or ""
    if not en.strip() or not zh.strip() or en.strip() == zh.strip():
        return []
    issues = []
    for g in glossary:
        en_term = (g.get("en") or "").strip()
        zh_term = (g.get("zh") or "").strip()
        if not en_term or not zh_term:
            continue
        en_has = _en_term_present(en, en_term)
        zh_has = _zh_term_present(zh, zh_term)
        # Terms whose Chinese rendering intentionally keeps the English form
        # (e.g. "检索增强生成（RAG）") may legitimately appear as English in zh.
        keeps_english = en_term.lower() in zh_term.lower()
        if en_has and not zh_has:
            if keeps_english and _en_term_present(zh, en_term):
                continue
            # Parenthetical aliases, e.g. "检索增强生成（RAG）": using just "RAG"
            # in the Chinese draft still counts as using the agreed term.
            aliases = [a.strip() for a in re.findall(r"[（(]([^（）()]+)[）)]", zh_term) if a.strip()]
            if any((a in zh) or _en_term_present(zh, a) for a in aliases):
                continue
            issues.append(
                {
                    "category": "term",
                    "severity": "warn",
                    "message": f"术语表要求 “{en_term}” 统一译为 “{zh_term}”，但中文译文未使用该固定译法。",
                    "detail": {"en": en_term, "zh": zh_term, "missing_side": "zh"},
                }
            )
        elif zh_has and not en_has:
            issues.append(
                {
                    "category": "term",
                    "severity": "warn",
                    "message": f"中文使用了术语 “{zh_term}”，但英文侧没有出现对应术语 “{en_term}”。",
                    "detail": {"en": en_term, "zh": zh_term, "missing_side": "en"},
                }
            )
    return issues


def check_segment(seg: dict, glossary: list[dict]) -> list[dict]:
    """Return all QA issues for a single (visible) segment."""
    kind = seg.get("kind") or "paragraph"
    if kind == "locked":
        return []
    en = (seg.get("en") or "").strip()
    zh = (seg.get("zh") or "").strip()
    if not en and not zh:
        return []
    issues: list[dict] = []
    state = seg.get("sync_state") or "synced"
    target = seg.get("sync_target") or ("zh" if not zh else "en")

    # --- synchronisation state -------------------------------------------
    if state == "translating":
        issues.append(
            {
                "category": "pending",
                "severity": "error",
                "message": f"正在生成{'中文' if target == 'zh' else '英文'}译文，请等待同步完成后再质检。",
                "detail": {"state": state, "target": target},
            }
        )
    elif state == "error":
        msg = (seg.get("error") or "模型请求失败").strip()
        issues.append(
            {
                "category": "sync_error",
                "severity": "error",
                "message": f"上次同步失败：{msg}",
                "detail": {"state": state, "target": target, "error": msg},
            }
        )
    elif state in ("zh_to_en", "en_to_zh"):
        direction = "中文 → 英文" if state == "zh_to_en" else "英文 → 中文"
        issues.append(
            {
                "category": "pending",
                "severity": "error",
                "message": f"这一段有尚未同步的修改（{direction}），请先点击同步徽标或等待自动同步完成。",
                "detail": {"state": state, "target": target},
            }
        )
    elif state == "untranslated":
        if en and not zh:
            message = "缺少中文译文，请翻译后再提交。"
        elif zh and not en:
            message = "缺少英文内容，请同步或补写后再提交。"
        else:
            message = "段落标记为待翻译，请确认两侧内容。"
        issues.append({"category": "untranslated", "severity": "error", "message": message, "detail": {"state": state, "target": target}})

    if state == "synced":
        if en and not zh:
            issues.append({"category": "untranslated", "severity": "error", "message": "缺少中文译文。", "detail": {"missing": "zh"}})
        elif zh and not en:
            issues.append({"category": "untranslated", "severity": "error", "message": "缺少英文内容。", "detail": {"missing": "en"}})

    # --- protected-span warning persisted by the translator ----------------
    if seg.get("warn"):
        issues.append(
            {
                "category": "protected",
                "severity": "error",
                "message": str(seg.get("warn")).strip(),
                "detail": {"warn": True},
            }
        )

    # --- content comparisons (only when both sides exist) ------------------
    if en and zh:
        identical = en == zh
        if identical and len(en) >= 24:
            issues.append(
                {
                    "category": "identical",
                    "severity": "warn",
                    "message": "中英文两侧内容完全相同，可能尚未真正翻译或改写。",
                    "detail": {"length": len(en)},
                }
            )
        if not identical:
            if kind == "paragraph":
                missing_nums, extra_nums = compare_numbers(en, zh)
                if missing_nums or extra_nums:
                    parts = []
                    if missing_nums:
                        parts.append("译文缺少 " + "、".join(missing_nums[:6]))
                    if extra_nums:
                        parts.append("译文出现原文没有的 " + "、".join(extra_nums[:6]))
                    issues.append(
                        {
                            "category": "number",
                            "severity": "error",
                            "message": "数字不一致：" + "；".join(parts) + "。",
                            "detail": {"missing": missing_nums, "extra": extra_nums},
                        }
                    )
            issues.extend(check_segment_terms(seg, glossary))
    return issues



# ---------------------------------------------------------------------------
# LaTeX cross-reference checks (labels / refs / citations)
# ---------------------------------------------------------------------------

_LATEX_LABEL_RE = re.compile(r"\\label\s*\{([^{}]+)\}")
_LATEX_REF_RE = re.compile(r"\\(?:ref|eqref|autoref|pageref|cref|Cref|nameref)\*?\s*\{([^{}]+)\}")
_LATEX_CITE_RE = re.compile(r"\\(?:cite|citep|citet|citealp|citealt|citeauthor|citeyear|citeyearpar)\*?(?:\s*\[[^\]]*\])*\s*\{([^{}]+)\}")
_LATEX_BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}")
_LATEX_EXTERNAL_BIB_RE = re.compile(r"\\(?:bibliography|addbibresource)\s*\{")
_LATEX_SKIP_ENVS = {"verbatim", "verbatim*", "lstlisting", "minted", "comment"}


def _strip_tex_comments(text: str) -> str:
    # Remove unescaped % comments line by line.  Good enough for labels/refs/cites,
    # which are never legitimately placed inside comments.
    return re.sub(r"(?<!\\)%.*$", "", text or "", flags=re.MULTILINE)


def _split_tex_keys(raw: str) -> list[str]:
    return [k.strip() for k in (raw or "").split(",") if k.strip() and k.strip() != "*"]


def _xref_anchor(seg: dict, visible: list[dict]) -> dict | None:
    if not visible:
        return None
    if not (seg.get("meta") or {}).get("hidden") and seg.get("kind") != "locked":
        for v in visible:
            if v["id"] == seg["id"]:
                return v
    if seg.get("kind") == "locked" and not (seg.get("meta") or {}).get("hidden"):
        return seg
    target_seq = seg.get("seq", -1)
    best = None
    for v in visible:
        if v.get("seq", -1) <= target_seq:
            best = v
        else:
            break
    return best or visible[0]


def _xref_issue(anchor: dict | None, category: str, message: str, detail: dict) -> dict | None:
    if anchor is None:
        return None
    return {
        "segment_id": anchor["id"],
        "seq": anchor.get("seq", 0),
        "section": anchor.get("section") or "",
        "kind": anchor.get("kind") or "paragraph",
        "category": "xref",
        "category_label": CATEGORY_META["xref"]["label"],
        "severity": "error",
        "severity_label": SEVERITY_LABEL["error"],
        "message": message,
        "detail": detail,
    }


def check_tex_structure(segments: list[dict]) -> list[dict]:
    """Deterministic LaTeX structure checks across visible + hidden/locked blocks.

    - duplicate \\label keys -> error
    - \\ref / \\eqref / ... pointing to a missing label -> error
    - \\cite keys missing from an in-document thebibliography / \\bibitem list -> error
      (skipped when an external \\bibliography{} / \\addbibresource{} is present)
    Non-LaTeX documents naturally produce no issues.
    """
    if not segments:
        return []
    visible = sorted(
        [s for s in segments if s.get("kind") != "locked" and not (s.get("meta") or {}).get("hidden")],
        key=lambda s: s.get("seq", 0),
    )
    if not visible:
        return []

    label_defs: list[tuple[str, dict]] = []
    ref_uses: list[tuple[str, dict]] = []
    cite_uses: list[tuple[str, dict]] = []
    bibitems: set[str] = set()
    has_external_bib = False

    for seg in sorted(segments, key=lambda s: s.get("seq", 0)):
        meta = seg.get("meta") or {}
        raw = seg.get("en") or ""
        if not raw:
            continue
        kind = seg.get("kind") or "paragraph"
        # Only English/source side carries LaTeX; hidden commands and locked envs are
        # stored in `en` as raw LaTeX.  Skip comments and verbatim-like environments.
        if kind == "locked" or meta.get("hidden"):
            if meta.get("locked_type") in ("comment", "code"):
                continue
            if meta.get("env") in _LATEX_SKIP_ENVS:
                continue
        text = _strip_tex_comments(raw)
        if _LATEX_EXTERNAL_BIB_RE.search(text):
            has_external_bib = True
        for m in _LATEX_LABEL_RE.finditer(text):
            key = m.group(1).strip()
            if key:
                label_defs.append((key, seg))
        for m in _LATEX_REF_RE.finditer(text):
            for key in _split_tex_keys(m.group(1)):
                ref_uses.append((key, seg))
        for m in _LATEX_CITE_RE.finditer(text):
            for key in _split_tex_keys(m.group(1)):
                cite_uses.append((key, seg))
        for m in _LATEX_BIBITEM_RE.finditer(text):
            key = m.group(1).strip()
            if key:
                bibitems.add(key)

    if not label_defs and not ref_uses and not cite_uses:
        return []

    issues: list[dict] = []
    label_positions: dict[str, list[dict]] = {}
    for key, seg in label_defs:
        label_positions.setdefault(key, []).append(seg)
    defined = set(label_positions)

    # duplicate labels
    for key, segs in label_positions.items():
        if len(segs) > 1:
            anchor = _xref_anchor(segs[1], visible)
            iss = _xref_issue(
                anchor, "xref",
                f"标签重复定义：\\label{{{key}}} 出现了 {len(segs)} 次，交叉引用可能指向错误位置。",
                {"type": "duplicate_label", "label": key, "count": len(segs)},
            )
            if iss:
                issues.append(iss)

    # undefined references (grouped per missing key)
    missing_refs: dict[str, list[dict]] = {}
    for key, seg in ref_uses:
        if key not in defined:
            missing_refs.setdefault(key, []).append(seg)
    for key, segs in missing_refs.items():
        anchor = _xref_anchor(segs[0], visible)
        iss = _xref_issue(
            anchor, "xref",
            f"交叉引用指向不存在的标签：\\ref{{{key}}}（被引用 {len(segs)} 次）。",
            {"type": "undefined_ref", "label": key, "count": len(segs)},
        )
        if iss:
            issues.append(iss)

    # undefined citations only when an in-document bibliography key list exists
    if cite_uses and bibitems and not has_external_bib:
        missing_cites: dict[str, list[dict]] = {}
        for key, seg in cite_uses:
            if key not in bibitems:
                missing_cites.setdefault(key, []).append(seg)
        for key, segs in missing_cites.items():
            anchor = _xref_anchor(segs[0], visible)
            iss = _xref_issue(
                anchor, "xref",
                f"引用了参考文献列表中不存在的条目：\\cite{{{key}}}（被引用 {len(segs)} 次）。",
                {"type": "undefined_cite", "key": key, "count": len(segs)},
            )
            if iss:
                issues.append(iss)
    return issues


def _status_for(error_count: int, warn_count: int) -> dict:
    if error_count > 0:
        return {"key": "blocked", "label": f"还有 {error_count} 项需要修复", "sub": "建议先修复阻断项，再导出或提交。"}
    if warn_count > 0:
        return {"key": "attention", "label": f"{warn_count} 项建议复核", "sub": "没有阻断项，建议逐条确认提醒项。"}
    return {"key": "pass", "label": "质检通过", "sub": "同步状态、数字、术语与受保护片段均未发现明显问题。"}


def qa_document(segments: list[dict], glossary: list[dict] | None = None) -> dict:
    glossary = glossary or []
    issues_out: list[dict] = []
    category_counts: Counter = Counter()
    error_count = 0
    warn_count = 0
    content_segments = 0
    checked_pairs = 0
    synced = 0
    numbers_checked = 0

    for seg in segments:
        if seg.get("kind") == "locked" or (seg.get("meta") or {}).get("hidden"):
            continue
        en = (seg.get("en") or "").strip()
        zh = (seg.get("zh") or "").strip()
        if not en and not zh:
            continue
        content_segments += 1
        if seg.get("sync_state") == "synced":
            synced += 1
        if en and zh:
            checked_pairs += 1
            if (seg.get("kind") or "paragraph") == "paragraph":
                numbers_checked += sum(extract_numbers(en).values())
        for iss in check_segment(seg, glossary):
            meta = CATEGORY_META.get(iss["category"], {"label": iss["category"]})
            item = {
                "segment_id": seg["id"],
                "seq": seg.get("seq", 0),
                "section": seg.get("section") or "",
                "kind": seg.get("kind") or "paragraph",
                "category": iss["category"],
                "category_label": meta["label"],
                "severity": iss["severity"],
                "severity_label": SEVERITY_LABEL.get(iss["severity"], iss["severity"]),
                "message": iss["message"],
                "detail": iss.get("detail") or {},
            }
            issues_out.append(item)
            category_counts[iss["category"]] += 1
            if iss["severity"] == "error":
                error_count += 1
            else:
                warn_count += 1

    for item in check_tex_structure(segments):
        issues_out.append(item)
        category_counts[item["category"]] += 1
        if item["severity"] == "error":
            error_count += 1
        else:
            warn_count += 1

    issues_out.sort(key=lambda x: (SEVERITY_ORDER.get(x["severity"], 9), x["seq"], CATEGORY_ORDER.index(x["category"]) if x["category"] in CATEGORY_ORDER else 99, x["message"]))
    categories = []
    for key in CATEGORY_ORDER:
        c = category_counts.get(key, 0)
        meta = CATEGORY_META[key]
        if c:
            categories.append({"key": key, "label": meta["label"], "severity": meta["severity"], "count": c})
    status = _status_for(error_count, warn_count)
    return {
        "status": status,
        "summary": {
            "errors": error_count,
            "warnings": warn_count,
            "issues": len(issues_out),
            "segments_total": content_segments,
            "segments_synced": synced,
            "pairs_checked": checked_pairs,
            "pairs_clean": checked_pairs - len({i["segment_id"] for i in issues_out if i["severity"] in ("error", "warn") and i["category"] in ("number", "term", "identical")}),
            "numbers_checked": numbers_checked,
            "terms_checked": len(glossary),
        },
        "categories": categories,
        "issues": issues_out,
        "note": "质检只校验确定性的结构问题：同步状态、缺失译文、同步错误、受保护片段警告、数字一致性、术语表合规与两侧雷同。它不能判断论证是否成立、引用是否真实支持陈述；这些仍需人工或另行审读。",
    }
