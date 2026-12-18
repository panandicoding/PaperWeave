from __future__ import annotations

import json

import pytest

import engine
import llm
import settings as settings_mod
import writing


def _settings(**over):
    s = dict(settings_mod.DEFAULTS)
    s.update({"api_key": "sk-test", "base_url": "http://127.0.0.1:9/v1", "model": "mock", "style_preset": "topconf", "context_paragraphs": 1})
    s.update(over)
    return s


def _seg(seq=1, en="", zh="", **kw):
    base = {
        "id": "s%d" % seq, "paper_id": "p1", "seq": seq, "kind": "paragraph", "level": 0, "section": "Introduction",
        "en": en, "zh": zh, "en_source": en, "zh_source": zh, "sync_state": "synced", "sync_target": None,
        "error": None, "warn": None, "rev": 1, "tex_cmd": "", "tex_opt": "", "meta": {},
    }
    base.update(kw)
    return base


def test_clean_output_strips_wrappers_and_labels():
    assert engine.clean_output("译文：这是正文。\n\n\n\n下一段。", "zh") == "这是正文。\n\n下一段。"
    assert engine.clean_output("```text\nTranslated text: [EN] hello\n```", "en") == "[EN] hello"
    assert engine.clean_output("Here is the translation:\n\n你好。", "zh") == "你好。"
    # Legitimate content is not removed.
    assert engine.clean_output("【中文】破折号——保留。", "zh") == "【中文】破折号——保留。"
    assert engine.clean_output("  A normal sentence.  ", "en") == "A normal sentence."


def test_build_translate_messages_has_context_glossary_and_tokens():
    seg = _seg(2, en=r"We use \cite{smith2024} and $x^2$ to improve accuracy.", zh="")
    ctx = _seg(1, en="Previous English paragraph.", zh="前一段中文。")
    nxt = _seg(3, en="Next English paragraph.", zh="后一段中文。")
    paper = {"title": "Test Paper", "notes": "保持克制的语气。"}
    glossary = [{"en": "accuracy", "zh": "准确率", "note": "指标"}]
    msgs, src = engine.build_translate_messages(seg, "zh", [ctx, seg, nxt], paper, glossary, _settings())
    assert msgs[0]["role"] == "system" and "学术双语翻译引擎" in msgs[0]["content"]
    assert "目标语言：简体中文" in msgs[0]["content"]
    assert "顶会" in msgs[0]["content"]
    u = msgs[1]["content"]
    assert "A Study" not in u and "Test Paper" in u
    assert "Previous English paragraph." in u and "前一段中文。" in u and "Next English paragraph." in u
    assert "accuracy => 准确率" in u and "保持克制的语气" in u
    assert json.dumps(r"\cite{smith2024}", ensure_ascii=False) in u
    assert json.dumps("$x^2$", ensure_ascii=False) in u
    assert src == seg["en"]
    # Translation direction en: source is zh and style is English.
    seg2 = _seg(4, en="", zh="我们使用 \\cite{a} 与 $x$。")
    msgs2, src2 = engine.build_translate_messages(seg2, "en", [seg2], {"title": "T"}, [], _settings(style_preset="concise"))
    assert "目标语言：English" in msgs2[0]["content"]
    assert "简洁" in msgs2[0]["content"] and "信息密度高" in msgs2[0]["content"]
    assert src2.startswith("我们使用")
    assert "\\cite{a}" in msgs2[1]["content"]


def test_context_respects_context_paragraphs_setting():
    seg = _seg(3, en="Middle.", zh="中。")
    prev = _seg(2, en="Prev.", zh="前。")
    nxt = _seg(4, en="Next.", zh="后。")
    msgs0, _ = engine.build_translate_messages(seg, "zh", [prev, seg, nxt], {"title": "T"}, [], _settings(context_paragraphs=0))
    assert "Prev." not in msgs0[1]["content"] and "Next." not in msgs0[1]["content"]
    msgs1, _ = engine.build_translate_messages(seg, "zh", [prev, seg, nxt], {"title": "T"}, [], _settings(context_paragraphs=1))
    assert "Prev." in msgs1[1]["content"] and "Next." in msgs1[1]["content"]


def test_translate_segment_success_and_retry(monkeypatch):
    calls = []

    def fake_ok(messages, settings, **kw):
        calls.append(messages)
        return "这是正文译文。"

    monkeypatch.setattr(engine.llm, "complete", fake_ok)
    seg = _seg(1, en="Plain source text.")
    res = engine.translate_segment(seg, "zh", [seg], {"title": "T"}, [], _settings())
    assert res["text"] == "这是正文译文。" and res["warn"] is None and res["repaired"] is False
    assert len(calls) == 1

    # First answer drops a protected token, second answer repairs it.
    responses = [
        "译文遗漏了引用。",
        r"译文保留了 \cite{smith2024} 与 $x^2$。",
    ]
    calls2 = []

    def fake_retry(messages, settings, **kw):
        calls2.append(messages)
        return responses[len(calls2) - 1]

    monkeypatch.setattr(engine.llm, "complete", fake_retry)
    seg2 = _seg(2, en=r"Source with \cite{smith2024} and $x^2$.")
    res2 = engine.translate_segment(seg2, "zh", [seg2], {"title": "T"}, [], _settings())
    assert res2["repaired"] is True and res2["warn"] is None
    assert len(calls2) == 2
    assert r"\cite{smith2024}" in res2["text"]
    assert "漏" in calls2[1][1]["content"] or "遗漏" in calls2[1][1]["content"]
    assert "重要修正" in calls2[1][1]["content"]

    # If both attempts lose the token, the result is returned with a warning.
    monkeypatch.setattr(engine.llm, "complete", lambda messages, settings, **kw: "仍然遗漏的译文。")
    res3 = engine.translate_segment(seg2, "zh", [seg2], {"title": "T"}, [], _settings())
    assert res3["warn"] and ("受保护片段" in res3["warn"])
    assert res3["text"] == "仍然遗漏的译文。"


def test_translate_segment_empty_and_locked():
    seg_empty = _seg(1, en="")
    res = engine.translate_segment(seg_empty, "zh", [seg_empty], {"title": "T"}, [], _settings())
    assert res["text"] == "" and res["warn"] is None
    locked = _seg(2, kind="locked", en=r"\begin{equation}x\end{equation}", zh="")
    with pytest.raises(engine.EngineError):
        engine.translate_segment(locked, "zh", [locked], {"title": "T"}, [], _settings())
    with pytest.raises(engine.EngineError):
        engine.translate_segment(_seg(3, en="x"), "fr", [_seg(3, en="x")], {"title": "T"}, [], _settings())


def test_rewrite_humanize_actions_and_protected_validation(monkeypatch):
    captured = []

    def fake(messages, settings, **kw):
        captured.append(messages)
        src = messages[1]["content"].split("【当前段落（请直接输出改写后的完整段落，语言不变）】\n")[1].split("\n\n再次强调：")[0]
        return src + "（已改写）" if "目标语言：简体中文" in messages[0]["content"] else src + " (revised)"

    monkeypatch.setattr(engine.llm, "complete", fake)
    base = _seg(1, zh=r"本文研究 \cite{a2024} 的方法，准确率提升 $5\%$。")
    res = engine.rewrite_segment(base, "zh", "humanize", [base], {"title": "T"}, [], _settings(), intensity="deep")
    assert res["text"].endswith("（已改写）") and res["label"] == "人工化重写"
    system = captured[0][0]["content"]
    assert "深度人工化" in system and "AI-sounding" in system or "AI 腔" in system
    assert "important" in captured[0][1]["content"].lower() or "human" in captured[0][1]["content"].lower() or "人工化" in captured[0][1]["content"]

    res2 = engine.rewrite_segment(base, "zh", "academic", [base], {"title": "T"}, [], _settings())
    assert res2["label"] == "更学术" and "学术润色" in captured[1][0]["content"]
    res3 = engine.rewrite_segment(base, "zh", "custom", [base], {"title": "T"}, [], _settings(), instruction="减少被动语态")
    assert res3["action"] == "custom" and "减少被动语态" in captured[2][1]["content"]
    assert "自定义改写要求" in captured[2][1]["content"]

    # English side keeps English instruction and English language guard.
    en_seg = _seg(2, en="We study things.")
    res_en = engine.rewrite_segment(en_seg, "en", "concise", [en_seg], {"title": "T"}, [], _settings())
    assert res_en["text"] == "We study things. (revised)"
    assert "目标语言：English" in captured[3][0]["content"] and "英文目标风格" in captured[3][0]["content"]

    # Missing protected tokens after retry raises EngineError (no silent damage).
    calls = {"n": 0}

    def bad(messages, settings, **kw):
        calls["n"] += 1
        return "改写后没有任何引用标记。"

    monkeypatch.setattr(engine.llm, "complete", bad)
    with pytest.raises(engine.EngineError) as ei:
        engine.rewrite_segment(base, "zh", "humanize", [base], {"title": "T"}, [], _settings())
    assert "受保护片段" in str(ei.value)
    assert calls["n"] == 2

    with pytest.raises(engine.EngineError):
        engine.rewrite_segment(base, "zh", "custom", [base], {"title": "T"}, [], _settings(), instruction="  ")
    with pytest.raises(engine.EngineError):
        engine.rewrite_segment(base, "zh", "custom", [base], {"title": "T"}, [], _settings(), instruction="x" * 301)
    with pytest.raises(engine.EngineError):
        engine.rewrite_segment(_seg(3, zh=""), "zh", "academic", [_seg(3, zh="")], {"title": "T"}, [], _settings())
    with pytest.raises(engine.EngineError):
        engine.rewrite_segment(base, "zh", "unknown", [base], {"title": "T"}, [], _settings())
    # Unchanged rewrite is fine and reports same text.
    monkeypatch.setattr(engine.llm, "complete", lambda messages, settings, **kw: r"本文研究 \cite{a2024} 的方法，准确率提升 $5\%$。")
    same = engine.rewrite_segment(base, "zh", "fluent", [base], {"title": "T"}, [], _settings())
    assert same["text"] == base["zh"]


def test_parse_terms_json_and_extract(monkeypatch):
    raw = '```json\n{"terms":[{"en":"evidence span","zh":"证据片段","note":"n"},{"en":"new term","zh":"新术语"},{"en":"new term","zh":"重复"},{"en":"","zh":"空"}]}\n```'
    existing = [{"en": "Evidence Span", "zh": "证据片段"}]
    terms = engine.parse_terms_json(raw, existing)
    assert terms == [{"en": "new term", "zh": "新术语", "note": ""}]
    # Plain array form is accepted too.
    terms2 = engine.parse_terms_json('[{"en":"audit protocol","zh":"审计流程"}]', [])
    assert terms2[0]["en"] == "audit protocol"
    with pytest.raises(engine.EngineError):
        engine.parse_terms_json("not json at all", [])

    captured = {}

    def fake(messages, settings, **kw):
        captured["messages"] = messages
        captured["kw"] = kw
        return '{"terms":[{"en":"audit protocol","zh":"审计流程","note":"x"}]}'

    monkeypatch.setattr(engine.llm, "complete", fake)
    out = engine.extract_glossary("We propose an audit protocol.", "T", [{"en": "audit protocol", "zh": "审计流程"}], _settings())
    assert out == []  # already exists after dedupe
    assert "学术术语抽取助手" in captured["messages"][0]["content"]
    assert captured["kw"].get("stream") is False


def test_paper_text_for_extraction_skips_locked_and_hidden():
    segs = [
        _seg(0, kind="title", en="My Title", zh="标题"),
        _seg(1, kind="heading", en="Introduction", zh="引言", level=1),
        _seg(2, en="Body paragraph.", zh="正文。"),
        _seg(3, kind="locked", en="\\begin{equation}x\\end{equation}"),
        _seg(4, en="Hidden command", meta={"hidden": True}),
    ]
    text = engine.paper_text_for_extraction(segs)
    assert "My Title" in text and "## Introduction" in text and "Body paragraph." in text
    assert "equation" not in text and "Hidden command" not in text


# ---------------------------------------------------------------------------
# Heuristic AI-trace analysis
# ---------------------------------------------------------------------------

HEAVY_EN = (
    "In today's rapidly evolving landscape of academic research, citation faithfulness has garnered significant attention. "
    "It is worth noting that existing approaches often fail to delve into the intricate interplay between generation and verification. "
    "Furthermore, these methods lack a comprehensive evaluation framework. Moreover, they do not leverage robust evidence spans. "
    "This paper aims to bridge the gap by showcasing a multifaceted, seamless pipeline. Ultimately, our pivotal contribution underscores the crucial role of attribution."
)
CLEAN_EN = (
    "In this paper, we study citation faithfulness. We annotate 1,200 generated claims against retrieved evidence and measure whether each citation supports the claim. "
    "Our analysis shows that models frequently cite retrieved but irrelevant passages. We release the annotation guide and evaluation scripts."
)
HEAVY_ZH = (
    "近年来，随着人工智能技术的快速发展，大模型在学术写作中的应用日益广泛。值得注意的是，如何确保引用忠实性已成为至关重要的核心问题。"
    "此外，现有研究往往缺乏全面、深入探讨，未能有效揭示生成与验证之间的内在联系。综上所述，本文旨在提出一种多维度、全方位的评估框架，"
    "以期为相关研究提供新的思路，具有重要的理论意义和实践价值。"
)
CLEAN_ZH = (
    "本文研究引用忠实性。我们标注了 1,200 条生成陈述，并逐条判断所引证据是否支持该陈述。"
    "结果显示，模型经常引用检索到但与陈述无关的段落。我们公开标注指南与评测脚本，供后续研究复现。"
)


def test_heuristic_scoring_separates_ai_cliche_from_clean_prose():
    heavy = writing.analyze_text(HEAVY_EN, "en")
    clean = writing.analyze_text(CLEAN_EN, "en")
    assert heavy["score"] >= 75 and clean["score"] <= 15
    assert heavy["markers"] and any(m["term"] == "delve" for m in heavy["markers"])
    assert clean["markers"] == []
    zh_heavy = writing.analyze_text(HEAVY_ZH, "zh")
    zh_clean = writing.analyze_text(CLEAN_ZH, "zh")
    assert zh_heavy["score"] >= 75 and zh_clean["score"] <= 15
    terms = {m["term"] for m in zh_heavy["markers"]}
    assert {"值得注意的是", "至关重要", "综上所述"} <= terms
    empty = writing.analyze_text("", "en")
    assert empty["score"] == 0 and empty["markers"] == []


def test_marker_variants_and_overlap():
    res = writing.analyze_text("We delved into it; this showcases seamless leverage and serves as a testament to it.", "en")
    terms = {m["term"]: m["count"] for m in res["markers"]}
    assert terms.get("delve") == 1
    assert terms.get("showcase") == 1 and terms.get("seamless") == 1 and terms.get("leverage") == 1
    assert terms.get("serves as a testament to") == 1
    # The longer phrase suppresses the nested "testament" marker.
    assert "testament" not in terms
    res_zh = writing.analyze_text("本文旨在深入探讨该问题，不仅提升效率，而且增强鲁棒性。", "zh")
    zterms = {m["term"] for m in res_zh["markers"]}
    assert "深入探讨" in zterms and "本文旨在" in zterms and "不仅……而且……" in zterms


def _doc_segments():
    return [
        _seg(0, kind="title", en="A Measured Title", zh="克制的标题"),
        _seg(1, kind="heading", en="1 Introduction", zh="1 引言", level=1),
        _seg(2, en=CLEAN_EN, zh=CLEAN_ZH, section="1 Introduction"),
        _seg(3, en=HEAVY_EN, zh=HEAVY_ZH, section="1 Introduction"),
        _seg(4, en=CLEAN_EN, zh=CLEAN_ZH, section="1 Introduction"),
        _seg(5, kind="locked", en="\\begin{figure}...\\end{figure}"),
    ]


def test_analyze_document_aggregates_and_flags():
    segs = _doc_segments()
    result = writing.analyze_document(segs)
    o = result["overall"]
    assert o["score"] >= 25 and o["en_score"] > o["zh_score"] - 30
    assert o["segments_screened"] == 5  # title + heading + 3 paragraphs; locked excluded
    assert o["markers_count"] > 10
    assert set(o) >= {"score", "level", "label", "en_score", "zh_score", "words_en", "chars_zh", "markers_count", "segments_screened"}
    cats = {c["key"]: c for c in result["categories"]}
    assert list(cats) == ["connector", "lexicon", "inflated", "pattern", "rhythm"]
    assert cats["lexicon"]["weight"] > 0 and cats["pattern"]["weight"] > 0
    assert result["top_markers"] and result["top_markers"][0]["count"] >= 1
    flags = result["flagged_segments"]
    assert len(flags) == 1
    f = flags[0]
    assert f["segment_id"] == "s3" and f["score"] >= 75
    assert f["en_score"] >= 75 and f["zh_score"] >= 75
    assert f["markers"] and {m["lang"] for m in f["markers"]} == {"en", "zh"}
    assert f["snippet_en"] and "In today's" in f["snippet_en"]
    assert "不是 AI 检测器" in result["note"]
    # diff vs source
    segs[2]["en"] = "An edited sentence."
    diff = writing.diff_vs_source(segs)
    assert diff["changed_segments"] == 1 and "s2" in diff["segment_ids"]
    # untranslated document: zh_score is None when there is no Chinese at all
    untrans = [_seg(1, en=CLEAN_EN, zh="")]
    r2 = writing.analyze_document(untrans)
    assert r2["overall"]["zh_score"] is None and r2["overall"]["score"] == writing.analyze_text(CLEAN_EN, "en")["score"]
    empty = writing.analyze_document([])
    assert empty["overall"]["score"] == 0 and empty["overall"]["zh_score"] is None and empty["flagged_segments"] == []


def test_llm_url_and_config_helpers():
    assert llm.chat_url("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1/chat/completions"
    assert llm.chat_url("https://api.deepseek.com/v1/") == "https://api.deepseek.com/v1/chat/completions"
    assert llm.chat_url("http://localhost:11434") == "http://localhost:11434/v1/chat/completions"
    assert llm.chat_url("https://x.test/v4/chat/completions") == "https://x.test/v4/chat/completions"
    assert settings_mod.is_configured({"base_url": "http://localhost:11434/v1", "model": "qwen", "api_key": ""}) is True
    assert settings_mod.is_configured({"base_url": "https://api.openai.com/v1", "model": "gpt", "api_key": ""}) is False
    assert settings_mod.is_configured({"base_url": "", "model": "gpt", "api_key": "sk-x"}) is False
    with pytest.raises(llm.LLMError):
        llm.complete([{"role": "user", "content": "hi"}], {"base_url": "https://api.openai.com/v1", "model": "gpt", "api_key": ""})
