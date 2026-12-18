"""Native WordprocessingML change tracking for the DOCX exporter."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from difflib import SequenceMatcher
from itertools import count
import re

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.run import Run


def pairs(baseline, current):
    """Keep stable block IDs even when insertions have shifted sequence numbers."""
    if baseline is None:
        for block in current:
            yield block, block
        return
    old = [s["id"] for s in baseline]
    new = [s["id"] for s in current]
    for op, i, j, k, l in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "equal":
            yield from zip(baseline[i:j], current[k:l])
        else:
            for block in baseline[i:j]:
                yield block, {}
            for block in current[k:l]:
                yield {}, block


def _changes(before, after):
    pattern = r"[A-Za-zÀ-ÖØ-öø-ÿ0-9_]+|\s+|."
    a, b = (re.findall(pattern, text) for text in (before, after))
    # Bound pathological repeated-token comparisons on large pasted blocks.
    if len(a) * len(b) > 8_000_000:
        yield "del", before
        yield "ins", after
        return
    for tag, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            yield "", "".join(a[i:j])
        else:
            if i < j:
                yield "del", "".join(a[i:j])
            if k < l:
                yield "ins", "".join(b[k:l])


class Writer:
    def __init__(self, document):
        self.ids = count(1)
        self.date = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        settings = document.settings.element
        if settings.find(qn("w:trackRevisions")) is None:
            settings.insert_element_before(OxmlElement("w:trackRevisions"), "w:defaultTabStop",
                                           "w:characterSpacingControl", "w:compat")

    def mark(self, tag):
        change = OxmlElement("w:" + tag)
        change.set(qn("w:id"), str(next(self.ids)))
        change.set(qn("w:author"), "PaperWeave")
        change.set(qn("w:date"), self.date)
        return change

    def row(self, row, tag):
        row._tr.get_or_add_trPr().append(self.mark(tag))

    def write(self, run, before, after, paragraph=True):
        """Replace one styled run, keeping whitespace, tabs, newlines and fonts."""
        if before == after:
            return
        p = run._r.getparent()
        if paragraph and (not before or not after):
            props = p.get_or_add_pPr()
            rpr = OxmlElement("w:rPr")
            rpr.append(self.mark("ins" if after else "del"))
            props.insert_element_before(rpr, "w:sectPr", "w:pPrChange")
        for tag, text in _changes(before, after):
            if not text:
                continue
            node = OxmlElement("w:r")
            if run._r.rPr is not None:
                node.append(deepcopy(run._r.rPr))
            Run(node, run._parent).text = text
            if tag == "del":
                for item in node.iter(qn("w:t")):
                    item.tag = qn("w:delText")
            if tag:
                change = self.mark(tag)
                change.append(node)
                node = change
            run._r.addprevious(node)
        p.remove(run._r)
