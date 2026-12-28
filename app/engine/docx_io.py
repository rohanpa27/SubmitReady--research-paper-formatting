"""Safe loading and text reading of .docx files."""
from __future__ import annotations

import io
import zipfile

from docx import Document
from docx.oxml.ns import qn

MAX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_PARTS = 3000


class BadDocument(ValueError):
    """The upload is not a Word document we can safely work with."""


def _wrong_type(data: bytes) -> str:
    save_as = " In Word choose File → Save As → Word Document (.docx)."
    head = data[:4096].lstrip()
    if head.startswith(b"%PDF"):
        return "This is a PDF. Upload the Word file you made it from. If you only have the PDF, open it in Word, check the result, and save it as .docx."
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        return "This is an older .doc file, or a password-protected one." + save_as
    if head.startswith(b"{\\rtf"):
        return "This is a Rich Text (.rtf) file." + save_as
    if b"\\documentclass" in data[:4096]:
        return "This is LaTeX source. Save it with a name ending in .tex and upload it again to have it checked."
    return "This is not a .docx file." + save_as


def load(data: bytes):
    if not data.startswith(b"PK"):
        raise BadDocument(_wrong_type(data))
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_PARTS or sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
                raise BadDocument("This file is unusually large when unpacked and cannot be processed.")
        return Document(io.BytesIO(data))
    except BadDocument:
        raise
    except Exception as exc:  # corrupt zip, missing parts, malformed XML
        raise BadDocument("We could not open this file. It may be damaged or password-protected.") from exc


def paragraph_text(p) -> str:
    """Visible text of a w:p element, including hyperlinks and tracked insertions."""
    parts = []
    box = qn("w:txbxContent")
    for node in p.iter(qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:noBreakHyphen")):
        # a text box anchored here is not part of this paragraph's wording
        if any(a.tag == box for a in _between(node, p)):
            continue
        if node.tag == qn("w:t"):
            parts.append(node.text or "")
        elif node.tag == qn("w:noBreakHyphen"):
            parts.append("-")
        else:
            # w:tab inside w:pPr/w:tabs is a tab stop definition, not a character
            if node.getparent().tag == qn("w:r"):
                parts.append(" ")
    return "".join(parts)


def _between(node, ancestor):
    for parent in node.iterancestors():
        if parent is ancestor:
            return
        yield parent


def body_paragraphs(doc) -> list[tuple[object, bool]]:
    """All paragraphs in reading order as (element, is_inside_table)."""
    result = []
    for p in doc.element.body.iter(qn("w:p")):
        if any(a.tag == qn("w:txbxContent") for a in p.iterancestors()):
            continue  # figure labels and the like; they are not running text
        in_table = any(a.tag == qn("w:tbl") for a in p.iterancestors())
        result.append((p, in_table))
    return result
