"""Proof that formatting did not alter what the author wrote."""
from __future__ import annotations

import hashlib

from docx.oxml.ns import qn

_TEXT_TAGS = ("w:t", "w:delText", "w:instrText", "m:t")
_MARKERS = ("w:sym", "w:drawing", "w:pict", "w:object", "w:footnoteReference", "w:endnoteReference",
            "w:tab", "w:br", "w:noBreakHyphen", "w:vertAlign", "w:i", "w:b", "w:u", "w:tbl", "w:tr", "w:tc")


def fingerprint(doc, skip: set | None = None) -> list[str]:
    """Ordered list of everything meaningful in the body, footnotes and endnotes."""
    skip = skip or set()
    text_tags = {qn(t) for t in _TEXT_TAGS}
    marker_tags = {qn(t) for t in _MARKERS}
    out: list[str] = []

    def walk(root):
        for node in root.iter():
            if skip and (node in skip or any(a in skip for a in node.iterancestors(qn("w:p")))):
                continue
            if node.tag in text_tags:
                out.append("t:" + (node.text or ""))
            elif node.tag in marker_tags:
                parent = node.getparent()
                if node.tag == qn("w:tab") and parent.tag == qn("w:tabs"):
                    continue
                # paragraph-mark formatting is layout, not content
                if parent.tag == qn("w:rPr") and parent.getparent().tag != qn("w:r"):
                    continue
                extra = "".join(f"{k}={v};" for k, v in sorted(node.attrib.items()) if node.tag in (qn("w:sym"), qn("w:vertAlign")))
                out.append(f"m:{node.tag.split('}')[1]}:{extra}")

    walk(doc.element.body)
    for rel in doc.part.rels.values():
        if rel.reltype.endswith(("/footnotes", "/endnotes")) and not rel.is_external:
            from lxml import etree
            walk(etree.fromstring(rel.target_part.blob, etree.XMLParser(resolve_entities=False, no_network=True)))
    return out


def digest(items: list[str]) -> str:
    return hashlib.sha256("\x1f".join(items).encode()).hexdigest()
