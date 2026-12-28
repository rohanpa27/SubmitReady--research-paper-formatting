import pytest

from app.engine import fetch, pipeline, references
from app.engine.extract import build_profile, extract_profile
from app import db

GUIDE = """Author guidelines. Manuscripts must be double-spaced and include continuous line numbers.
Use Times New Roman 12 point font. The abstract should not exceed 250 words.
Provide 3 to 6 keywords. No more than 40 references. References follow Vancouver style.
A data availability statement is required. Please do not use page numbers.""" * 1


def test_pattern_extraction_reads_and_quotes_rules():
    profile = extract_profile(GUIDE, "https://example.org/g", "Example Journal")
    assert profile["layout"]["line_spacing"] == 2.0
    assert profile["layout"]["line_numbers"] == "continuous"
    assert profile["layout"]["font_name"] == "Times New Roman"
    assert profile["limits"] == {"abstract_words": 250, "keywords_min": 3, "keywords_max": 6, "references_max": 40}
    assert profile["reference_style"] == "vancouver"
    assert profile["required_sections"] == ["Data availability"]
    assert "page_numbers" not in profile["layout"]
    for evidence in profile["evidence"].values():
        assert evidence["quote"] in GUIDE


def test_invented_or_unsupported_rules_are_discarded():
    rules = [
        {"field": "abstract_words", "value": "300", "quote": "The abstract should not exceed 300 words."},  # not in text
        {"field": "abstract_words", "value": "300", "quote": "The abstract should not exceed 250 words."},  # wrong number
        {"field": "main_words", "value": "25", "quote": "The abstract should not exceed 250 words."},  # part of a number
        {"field": "line_numbers", "value": "continuous", "quote": "Use Times New Roman 12 point font."},  # unrelated
        {"field": "title_words", "value": "20", "quote": ""},
    ]
    profile = build_profile(rules, GUIDE, "")
    assert profile["limits"] == {} and profile["layout"] == {}
    assert "5 suggested rule(s) were discarded" in profile["notes"][0]


def test_ai_reply_goes_through_the_same_filter(monkeypatch):
    from app.engine import extract, llm
    monkeypatch.setattr(extract.config, "ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm, "ask_json", lambda *a: {"journal_name": "J", "publisher": "P", "rules": [
        {"field": "abstract_words", "value": "250", "quote": "The abstract should not exceed 250 words."},
        {"field": "references_max", "value": "99", "quote": "References are limited to 99."}]})
    profile = extract_profile(GUIDE)
    assert profile["name"] == "J" and profile["limits"] == {"abstract_words": 250}


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.org", "http://127.0.0.1/", "http://localhost/", "http://10.0.0.5/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "https://user@example.org/", "https://example.org:8443/"])
def test_internal_and_odd_addresses_are_refused(url):
    with pytest.raises(fetch.FetchError):
        fetch.check_url(url)


ENTRY = "1. Doe JA, Roe B. A made-up study of sleep. Journal of Examples. 2020;12(3):45-52. doi:10.1000/xyz123"
PARSED = {"index": 0, "is_journal_article": True,
          "authors": [{"family": "Doe", "given": "JA"}, {"family": "Roe", "given": "B"}],
          "title": "A made-up study of sleep", "journal": "Journal of Examples", "year": "2020",
          "volume": "12", "issue": "3", "pages": "45-52", "doi": "10.1000/xyz123"}


def test_reference_restyle_preserves_every_detail():
    assert references.verify(ENTRY, PARSED, "apa") == (
        "Doe, J. A., & Roe, B. (2020). A made-up study of sleep. Journal of Examples, 12(3), 45–52. https://doi.org/10.1000/xyz123")
    assert "Doe, J. A. & Roe, B. A made-up" in references.verify(ENTRY, PARSED, "nature")


@pytest.mark.parametrize("change", [
    {"year": "2021"}, {"journal": "Journal of Better Examples"}, {"issue": ""}, {"is_journal_article": False},
    {"authors": [{"family": "Doe", "given": "JA"}]}, {"title": "A made-up study"}])
def test_reference_restyle_refuses_invented_or_lost_details(change):
    assert references.verify(ENTRY, {**PARSED, **change}, "apa") is None


def test_restyle_runs_end_to_end_and_leaves_unsafe_entries(sample):
    profile = db.get_journal("plos-one")["profile"]
    output, report = pipeline.format_document(sample, profile, restyle_references=True, parser=lambda entries: [PARSED])
    first, second = report["references"]
    assert first["after"].startswith("1. Doe JA, Roe B. A made-up study of sleep.")
    assert second["after"] is None
    from app.engine.docx_io import load
    texts = [p.text for p in load(output).paragraphs]
    assert first["after"] in texts and second["before"] in texts


def test_no_restyle_when_in_text_citations_would_break(sample):
    profile = db.get_journal("apa-7-manuscript")["profile"]  # author-date, but the sample cites [1]
    _, report = pipeline.format_document(sample, profile, restyle_references=True, parser=lambda e: [PARSED])
    assert report["references"] == [] and "not restyled" in report["changes"][-1]


def test_entry_with_meaningful_italics_is_left_alone(sample):
    import io
    from app.engine.analyze import analyze
    from app.engine.docx_io import load
    doc = load(sample)
    paragraph = next(p for p in doc.paragraphs if p.text == ENTRY)
    paragraph.runs[0].text = "1. Doe JA, Roe B. A "
    paragraph.add_run("made-up").italic = True
    paragraph.add_run(ENTRY.split("made-up", 1)[1])
    report, changed = references.restyle(analyze(doc), "vancouver", lambda e: [PARSED])
    assert report[0]["after"] is None and not changed
