"""Word features that real manuscripts contain and naive tools break."""
import io

import pytest
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt

from app import db
from app.engine import integrity, pipeline
from app.engine.docx_io import load

W = nsdecls("w")


def build(mutate) -> bytes:
    doc = Document()
    doc.add_paragraph("Hard document", style="Title")
    doc.add_heading("Introduction", 1)
    doc.add_paragraph("Ordinary text.")
    mutate(doc)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def add_xml(doc, xml):
    doc.element.body.insert(len(doc.element.body) - 1, parse_xml(xml))


def content_control(doc):
    add_xml(doc, f'<w:sdt {W}><w:sdtContent><w:p><w:r><w:t>Inside a content control</w:t></w:r></w:p></w:sdtContent></w:sdt>')


def text_box(doc):
    add_xml(doc, f'<w:p {W} xmlns:v="urn:schemas-microsoft-com:vml"><w:r><w:pict><v:shape><v:textbox><w:txbxContent>'
                 '<w:p><w:r><w:t>Words in a box</w:t></w:r></w:p></w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>')


def nested_table(doc):
    outer = doc.add_table(rows=1, cols=1)
    outer.cell(0, 0).add_table(rows=1, cols=1).cell(0, 0).text = "deep"


def fields_and_revisions(doc):
    add_xml(doc, f'<w:p {W}><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> ADDIN ZOTERO_ITEM </w:instrText></w:r>'
                 '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>[1]</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
                 '<w:ins w:id="1" w:author="A"><w:r><w:t>added</w:t></w:r></w:ins>'
                 '<w:del w:id="2" w:author="A"><w:r><w:delText>removed</w:delText></w:r></w:del></w:p>')


def no_normal_style(doc):
    styles = doc.styles.element
    for style in styles.findall(qn("w:style")):
        if style.get(qn("w:styleId")) == "Normal":
            styles.remove(style)


def landscape_section(doc):
    section = doc.add_section()
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = Pt(792), Pt(612)
    doc.add_paragraph("A wide table would go here.")


def right_to_left_and_emoji(doc):
    doc.add_paragraph("שלום — 中文 — 𝛼β — 🧪")


CASES = [content_control, text_box, nested_table, fields_and_revisions, no_normal_style, landscape_section, right_to_left_and_emoji]


@pytest.mark.parametrize("case", CASES, ids=lambda f: f.__name__)
def test_formats_without_losing_anything(case):
    data = build(case)
    for slug in ("standard-review-manuscript", "apa-7-manuscript"):
        output, report = pipeline.format_document(data, db.get_journal(slug)["profile"], pipeline.COMMON_LAYOUT)
        assert integrity.fingerprint(load(data)) == integrity.fingerprint(load(output))


def test_landscape_pages_stay_landscape():
    output, _ = pipeline.format_document(build(landscape_section), db.get_journal("apa-7-manuscript")["profile"])
    wide = load(output).sections[1]
    assert wide.page_width > wide.page_height


def test_text_box_words_are_not_counted_in_the_main_text():
    from app.engine.analyze import analyze
    assert analyze(load(build(text_box))).main_words == analyze(load(build(lambda d: None))).main_words
