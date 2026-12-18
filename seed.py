"""Built-in bilingual demo paper (seeded once on first launch)."""
from __future__ import annotations

import db as dbm
import parsers

DEMO_TITLE_EN = "Beyond Fluency: Auditing Citation Faithfulness in LLM-Assisted Academic Writing"
DEMO_TITLE_ZH = "超越流畅：审计大模型辅助学术写作中的引用忠实性"


def _b(kind: str, en: str, zh: str = "", *, level: int = 0, source: str | None = None, meta: dict | None = None) -> dict:
    b = {
        "kind": kind,
        "text": en,
        "en": en,
        "zh": zh,
        "en_source": en if source is None else source,
        "level": level,
        "meta": meta or {},
    }
    return b


def _lock(text: str, locked_type: str, label: str) -> dict:
    return {
        "kind": "locked",
        "text": text,
        "en": text,
        "en_source": text,
        "level": 0,
        "meta": {"locked_type": locked_type, "label": label},
    }


ABS_SRC = (
    "In recent years, large language models have garnered significant attention in academic writing. "
    "It is worth noting that citation faithfulness plays a crucial role in ensuring research integrity. "
    "However, existing studies often fail to delve into the intricate relationship between fluent generation and verifiable attribution. "
    "Furthermore, most evaluation frameworks lack a comprehensive, holistic account of claim-level support. "
    "In this paper, we aim to bridge the gap by introducing a meticulous and seamless audit protocol that leverages fine-grained evidence spans. "
    "Our results underscore the pivotal importance of separating surface fluency from evidential grounding."
)
ABS_EN = (
    "Large language models now draft literature reviews, rebuttals, and related-work sections, but a fluent citation is not necessarily a faithful one. "
    "Existing evaluations tend to score the presence of a citation rather than whether the cited passage supports the claim it accompanies. "
    "We introduce a claim-level audit protocol that separates surface fluency from evidential grounding and apply it to 1,200 generated claims across three disciplines. "
    "The protocol is deliberately narrow: it asks only whether a reader, given the cited evidence, would accept the associated claim."
)
ABS_ZH = (
    "大模型已经开始撰写文献综述、审稿回复与相关工作段落，但引用读起来流畅，并不意味着它忠实。"
    "现有评测往往只检查是否附了引用，而不判断被引段落是否真正支持所伴随的陈述。"
    "我们提出一套陈述级审计流程，把表层流畅度与证据支撑分开考察，并将其应用于三个学科的 1,200 条生成陈述。"
    "该流程刻意保持窄口径：它只追问一个问题——如果读者只看到被引证据，是否会接受相应陈述。"
)

ABS2_EN = (
    "Across finance, biomedicine, and computer science, 31.4% of citations pointed to sources that were relevant to the topic but did not support the sentence they were attached to. "
    "The rate varied more by section than by model: related-work paragraphs were the most vulnerable, whereas method sections were rarely affected. "
    "Human adjudicators agreed on 86% of cases after a short calibration round. "
    "These findings suggest that faithfulness should be evaluated at the level of individual claims and evidence spans, not at the level of whole documents."
)
ABS2_ZH = (
    "在金融、生物医学与计算机科学三个领域中，31.4% 的引用指向了主题相关、却并不支持所附句子的文献。"
    "比例随章节变化的幅度大于随模型变化的幅度：相关工作段落最容易出问题，方法章节则很少受影响。"
    "经过一轮简短校准后，人工评判者在 86% 的案例上达成一致。"
    "结果表明，忠实性应在单条陈述与证据片段的层面评估，而不是在整篇文档的层面评估。"
)

INTRO1_EN = (
    "In today's rapidly evolving landscape of academic publishing, large language models have emerged as powerful assistants that can dramatically accelerate the writing process. "
    "It is worth noting that this transformative technology not only improves efficiency but also raises crucial questions about research integrity. "
    "Furthermore, as these models become increasingly ubiquitous, researchers must grapple with the intricate challenges of verifying whether generated citations accurately support their claims. "
    "Moreover, the ability to produce seamless and persuasive prose should not be mistaken for genuine understanding. "
    "Ultimately, understanding the multifaceted nature of citation faithfulness is pivotal for the responsible adoption of AI writing tools."
)
INTRO1_ZH = (
    "在当今快速演进的学术出版环境中，大模型已成为能够显著加快写作进程的有力助手。"
    "值得注意的是，这项变革性技术不仅提升了效率，也带来了关乎科研诚信的关键问题。"
    "此外，随着这类模型日益普及，研究者必须应对一个复杂挑战：核查生成的引用是否准确支持其陈述。"
    "而且，行文无缝、富有说服力，不应被误认为真正理解了文献。"
    "归根结底，把握引用忠实性的多面性，对于负责任地使用 AI 写作工具至关重要。"
)

INTRO2_EN = (
    "Consider a familiar failure. A draft states that retrieval-augmented generation reduces hallucination and cites a survey on retrieval. "
    "The survey is real and relevant, yet it contains no comparison of hallucination rates. "
    "A citation-only checker accepts the sentence; a reader who opens the survey does not. "
    "The gap between these two judgments is what we call a citation-faithfulness failure."
)
INTRO2_ZH = (
    "考虑一个常见的失败情形。草稿写道，检索增强生成能够减少幻觉，并引用了一篇关于检索的综述。"
    "这篇综述真实存在且主题相关，却并没有比较幻觉率。"
    "只检查引用是否存在的工具会放行这句话；而翻开综述的读者不会。"
    "这两种判断之间的落差，就是我们所说的引用忠实性失败。"
)

INTRO3_PREV_ZH = (
    "这一区分对于评估写作助手而言至关重要。模型可能学会在看似合理的句末放置引用，而不理解哪条证据支持哪条陈述。"
    "如果评估指标奖励的是表面模式，生成文本将趋于流畅但缺乏依据的归因。因此，我们直接衡量忠实性："
    "给定一项陈述及其附带的证据片段，证据是否支持该陈述？"
)
INTRO3_EN = (
    "This distinction matters for how we evaluate writing assistants. "
    "A model can learn to place citations at plausible sentence boundaries without learning which evidence licenses which claim. "
    "If our metrics reward the surface pattern, generated text will converge on fluent but ungrounded attribution. "
    "We therefore measure faithfulness directly: given a claim and the evidence span attached to it, does the evidence support the claim?"
)
INTRO3_ZH = (
    "这一区分直接影响我们如何评价写作助手。"
    "模型可以学会在看似合理的句末放置引用，却不一定学会哪条证据能够支持哪条陈述。"
    "如果指标奖励的是表层模式，生成文本就会趋同于流畅却缺乏依据的引用。"
    "因此，我们直接测量忠实性：给定一条陈述和它所附的证据片段，这段证据是否支持该陈述？"
)

INTRO4_EN = (
    "Our contributions are threefold. First, we release a claim-level audit protocol with an explicit decision rubric. "
    "Second, we report how citation faithfulness varies across disciplines, sections, and evidence types. "
    "Third, we show that a lightweight verifier trained on rubric labels outperforms citation-presence baselines, while still deferring borderline cases to human reviewers."
)
INTRO4_ZH = (
    "本文的贡献有三点。第一，我们发布一套带有明确决策细则的陈述级审计流程。"
    "第二，我们报告引用忠实性如何随学科、章节与证据类型变化。"
    "第三，我们证明，在评分细则标签上训练的轻量验证器优于仅判断引用是否存在的基线，同时仍会把边界案例交给人工审阅。"
)

RELATED1_EN = (
    "Prior work on citation evaluation has largely focused on automatic citation generation. "
    "Early systems retrieved candidate papers and inserted them after generated sentences; later benchmarks asked whether a cited paper existed and matched its title. "
    "These benchmarks are valuable, but they conflate retrieval quality with attribution quality. "
    "A paper can be retrieved for the right topic and still fail to support the specific claim."
)
RELATED1_ZH = (
    "此前的引用评估研究主要关注自动引用生成。早期系统先检索候选论文，再把它们插到生成句之后；后来的基准则检查被引论文是否存在、标题是否匹配。"
    "这些基准很有价值，但它们把检索质量与归因质量混为一谈。一篇论文可能因主题相近而被检索到，却仍不足以支持某条具体陈述。"
)

RELATED2_EN = (
    "More recent studies have begun to examine attribution at a finer grain. Notably, several benchmarks ask annotators to judge whether a cited passage entails a generated claim, and they report substantial variation across domains. "
    "Additionally, some work highlights the importance of examining evidence sufficiency rather than surface overlap. "
    "Nevertheless, existing datasets rarely expose the decision rubric to readers, which makes disagreements difficult to interpret. "
    "In this work, we make the rubric explicit so that human and automatic judgments can be compared on the same terms."
)
RELATED2_ZH = (
    "更近的研究开始以更细的粒度考察归因。值得注意的是，若干基准要求标注者判断被引段落是否蕴含生成陈述，并报告了不同领域之间的显著差异。"
    "此外，一些工作强调应检查证据是否充分，而非表层重叠。"
    "然而，现有数据集很少向读者公开决策细则，导致分歧难以解释。在本研究中，我们明确给出评分细则，使人工判断与自动判断能够在同一标准下比较。"
)

METHOD1_EN = (
    "The protocol treats a citation as a triple of claim, citation marker, and evidence span. "
    "Annotators see the claim in bold and the evidence span in a separate panel, with the rest of the source paper hidden. "
    "They choose one of four labels: supports, partially supports, related but unsupported, or contradicts. "
    "Partial support is reserved for cases where the evidence establishes part of the claim; stylistic overlap alone never qualifies."
)
METHOD1_ZH = (
    "该流程把一条引用视为「陈述—引用标记—证据片段」的三元组。标注者会看到加粗的陈述，以及独立面板中的证据片段，而原文的其余部分被隐藏。"
    "他们从四个标签中选择一个：支持、部分支持、相关但未支持、相矛盾。只有当证据能够确立陈述的一部分时，才使用部分支持；仅存在措辞或主题上的重叠永远不够。"
)

METHOD2_EN = r"Let $s(c,e)\in\{0,1\}$ denote whether evidence span $e$ supports claim $c$, and let $k$ be the number of evidence spans attached to a paragraph. The paragraph score is $F=\frac{1}{k}\sum_{i=1}^{k}s(c,e_i)$. We report $F$ alongside the fraction of citations marked as unrelated, because the two errors have different remedies: a low $F$ with relevant citations calls for better evidence selection, whereas irrelevant citations call for better retrieval."
METHOD2_ZH = r"令 $s(c,e)\in\{0,1\}$ 表示证据片段 $e$ 是否支持陈述 $c$，并令 $k$ 为某段落所附证据片段的数量。段落得分为 $F=\frac{1}{k}\sum_{i=1}^{k}s(c,e_i)$。我们同时报告 $F$ 与被标为不相关的引用比例，因为两类错误的补救方式不同：引用相关但 $F$ 偏低，需要改进证据选择；引用本身不相关，则需要改进检索。"

METHOD3_EN = (
    "Two annotators labeled 300 overlapping claims in a pilot. Cohen's kappa was 0.71 before calibration and 0.78 afterward. "
    "Disagreements concentrated on partially supports cases, where the evidence supported a weaker version of the claim. "
    "We therefore added an explicit rule: if the claim uses a causal verb such as improves or prevents and the evidence reports only a correlation, the label is partially supports at best."
)
METHOD3_ZH = (
    "两名标注者在预实验中共同标注了 300 条重叠陈述。校准前 Cohen's kappa 为 0.71，校准后为 0.78。"
    "分歧集中在「部分支持」的情形：证据只支持陈述的较弱版本。因此我们补充了一条明确规则：如果陈述使用「提升」「防止」等因果动词，而证据只报告了相关性，那么最多只能标为部分支持。"
)

RESULTS1_EN = (
    "Table 1 summarizes faithfulness by discipline. Computer science had the highest support rate (74.8%), followed by biomedicine (66.2%) and finance (58.9%). "
    "The ranking was stable across the three models we tested. Notably, the gap between the best and worst model within a discipline was smaller than the gap between disciplines, which suggests that domain conventions shape what counts as adequate support."
)
RESULTS1_ZH = (
    "表 1 按学科汇总了忠实性结果。计算机科学的支持率最高（74.8%），其次是生物医学（66.2%）和金融（58.9%）。"
    "在我们测试的三个模型上，这一排序保持稳定。值得注意的是，同一学科内最好与最差模型之间的差距，小于学科之间的差距，这提示领域惯例会影响什么才算充分的证据支持。"
)

RESULTS2_EN = (
    "Section-level variation was larger still. Related-work paragraphs accounted for 43% of unsupported citations, although they represented only 19% of the corpus. "
    "Method paragraphs, by contrast, had a support rate of 91.2%. One explanation is that method claims are narrower and cite the specific technique being used, while related-work sentences often make broad comparative claims that no single cited paper establishes."
)
RESULTS2_ZH = (
    "章节层面的差异更大。相关工作段落占全部不支持引用的 43%，却只占语料的 19%。相比之下，方法段落的支持率达到 91.2%。"
    "一种解释是，方法陈述更窄，引用的是所采用的具体技术；而相关工作句子常作出宽泛的比较性判断，任何单篇被引论文都无法独立支撑。"
)

RESULTS3_EN = (
    "A lightweight verifier trained on 1,800 rubric labels reached 0.79 macro-F1 on held-out claims, compared with 0.51 for a citation-presence baseline and 0.64 for an entailment model trained on generic NLI data. "
    "Performance dropped to 0.61 on finance, where evidence often spans several tables. We release its confidence scores so that borderline cases can be routed to humans rather than silently accepted."
)
RESULTS3_ZH = (
    "一个轻量验证器在 1,800 条评分细则标签上训练后，在留出陈述上取得 0.79 的宏平均 F1；仅判断引用是否存在的基线为 0.51，在通用 NLI 数据上训练的蕴含模型为 0.64。"
    "在金融领域，其性能降至 0.61，因为那里的证据常跨越多张表格。我们公开其置信度分数，以便把边界案例转交人工，而不是静默接受。"
)

DISC1_EN = (
    "Our results do not imply that citation-presence checks are useless. They are cheap, reproducible, and effective at catching fabricated references. "
    "The problem arises when such checks are treated as a proxy for faithfulness. A fabricated citation and a real-but-irrelevant citation require different responses: the former is a retrieval or generation failure, the latter a reasoning failure about what the evidence establishes."
)
DISC1_ZH = (
    "我们的结果并不意味着「检查引用是否存在」毫无价值。这类检查成本低、可复现，且能有效发现虚构引用。"
    "问题在于，把它当作忠实性的替代指标。虚构引用与真实却不相关的引用需要不同的处置：前者是检索或生成失败，后者则是对证据能够确立什么所作出的推理失败。"
)

DISC2_EN = (
    "For authors using language models, the practical lesson is to read the cited passage before accepting a generated sentence. "
    "For reviewers, the lesson is to ask for the evidence span, not only the reference. "
    "For tool builders, the lesson is to expose uncertainty: a verifier that flags its own borderline cases is more useful than one that always returns a binary label."
)
DISC2_ZH = (
    "对于使用语言模型的作者，实际启示是在接受生成句子之前先读被引段落；对于审稿人，应要求看到证据片段，而不只是参考文献；"
    "对于工具开发者，应把不确定性展示出来：一个能标出自身边界案例的验证器，比总是给出二元标签的验证器更有用。"
)

CONCL_EN = (
    "Citation faithfulness is a property of the link between a claim and its evidence, not of the citation's presence. "
    "By making the decision rubric explicit and auditing claims rather than documents, we obtain a measure that is both interpretable and actionable. "
    "In conclusion, as language models become more capable writers, our standards for evidential grounding must become more precise, not more permissive."
)
CONCL_ZH = (
    "引用忠实性刻画的是陈述与其证据之间的联系，而不是引用是否出现。通过明确决策细则、审计单条陈述而非整篇文档，我们得到了一个既可解释又可操作的指标。"
    "总之，随着语言模型成为更有能力的写作者，我们对证据支撑的要求必须更精确，而不是更宽松。"
)

REFS = [
    "[1] Ahmed, S., & Park, J. (2024). Citation grounding in generated literature reviews. Journal of Illustrative Studies, 12(3), 45–60. (Demo reference)",
    "[2] Chen, L., & Ortiz, M. (2023). Claim-level evaluation of retrieval-augmented writing. Proceedings of the Illustrative Conference on Language Technologies, 118–132. (Demo reference)",
    "[3] Kaur, R., & Novak, T. (2025). Fluency without grounding: A field audit of generated citations. Working Paper Series, 7, 1–29. (Demo reference)",
    "[4] Tanaka, Y., & Silva, P. (2022). Evidence sufficiency beyond lexical overlap. Journal of Illustrative Studies, 10(1), 5–24. (Demo reference)",
]


def demo_blocks() -> list[dict]:
    blocks: list[dict] = [
        _b("title", DEMO_TITLE_EN, DEMO_TITLE_ZH, meta={"source": "demo"}),
        _b("heading", "Abstract", "摘要", level=1, meta={"virtual": True}),
        _b("paragraph", ABS_EN, ABS_ZH),
        _b("paragraph", ABS2_EN, ABS2_ZH),
        _b("paragraph", "Keywords: citation faithfulness; evidential grounding; academic writing; large language models", "关键词：引用忠实性；证据支撑；学术写作；大语言模型"),
        _b("heading", "1 Introduction", "1 引言", level=1),
        _b("paragraph", INTRO1_EN, INTRO1_ZH),
        _b("paragraph", INTRO2_EN, INTRO2_ZH),
        _b("paragraph", INTRO3_EN, INTRO3_ZH),
        _b("paragraph", INTRO4_EN, INTRO4_ZH),
        _b("heading", "2 Related Work", "2 相关工作", level=1),
        _b("paragraph", RELATED1_EN, RELATED1_ZH),
        _b("paragraph", RELATED2_EN, RELATED2_ZH),
        _b("heading", "3 Audit Protocol", "3 审计流程", level=1),
        _b("paragraph", METHOD1_EN, METHOD1_ZH),
        _b("paragraph", METHOD2_EN, METHOD2_ZH),
        _b("paragraph", METHOD3_EN, METHOD3_ZH),
        _b("heading", "4 Results", "4 结果", level=1),
        _b("paragraph", RESULTS1_EN, RESULTS1_ZH),
        _b("paragraph", RESULTS2_EN, RESULTS2_ZH),
        _b("paragraph", RESULTS3_EN, RESULTS3_ZH),
        _b("heading", "5 Discussion", "5 讨论", level=1),
        _b("paragraph", DISC1_EN, DISC1_ZH),
        _b("paragraph", DISC2_EN, DISC2_ZH),
        _b("heading", "6 Conclusion", "6 结论", level=1),
        _b("paragraph", CONCL_EN, CONCL_ZH),
        _b("heading", "References", "参考文献", level=1),
    ]
    for ref in REFS:
        blocks.append(_lock(ref, "reference", "参考文献"))
    # Use the source Abstract paragraph (before humanisation) as en_source.
    abs_heading = blocks[1]
    abs_heading["en_source"] = ABS_SRC
    parsers.assign_sections(blocks)
    return blocks


def seed_demo(data_dir: str) -> str:
    blocks = demo_blocks()
    glossary = [
        {"en": "citation faithfulness", "zh": "引用忠实性", "note": ""},
        {"en": "evidence span", "zh": "证据片段", "note": ""},
        {"en": "claim-level", "zh": "陈述级", "note": ""},
        {"en": "attribution", "zh": "归因", "note": ""},
        {"en": "retrieval-augmented generation", "zh": "检索增强生成", "note": "RAG"},
        {"en": "evidential grounding", "zh": "证据支撑", "note": ""},
        {"en": "partially supports", "zh": "部分支持", "note": "审计标签"},
    ]
    pid = dbm.create_paper(
        title=DEMO_TITLE_EN,
        authors="林澈 · 周予安（示例作者）",
        venue="PaperWeave 双语精修示例",
        status="polishing",
        source_format="blank",
        source_filename="",
        notes="示例偏好：克制、具体，保留作者原有的 hedging 强度；不增加原文没有的贡献声明。",
        meta={"preamble": "", "warnings": []},
        blocks=blocks,
        glossary=glossary,
        is_demo=True,
    )
    segs = dbm.get_segments(pid, include_hidden=False)
    by_seq = {s["seq"]: s for s in segs}
    # seq 1 = Abstract heading, 2 = Abstract paragraph (humanised from ABS_SRC), 8 = Intro P3 (zh humanised).
    with dbm.db() as conn:
        now = dbm.utcnow()
        for seq, side, action, prev, nxt, meta in (
            (2, "en", "humanize", ABS_SRC, ABS_EN, {"intensity": "standard", "label": "人工化重写", "model": "demo", "demo": True}),
            (8, "zh", "humanize", INTRO3_PREV_ZH, INTRO3_ZH, {"intensity": "standard", "label": "人工化重写", "model": "demo", "demo": True}),
        ):
            seg = by_seq.get(seq)
            if not seg:
                continue
            if side == "en" and seg.get("en") == seg.get("en_source"):
                conn.execute("UPDATE segments SET en_source=? WHERE id=?", (prev, seg["id"]))
            cur = conn.execute(
                "INSERT INTO revisions(paper_id, segment_id, side, action, prev, next, meta, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    pid, seg["id"], side, action, prev, nxt,
                    __import__("json").dumps(meta, ensure_ascii=False), now,
                ),
            )
    return pid
