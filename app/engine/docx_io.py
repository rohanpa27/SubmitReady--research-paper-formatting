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


def load(data: bytes):
    if not data.startswith(b"PK"):
        raise BadDocument("This is not a .docx file. In Word choose File → Save As → Word Document (.docx).")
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
    for node in p.iter(qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:noBreakHyphen")):
        if node.tag == qn("w:t"):
            parts.append(node.text or "")
        elif node.tag == qn("w:noBreakHyphen"):
            parts.append("-")
        else:
            # w:tab inside w:pPr/w:tabs is a tab stop definition, not a character
            if node.getparent().tag == qn("w:r"):
                parts.append(" ")
    return "".join(parts)


def body_paragraphs(doc) -> list[tuple[object, bool]]:
    """All paragraphs in reading order as (element, is_inside_table)."""
    result = []
    for p in doc.element.body.iter(qn("w:p")):
        in_table = any(a.tag == qn("w:tbl") for a in p.iterancestors())
        result.append((p, in_table))
    return result
