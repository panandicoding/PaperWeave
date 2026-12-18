"""Heuristic AI-trace screening for English and Chinese academic drafts.

This is an interpretable writing-style signal, not an AI detector: it surfaces
stock transitions, inflated vocabulary, template constructions and unusually
uniform rhythm so the author can review them.  Every suggestion remains manual.
"""
from __future__ import annotations

import math
import re

CATEGORY_LABELS = {
    "connector": "套话衔接",
    "lexicon": "AI 高频词",
    "inflated": "空泛夸张",
    "pattern": "模板句式",
    "rhythm": "节奏与标点",
}
CATEGORY_ORDER = ["connector", "lexicon", "inflated", "pattern", "rhythm"]
FACTOR = 4.8
MIN_UNITS = 45.0


def _phrase(text: str, suffix: str = "") -> str:
    parts = [re.escape(p) for p in text.split()]
    body = r"\s+".join(parts)
    if suffix:
        body += r"(?:" + suffix + r")?"
    return r"(?<![A-Za-z])" + body + r"(?![A-Za-z])"


def _rx(pattern: str):
    return re.compile(pattern, re.IGNORECASE)


def _mk(pattern: str, term: str, weight: float, category: str) -> dict:
    return {"rx": _rx(pattern), "term": term, "weight": weight, "category": category}


EN_MARKERS = [
    # --- stock transitions / framing --------------------------------------
    _mk(_phrase("furthermore"), "furthermore", 1.5, "connector"),
    _mk(_phrase("moreover"), "moreover", 1.5, "connector"),
    _mk(_phrase("additionally"), "additionally", 1.2, "connector"),
    _mk(_phrase("in addition"), "in addition", 1.1, "connector"),
    _mk(_phrase("notably"), "notably", 1.2, "connector"),
    _mk(_phrase("importantly"), "importantly", 1.1, "connector"),
    _mk(_phrase("ultimately"), "ultimately", 1.1, "connector"),
    _mk(_phrase("overall"), "overall", 0.8, "connector"),
    _mk(_phrase("in conclusion"), "in conclusion", 2.0, "connector"),
    _mk(_phrase("to summarize"), "to summarize", 1.4, "connector"),
    _mk(_phrase("to sum up"), "to sum up", 1.5, "connector"),
    _mk(_phrase("first and foremost"), "first and foremost", 2.2, "connector"),
    _mk(_phrase("firstly"), "firstly", 1.4, "connector"),
    _mk(_phrase("secondly"), "secondly", 1.2, "connector"),
    _mk(_phrase("thirdly"), "thirdly", 1.2, "connector"),
    _mk(_phrase("lastly"), "lastly", 1.1, "connector"),
    _mk(_phrase("in today's"), "in today's", 2.0, "connector"),
    _mk(_phrase("in an era of"), "in an era of", 2.0, "connector"),
    _mk(_phrase("more than ever"), "more than ever", 1.5, "connector"),
    # --- AI-favoured lexicon ---------------------------------------------
    _mk(r"(?<![A-Za-z])delv(?:e|es|ed|ing|er|ers)(?![A-Za-z])", "delve", 3.0, "lexicon"),
    _mk(_phrase("pivotal"), "pivotal", 2.8, "lexicon"),
    _mk(_phrase("intricate", "s|ly|d") + "|" + _phrase("intricac", "y|ies"), "intricate / intricacies", 2.6, "lexicon"),
    _mk(_phrase("tapestry"), "tapestry", 3.2, "lexicon"),
    _mk(_phrase("testament"), "testament", 2.8, "lexicon"),
    _mk(_phrase("realm", "s"), "realm", 2.8, "lexicon"),
    _mk(_phrase("landscape", "s"), "landscape", 2.0, "lexicon"),
    _mk(_phrase("navigat", "e|es|ed|ing") , "navigate", 2.2, "lexicon"),
    _mk(_phrase("leverag", "e|es|ed|ing") , "leverage", 2.4, "lexicon"),
    _mk(_phrase("seamless", "ly"), "seamless", 2.6, "lexicon"),
    _mk(_phrase("multifaceted"), "multifaceted", 2.8, "lexicon"),
    _mk(_phrase("holistic"), "holistic", 2.4, "lexicon"),
    _mk(_phrase("paramount"), "paramount", 2.4, "lexicon"),
    _mk(_phrase("foster", "s|ed|ing"), "foster", 2.3, "lexicon"),
    _mk(_phrase("elucidat", "e|es|ed|ing"), "elucidate", 2.6, "lexicon"),
    _mk(_phrase("meticulous", "ly"), "meticulous", 2.8, "lexicon"),
    _mk(_phrase("showcas", "e|es|ed|ing"), "showcase", 2.6, "lexicon"),
    _mk(_phrase("garner", "s|ed|ing"), "garner", 2.4, "lexicon"),
    _mk(_phrase("burgeoning"), "burgeoning", 2.8, "lexicon"),
    _mk(_phrase("ever-evolving") + "|" + _phrase("ever evolving"), "ever-evolving", 3.0, "lexicon"),
    _mk(_phrase("cutting-edge") + "|" + _phrase("cutting edge"), "cutting-edge", 2.4, "lexicon"),
    _mk(_phrase("game-chang", "er|ers|ing"), "game-changer", 3.0, "lexicon"),
    _mk(_phrase("unlock", "s|ed|ing"), "unlock", 2.2, "lexicon"),
    _mk(_phrase("paradigm", "s|atic"), "paradigm", 1.8, "lexicon"),
    _mk(_phrase("synerg", "y|ies|istic"), "synergy", 2.6, "lexicon"),
    _mk(_phrase("nuanced"), "nuanced", 2.0, "lexicon"),
    _mk(_phrase("profound", "ly"), "profound", 2.0, "lexicon"),
    _mk(_phrase("myriad"), "myriad", 2.6, "lexicon"),
    _mk(_phrase("plethora"), "plethora", 2.8, "lexicon"),
    _mk(_phrase("embark", "s|ed|ing"), "embark", 2.4, "lexicon"),
    _mk(_phrase("spearhead", "s|ed|ing"), "spearhead", 2.8, "lexicon"),
    _mk(_phrase("cornerstone"), "cornerstone", 2.6, "lexicon"),
    _mk(_phrase("beacon"), "beacon", 2.8, "lexicon"),
    _mk(_phrase("quintessential", "ly"), "quintessential", 3.0, "lexicon"),
    _mk(_phrase("transformative"), "transformative", 2.2, "lexicon"),
    _mk(_phrase("unprecedented"), "unprecedented", 2.3, "lexicon"),
    _mk(_phrase("groundbreaking") + "|" + _phrase("ground-breaking"), "groundbreaking", 2.5, "lexicon"),
    _mk(_phrase("revolutioniz", "e|es|ed|ing"), "revolutionize", 2.5, "lexicon"),
    # --- inflated evaluation ----------------------------------------------
    _mk(_phrase("crucial"), "crucial", 2.0, "inflated"),
    _mk(_phrase("vital"), "vital", 1.8, "inflated"),
    _mk(_phrase("comprehensive", "ly"), "comprehensive", 1.5, "inflated"),
    _mk(_phrase("robust", "ly|ness"), "robust", 1.1, "inflated"),
    _mk(_phrase("significantly"), "significantly", 1.2, "inflated"),
    _mk(_phrase("substantial", "ly"), "substantial", 1.3, "inflated"),
    _mk(_phrase("remarkable", "ly"), "remarkable", 2.2, "inflated"),
    _mk(_phrase("invaluable"), "invaluable", 2.2, "inflated"),
    _mk(_phrase("world-class") + "|" + _phrase("world class"), "world-class", 2.6, "inflated"),
    _mk(_phrase("state-of-the-art") + "|" + _phrase("state of the art"), "state-of-the-art", 0.9, "inflated"),
    # --- template constructions -------------------------------------------
    _mk(_phrase("it is worth noting"), "it is worth noting", 3.0, "pattern"),
    _mk(_phrase("it is important to note"), "it is important to note", 3.0, "pattern"),
    _mk(_phrase("it should be noted"), "it should be noted", 2.4, "pattern"),
    _mk(_phrase("it is crucial to"), "it is crucial to", 2.4, "pattern"),
    _mk(_phrase("cannot be overstated"), "cannot be overstated", 3.0, "pattern"),
    _mk(_phrase("plays a crucial role") + "|" + _phrase("play a crucial role") + "|" + _phrase("played a crucial role"), "plays a crucial role", 3.2, "pattern"),
    _mk(_phrase("plays a pivotal role") + "|" + _phrase("play a pivotal role") + "|" + _phrase("played a pivotal role"), "plays a pivotal role", 3.2, "pattern"),
    _mk(_phrase("plays a key role") + "|" + _phrase("play a key role") + "|" + _phrase("played a key role"), "plays a key role", 2.2, "pattern"),
    _mk(_phrase("shed light on") + "|" + _phrase("sheds light on") + "|" + _phrase("shedding light on"), "shed light on", 2.6, "pattern"),
    _mk(_phrase("bridge the gap") + "|" + _phrase("bridges the gap") + "|" + _phrase("bridging the gap"), "bridge the gap", 2.8, "pattern"),
    _mk(_phrase("pave the way") + "|" + _phrase("paves the way") + "|" + _phrase("paving the way"), "pave the way", 2.8, "pattern"),
    _mk(_phrase("a wide range of"), "a wide range of", 2.6, "pattern"),
    _mk(_phrase("a growing body of"), "a growing body of", 2.4, "pattern"),
    _mk(_phrase("a large body of"), "a large body of", 2.2, "pattern"),
    _mk(_phrase("the key takeaway"), "the key takeaway", 2.8, "pattern"),
    _mk(_phrase("this paper aims to"), "this paper aims to", 1.4, "pattern"),
    _mk(r"\bnot\s+only\b[^.!?\n]{0,90}?\bbut\s+also\b", "not only … but also", 2.6, "pattern"),
    _mk(_phrase("serves as a testament to") + "|" + _phrase("serve as a testament to"), "serves as a testament to", 3.2, "pattern"),
]

ZH_MARKERS = [
    # --- framing / transitions -------------------------------------------
    _mk(r"值得注意的是", "值得注意的是", 2.2, "connector"),
    _mk(r"综上所述", "综上所述", 2.2, "connector"),
    _mk(r"总而言之", "总而言之", 2.0, "connector"),
    _mk(r"总的来说", "总的来说", 1.4, "connector"),
    _mk(r"总体而言", "总体而言", 1.3, "connector"),
    _mk(r"由此可见", "由此可见", 1.8, "connector"),
    _mk(r"不难发现", "不难发现", 1.8, "connector"),
    _mk(r"不难看出", "不难看出", 1.8, "connector"),
    _mk(r"此外", "此外", 1.1, "connector"),
    _mk(r"与此同时", "与此同时", 1.1, "connector"),
    _mk(r"首先", "首先", 0.8, "connector"),
    _mk(r"其次", "其次", 0.9, "connector"),
    _mk(r"再次", "再次", 0.8, "connector"),
    _mk(r"最后", "最后", 0.6, "connector"),
    _mk(r"另一方面", "另一方面", 0.7, "connector"),
    _mk(r"正如前文所述", "正如前文所述", 1.2, "connector"),
    # --- AI-favoured / inflated ------------------------------------------
    _mk(r"至关重要", "至关重要", 2.4, "inflated"),
    _mk(r"不可或缺", "不可或缺", 2.2, "inflated"),
    _mk(r"极大地", "极大地", 1.7, "inflated"),
    _mk(r"显著提升", "显著提升", 1.9, "inflated"),
    _mk(r"显著提高", "显著提高", 1.7, "inflated"),
    _mk(r"深远影响", "深远影响", 2.2, "inflated"),
    _mk(r"日益", "日益", 0.9, "inflated"),
    _mk(r"蓬勃发展", "蓬勃发展", 2.2, "inflated"),
    _mk(r"赋能", "赋能", 2.6, "lexicon"),
    _mk(r"多维度", "多维度", 2.2, "lexicon"),
    _mk(r"全方位", "全方位", 1.7, "inflated"),
    _mk(r"深入探讨", "深入探讨", 2.2, "lexicon"),
    _mk(r"全面剖析", "全面剖析", 2.2, "lexicon"),
    _mk(r"核心关键", "核心关键", 1.8, "inflated"),
    _mk(r"重中之重", "重中之重", 2.0, "inflated"),
    _mk(r"具有重要的理论意义和实践价值", "具有重要的理论意义和实践价值", 3.0, "pattern"),
    _mk(r"具有重要的理论意义", "具有重要的理论意义", 2.5, "pattern"),
    _mk(r"具有重要的实践意义", "具有重要的实践意义", 2.2, "pattern"),
    _mk(r"提供了?新的思路", "提供了新的思路", 2.1, "pattern"),
    _mk(r"有效地", "有效地", 1.1, "inflated"),
    _mk(r"更好地", "更好地", 0.9, "inflated"),
    _mk(r"显著", "显著", 1.1, "inflated"),
    _mk(r"全面", "全面", 0.8, "inflated"),
    _mk(r"助力", "助力", 1.7, "lexicon"),
    _mk(r"引领", "引领", 1.5, "lexicon"),
    _mk(r"革新", "革新", 1.6, "lexicon"),
    _mk(r"重塑", "重塑", 1.9, "lexicon"),
    _mk(r"无缝", "无缝", 1.9, "lexicon"),
    _mk(r"范式", "范式", 0.9, "lexicon"),
    _mk(r"鲁棒", "鲁棒", 0.7, "lexicon"),
    # --- template constructions ------------------------------------------
    _mk(r"不仅[^。！？\n]{0,60}?(?:而且|还|也)", "不仅……而且……", 2.5, "pattern"),
    _mk(r"一方面[^。！？\n]{0,90}?另一方面", "一方面……另一方面……", 1.9, "pattern"),
    _mk(r"随着[^。！？\n]{0,45}?的?(?:不断|快速|迅猛)?发展", "随着……的发展", 2.5, "pattern"),
    _mk(r"在当今[^。！？\n]{0,25}?(?:时代|背景下|社会)", "在当今……时代", 2.5, "pattern"),
    _mk(r"近年来", "近年来", 1.1, "connector"),
    _mk(r"本文旨在", "本文旨在", 1.5, "pattern"),
    _mk(r"以期", "以期", 1.4, "pattern"),
    _mk(r"扮演着[^。！？\n]{0,20}?角色", "扮演着……角色", 1.8, "pattern"),
]


def _en_words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*", text or "")


def _zh_units(text: str) -> float:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*", text or ""))
    return cjk / 1.62 + latin


def _en_sentences(text: str) -> list[str]:
    t = re.sub(r"\b(?:et al|e\.g|i\.e|vs|Fig|Eq|Sec|Dr|Mr|Ms|Prof)\.", lambda m: m.group(0).replace(".", "§"), text or "")
    t = re.sub(r"\$[^$]*\$", " MATH ", t)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(\$])|\n+", t)
    return [p.replace("§", ".").strip() for p in parts if len(_en_words(p.replace("§", "."))) >= 2 or len(p.strip()) > 30]


def _zh_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?])|\n+", text or "")
    return [p.strip() for p in parts if len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", p)) >= 4]


def _matches(text: str, specs: list[dict]) -> list[dict]:
    hits = []
    for spec in specs:
        for m in spec["rx"].finditer(text):
            hits.append((m.start(), m.end(), spec))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    chosen = []
    last_end = -1
    for a, b, spec in hits:
        if a < last_end:
            continue
        chosen.append(spec)
        last_end = b
    grouped: dict[str, dict] = {}
    for spec in chosen:
        key = spec["term"]
        if key not in grouped:
            grouped[key] = {"term": key, "count": 0, "weight": spec["weight"], "category": spec["category"]}
        grouped[key]["count"] += 1
    return sorted(grouped.values(), key=lambda x: (-x["count"] * x["weight"], x["term"]))


def _std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return math.sqrt(var)


def analyze_text(text: str, lang: str) -> dict:
    text = text or ""
    out = {
        "lang": lang,
        "score": 0,
        "units": 0,
        "sentences": 0,
        "avg_sentence": 0.0,
        "sentence_cv": 0.0,
        "rhythm_penalty": 0.0,
        "markers": [],
        "category_weights": {},
    }
    if not text.strip():
        return out
    if lang == "en":
        markers = _matches(text, EN_MARKERS)
        units = float(len(_en_words(text)))
        sents = _en_sentences(text)
        lens = [len(_en_words(s)) for s in sents]
        lens = [n for n in lens if n > 0]
        avg = sum(lens) / len(lens) if lens else 0.0
        cv = (_std([float(x) for x in lens]) / avg) if len(lens) >= 3 and avg > 0 else 0.0
        rhythm = 0.0
        if len(lens) >= 3:
            if cv < 0.22:
                rhythm += 5.0
            elif cv < 0.35:
                rhythm += 2.5
            elif cv < 0.48:
                rhythm += 0.8
        em = len(re.findall(r"—|\s--\s", text))
        if units >= 60 and em >= 2:
            rhythm += min(4.0, 1.2 * (em - 1))
    else:
        markers = _matches(text, ZH_MARKERS)
        units = _zh_units(text)
        sents = _zh_sentences(text)
        lens = [len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", s)) for s in sents]
        lens = [n for n in lens if n > 0]
        avg = sum(lens) / len(lens) if lens else 0.0
        cv = (_std([float(x) for x in lens]) / avg) if len(lens) >= 3 and avg > 0 else 0.0
        rhythm = 0.0
        if len(lens) >= 3:
            if cv < 0.20:
                rhythm += 4.5
            elif cv < 0.32:
                rhythm += 2.2
            elif cv < 0.44:
                rhythm += 0.7
        dash = len(re.findall(r"——|—{1}", text))
        if units >= 50 and dash >= 2:
            rhythm += min(3.5, 1.1 * (dash - 1))
    rhythm = round(min(rhythm, 8.5), 1)
    weight_sum = sum(m["count"] * m["weight"] for m in markers)
    base = (weight_sum / max(units, MIN_UNITS)) * 100.0 * FACTOR
    score = int(max(0, min(100, round(base + rhythm))))
    cat: dict[str, float] = {}
    for m in markers:
        cat[m["category"]] = cat.get(m["category"], 0.0) + m["count"] * m["weight"]
    if rhythm > 0:
        cat["rhythm"] = cat.get("rhythm", 0.0) + rhythm
    out.update(
        {
            "score": score,
            "units": int(round(units)),
            "sentences": len(lens),
            "avg_sentence": round(avg, 1),
            "sentence_cv": round(cv, 2),
            "rhythm_penalty": rhythm,
            "markers": markers,
            "category_weights": {k: round(v, 1) for k, v in cat.items()},
        }
    )
    return out


def _snippet(text: str, markers: list[dict], width: int = 78) -> str:
    if not text:
        return ""
    low = text.lower()
    pos = -1
    for m in markers:
        term = m["term"].split(" / ")[0].split(" ")[0].strip()
        if not term:
            continue
        p = low.find(term.lower())
        if p != -1 and (pos == -1 or p < pos):
            pos = p
    if pos == -1:
        return re.sub(r"\s+", " ", text)[: width * 2]
    start = max(0, pos - width)
    end = min(len(text), pos + width)
    s = re.sub(r"\s+", " ", text[start:end]).strip()
    return ("…" if start > 0 else "") + s + ("…" if end < len(text) else "")


def level_for(score: int) -> tuple[str, str]:
    if score < 25:
        return "natural", "自然克制"
    if score < 50:
        return "mild", "轻度痕迹"
    if score < 75:
        return "medium", "中度痕迹"
    return "heavy", "明显 AI 腔"


def analyze_document(segments: list[dict]) -> dict:
    """Aggregate writing-style analysis for visible, translatable blocks."""
    analyzed = []
    for seg in segments:
        if seg.get("kind") == "locked" or (seg.get("meta") or {}).get("hidden"):
            continue
        en_text = (seg.get("en") or "").strip()
        zh_text = (seg.get("zh") or "").strip()
        if not en_text and not zh_text:
            continue
        a_en = analyze_text(en_text, "en") if en_text else analyze_text("", "en")
        a_zh = analyze_text(zh_text, "zh") if zh_text else analyze_text("", "zh")
        has_en = bool(en_text)
        has_zh = bool(zh_text)
        combined = max(a_en["score"] if has_en else 0, a_zh["score"] if has_zh else 0)
        markers = []
        for lang, a in (("en", a_en), ("zh", a_zh)):
            for m in a["markers"]:
                markers.append({**m, "lang": lang})
        markers.sort(key=lambda x: (-x["count"] * x["weight"], x["term"]))
        weight = max(a_en["units"] if has_en else 0, a_zh["units"] if has_zh else 0, 1)
        if seg.get("kind") in ("title", "heading"):
            weight = max(weight * 0.75, 1)
        analyzed.append(
            {
                "seg": seg,
                "en": a_en,
                "zh": a_zh,
                "combined": combined,
                "markers": markers,
                "weight": weight,
                "has_en": has_en,
                "has_zh": has_zh,
            }
        )

    total_w = sum(x["weight"] for x in analyzed) or 1
    en_items = [x for x in analyzed if x["has_en"] and x["en"]["units"] > 0]
    zh_items = [x for x in analyzed if x["has_zh"] and x["zh"]["units"] > 0]
    en_w = sum(x["weight"] for x in en_items) or 1
    zh_w = sum(x["weight"] for x in zh_items) or 1
    en_score = round(sum(x["en"]["score"] * x["weight"] for x in en_items) / en_w) if en_items else 0
    zh_score = round(sum(x["zh"]["score"] * x["weight"] for x in zh_items) / zh_w) if zh_items else None
    combined_score = int(round(sum(x["combined"] * x["weight"] for x in analyzed) / total_w))
    level_key, level_label = level_for(combined_score)

    cat_weights: dict[str, float] = {}
    cat_counts: dict[str, int] = {}
    agg_markers: dict[tuple[str, str], dict] = {}
    total_words_en = 0
    total_cjk_zh = 0
    total_markers = 0
    for x in analyzed:
        total_words_en += x["en"]["units"] if x["has_en"] else 0
        total_cjk_zh += len(re.findall(r"[\u4e00-\u9fff]", x["seg"].get("zh") or ""))
        for lang, a in (("en", x["en"]), ("zh", x["zh"])):
            for k, v in a["category_weights"].items():
                cat_weights[k] = cat_weights.get(k, 0.0) + v
                if k != "rhythm":
                    cat_counts[k] = cat_counts.get(k, 0) + 1
            for m in a["markers"]:
                key = (lang, m["term"])
                total_markers += m["count"]
                if key not in agg_markers:
                    agg_markers[key] = {**m, "lang": lang, "count": 0}
                agg_markers[key]["count"] += m["count"]
    # Category occurrence counts should reflect actual marker occurrences, not category presence.
    cat_counts = {}
    for (lang, term), m in agg_markers.items():
        cat_counts[m["category"]] = cat_counts.get(m["category"], 0) + m["count"]

    top_markers = sorted(agg_markers.values(), key=lambda x: (-x["count"] * x["weight"], -x["count"], x["term"]))[:14]
    categories = []
    for key in CATEGORY_ORDER:
        w = round(cat_weights.get(key, 0.0), 1)
        c = cat_counts.get(key, 0)
        if key == "rhythm":
            c = sum(1 for x in analyzed if x["en"]["rhythm_penalty"] > 0 or x["zh"]["rhythm_penalty"] > 0)
        categories.append({"key": key, "label": CATEGORY_LABELS[key], "weight": w, "count": c})

    flagged = sorted(
        [x for x in analyzed if x["combined"] >= 12 and (x["markers"] or x["en"]["rhythm_penalty"] or x["zh"]["rhythm_penalty"])],
        key=lambda x: (-x["combined"], x["seg"]["seq"]),
    )[:40]
    flagged_out = []
    for x in flagged:
        seg = x["seg"]
        lvl_key, lvl_label = level_for(x["combined"])
        flagged_out.append(
            {
                "segment_id": seg["id"],
                "seq": seg["seq"],
                "section": seg.get("section") or "",
                "kind": seg.get("kind") or "paragraph",
                "score": x["combined"],
                "level": lvl_key,
                "level_label": lvl_label,
                "en_score": x["en"]["score"] if x["has_en"] else 0,
                "zh_score": x["zh"]["score"] if x["has_zh"] else 0,
                "markers": x["markers"],
                "snippet_en": _snippet(seg.get("en") or "", [m for m in x["markers"] if m["lang"] == "en"]),
                "snippet_zh": _snippet(seg.get("zh") or "", [m for m in x["markers"] if m["lang"] == "zh"]),
            }
        )

    return {
        "overall": {
            "score": combined_score,
            "level": level_key,
            "label": level_label,
            "en_score": en_score,
            "zh_score": zh_score,
            "words_en": total_words_en,
            "chars_zh": total_cjk_zh,
            "markers_count": total_markers,
            "segments_screened": len(analyzed),
        },
        "categories": categories,
        "top_markers": top_markers,
        "flagged_segments": flagged_out,
        "note": "「AI 痕迹指数」是基于套话词表、模板句式与句长节奏的启发式写作体检，不是 AI 检测器；低分不代表没有 AI 参与，高分也应逐条人工判断，尤其不要为了降分牺牲论证准确与 hedging 强度。",
    }


def diff_vs_source(segments: list[dict]) -> dict:
    """Lightweight change statistics against imported English."""
    visible = [s for s in segments if s.get("kind") != "locked" and not (s.get("meta") or {}).get("hidden")]
    changed = [s for s in visible if (s.get("en_source") or "").strip() and (s.get("en") or "").strip() != (s.get("en_source") or "").strip()]
    return {"changed_segments": len(changed), "segment_ids": [s["id"] for s in changed]}
