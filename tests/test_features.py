import io

import pytest
from docx import Document

from app import config, db
from app.engine import anonymize, dois, health, pipeline, retractions
from app.engine.analyze import analyze
from app.engine.docx_io import load
from tests.test_web import signup, token, upload


def make(build) -> bytes:
    doc = Document()
    build(doc)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def paper(body: list[str], refs: list[str], extra=()) -> bytes:
    def build(doc):
        doc.add_paragraph("A test paper", style="Title")
        doc.add_heading("Introduction", 1)
        for text in body:
            doc.add_paragraph(text)
        for text in extra:
            doc.add_paragraph(text)
        doc.add_heading("References", 1)
        for text in refs:
            doc.add_paragraph(text)
    return make(build)


def titles(data):
    return {i["title"]: i for i in health.run_health(analyze(load(data)))}


def test_numbered_citation_problems():
    found = titles(paper(["As shown [2] and before [1, 5]."], ["1. A.", "2. B.", "3. C.", "4. A."]))
    assert "3, 4" in found["References never cited"]["detail"]
    assert "5" in found["Citations without a reference"]["detail"]
    assert "Citation order" in found
    assert "1 and 4" in found["Possible duplicate references"]["detail"]


def test_clean_numbered_paper_passes():
    found = titles(paper(["See [1–2] and [3]."], ["1. A.", "2. B.", "3. C."]))
    assert found["Citations and references"]["status"] == "pass"


def test_author_year_citations():
    found = titles(paper(["Known (Smith et al., 2020; Jones, 2018). Lee (2019) agrees."],
                         ["Smith A, Kim B (2020). X.", "Jones C (2018). Y.", "Patel D (2017). Z."]))
    assert "Lee 2019" in found["Citations without a reference"]["detail"]
    assert "Patel 2017" in found["References that may not be cited"]["detail"]


def test_figures_and_abbreviations():
    found = titles(paper(
        ["MRS was high. Magnetic resonance spectroscopy (MRS) was used with a quality index (QI).",
         "As Figure 2 shows, TNF rose and TNF fell; see Fig. 3."],
        [], extra=["Figure 1. First.", "Figure 2. Second."]))
    assert "1" in found["Figures not mentioned in the text"]["detail"]
    assert "3" in found["Figures mentioned but missing"]["detail"]
    assert "MRS" in found["Abbreviations used before definition"]["detail"]
    assert "QI" in found["Defined but not used again"]["detail"]
    assert "TNF" in found["Abbreviations never defined"]["detail"]


def test_retractions_reads_updated_by():
    data = paper(["[1][2][3]"], ["1. A. doi:10.1000/bad.", "2. B. https://doi.org/10.1000/fine", "3. C. No identifier."])
    records = {"10.1000/bad": {"updated-by": [{"type": "retraction"}]}, "10.1000/fine": {"updated-by": [{"type": "correction"}]}}
    result = retractions.check(analyze(load(data)), fetch=lambda dois: records)
    assert result == {"flagged": [{"number": 1, "doi": "10.1000/bad", "kind": "Retracted"}],
                      "checked": 2, "unknown": [], "without_doi": 1}
    assert retractions.check(analyze(load(data)), fetch=lambda dois: {})["unknown"] == [1, 2]


def authored() -> bytes:
    def build(doc):
        doc.core_properties.author = "Jane Secretname"
        doc.add_paragraph("A blinded study", style="Title")
        doc.add_paragraph("Jane Secretname and Omar Hidden")
        doc.add_paragraph("Department of Testing, Example University. jane@example.org")
        doc.add_heading("Abstract", 1)
        doc.add_paragraph("Short abstract.")
        doc.add_heading("Introduction", 1)
        doc.add_paragraph("As Secretname showed earlier [1].")
        doc.add_heading("Acknowledgements", 1)
        doc.add_paragraph("We thank our neighbours.")
        doc.add_heading("References", 1)
        doc.add_paragraph("1. Other A. Work.")
        doc.sections[0].header.paragraphs[0].text = "Hidden lab draft"
    return make(build)


def test_anonymized_copy():
    import zipfile
    data = authored()
    chosen = anonymize.candidates(data)
    assert [c["why"] for c in chosen] == ["Author block under the title"] * 2 + ["Acknowledgements section"] * 2
    output, result = anonymize.anonymize(data, {c["index"] for c in chosen})
    texts = [p.text for p in load(output).paragraphs]
    assert "Jane Secretname and Omar Hidden" not in texts and "We thank our neighbours." not in texts
    assert load(output).core_properties.author == ""
    everything = b"".join(zipfile.ZipFile(io.BytesIO(output)).read(n) for n in zipfile.ZipFile(io.BytesIO(output)).namelist())
    assert b"jane@example.org" not in everything and b"thumbnail" not in everything
    assert any("Secretname" in w for w in result["warnings"]) and any("Hidden" in w for w in result["warnings"])


def test_compare_ranks_journals(sample):
    records = [db.get_journal(j["slug"]) for j in db.list_journals() if j["status"] != "preset"]
    rows = pipeline.compare(sample, records)
    assert len(rows) >= 4
    assert [len(r["fixes"]) for r in rows] == sorted(len(r["fixes"]) for r in rows)


def test_pro_features_are_gated(client, sample, monkeypatch):
    url = upload(client, sample).url.path
    assert client.get(f"{url}/compare").status_code == 200
    assert client.get("/statements").status_code == 200
    signup(client)
    assert client.get(f"{url}/anonymize").status_code == 402
    assert client.post(f"{url}/retractions", data={"csrf": token(client)}).status_code == 402
    db.run("UPDATE users SET plan='pro'")
    monkeypatch.setattr(retractions, "fetch_records", lambda dois: {d: {"updated-by": [{"type": "retraction"}]} for d in dois})
    page = client.post(f"{url}/retractions", data={"csrf": token(client)})
    assert "Reference 1: Retracted" in page.text
    assert "Reference 1: Retracted" in client.post(f"{url}/format", data={"csrf": token(client)}).text
    form = client.get(f"{url}/anonymize")
    assert form.status_code == 200
    done = client.post(f"{url}/anonymize", data={"csrf": token(client)})
    assert "Your copy is ready" in done.text
    assert client.get(f"{url}/anonymized").content.startswith(b"PK")


def test_restyle_allowance_is_separate_and_capped():
    assert db.reserve_credit(1, "a", 1, "restyle")
    assert db.reserve_credit(1, "b", 1, "restyle") is None
    assert db.reserve_credit(1, "b", 1)  # formatting allowance is untouched


def test_daily_backup():
    db.backup()
    db.backup()
    assert len(list((config.DATA_DIR / "backups").glob("app-*.db"))) == 1


@pytest.mark.parametrize("sentence", [
    "Scores lay in [0, 1] as in [1,2].", "OR 2.1, 95% CI [1, 3]; see [1] and [2].", "Phase III trials of CO and NO, CO and NO [1,2]."])
def test_no_false_alarms_in_numbered_text(sentence):
    found = titles(paper([sentence], ["1. A.", "2. B."]))
    assert set(found) <= {"Citations and references"}, found


def test_no_false_alarms_for_panels_and_supplements():
    found = titles(paper(["See Figures 1A–C and 2b, and Supplementary Figure S2 [1]."], ["1. A."],
                         extra=["Figure 1. A.", "Figure 2. B.", "Figure S1. C."]))
    assert set(found) <= {"Citations and references"}, found


@pytest.mark.parametrize("sentence,refs", [
    ("As found (van der Berg et al., 2019; World Health Organization, 2020).", ["van der Berg, A. (2019). X.", "World Health Organization. (2020). Y."]),
    ("Smith's (2018) model and Smith and Lee (2019, p. 4) agree.", ["Smith, J. (2018). A.", "Smith, J., & Lee, K. (2019). B."]),
    ("Enrolled from (January 2020) onward (Smith, 2018).", ["Smith, J. (2018). A."])])
def test_no_false_alarms_in_author_year_text(sentence, refs):
    found = titles(paper([sentence], refs))
    assert set(found) <= {"Citations and references"}, found


def test_doi_suggestions_require_title_and_year_to_agree():
    entry = "Smith J. A very long study of sleep in students. Journal. 2019;4:1-9."
    item = {"DOI": "10.1000/x", "title": ["A very long study of <i>sleep</i> in students."], "issued": {"date-parts": [[2019]]}}
    assert dois.matches(entry, item)
    assert not dois.matches(entry, {**item, "issued": {"date-parts": [[2018]]}})
    assert not dois.matches(entry, {**item, "title": ["A very long study of sleep in teachers"]})
    assert not dois.matches(entry, {**item, "title": ["Sleep"]})
    assert not dois.matches(entry, {"DOI": "10.1000/x"})
