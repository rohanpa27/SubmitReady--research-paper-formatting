import io
import json

import pytest
from docx import Document
from docx.oxml.ns import qn

from app import db
from app.engine import integrity, pipeline
from app.engine.analyze import analyze
from app.engine.docx_io import BadDocument, load


def profile(slug):
    return db.get_journal(slug)["profile"]


def by_title(report):
    return {i["title"]: i for i in report["items"]}


def test_analysis_finds_the_parts(sample):
    ms = analyze(load(sample))
    assert ms.title.startswith("Sleep duration")
    assert ms.running_title == "Sleep and memory"
    assert ms.keywords == ["sleep", "memory", "students", "recall"]
    assert ms.abstract.startswith("Background:") and ms.abstract_labels == 2
    assert len(ms.references) == 2
    assert (ms.figures, ms.tables) == (1, 1)
    assert {"Abstract", "Introduction", "Methods", "Results", "Discussion", "Funding", "References"} <= ms.sections
    assert ms.methods_words == 150
    assert 450 < ms.main_words < 650


def test_every_seed_profile_runs(sample):
    for row in db.list_journals():
        output, report = pipeline.format_document(sample, profile(row["slug"]), pipeline.COMMON_LAYOUT)
        assert load(output)


def test_layout_is_applied_and_content_is_identical(sample):
    output, report = pipeline.format_document(sample, profile("standard-review-manuscript"))
    before, after = load(sample), load(output)
    assert integrity.fingerprint(before) == integrity.fingerprint(after)
    assert [p.text for p in before.paragraphs] == [p.text for p in after.paragraphs]
    section = after.sections[0]
    assert round(section.left_margin.inches, 2) == 1.0
    assert section._sectPr.find(qn("w:lnNumType")) is not None
    assert after.styles["Normal"].font.name == "Times New Roman"
    body = next(p for p in after.paragraphs if p.text.startswith("Prior work"))
    assert body.runs[0].font.size.pt == 11 and body.paragraph_format.line_spacing == 2.0
    assert any("asks for 12 pt" in c for c in report["changes"])
    symbol = next(r for p in after.paragraphs for r in p.runs if r.text == "symbol-font text")
    assert symbol.font.name == "Symbol"
    assert any(f.get(qn("w:instr")) == "PAGE" for f in section.footer._element.iter(qn("w:fldSimple")))


def test_formatting_twice_does_not_duplicate_page_numbers(sample):
    once, _ = pipeline.format_document(sample, profile("standard-review-manuscript"))
    twice, report = pipeline.format_document(once, profile("standard-review-manuscript"))
    footer = load(twice).sections[0].footer._element
    assert len(list(footer.iter(qn("w:fldSimple")))) == 1
    assert "Page numbers were already present." in report["changes"]


def test_integrity_catches_a_changed_word(sample, monkeypatch):
    def vandal(doc, layout):
        doc.paragraphs[5].runs[0].text = "changed"
        return []
    monkeypatch.setattr(pipeline, "apply_layout", vandal)
    with pytest.raises(pipeline.IntegrityError):
        pipeline.format_document(sample, profile("standard-review-manuscript"))


def test_limits_are_reported(sample):
    tight = json.loads(json.dumps(profile("plos-one")))
    tight["limits"] = {"abstract_words": 50, "keywords_max": 3, "references_max": 5, "title_chars": 20}
    tight["required_sections"] = ["Data availability", "Funding"]
    items = by_title(pipeline.check(sample, tight))
    assert items["Abstract length"]["status"] == "fix"
    assert items["Keywords"]["status"] == "fix"
    assert items["Number of references"]["status"] == "pass"
    assert items["Title length"]["status"] == "fix"
    assert items["Section: Data availability"]["status"] == "fix"
    assert items["Section: Funding"]["status"] == "pass"


def test_rejects_things_that_are_not_word_files():
    for junk in (b"%PDF-1.7", b"PK\x03\x04garbage"):
        with pytest.raises(BadDocument):
            load(junk)


def test_empty_document_does_not_crash():
    buffer = io.BytesIO()
    Document().save(buffer)
    for row in db.list_journals():
        pipeline.format_document(buffer.getvalue(), profile(row["slug"]), pipeline.COMMON_LAYOUT)


@pytest.mark.parametrize("data,words", [(b"%PDF-1.7", "PDF"), (b"\xd0\xcf\x11\xe0x", ".doc file"), (b"{\\rtf1", "Rich Text"),
                                        (b"% x\n\\documentclass{article}", "LaTeX"), (b"hello", "not a .docx")])
def test_wrong_file_types_are_explained(data, words):
    with pytest.raises(BadDocument, match=words):
        load(data)
