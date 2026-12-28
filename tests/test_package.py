import io
import zipfile

from docx import Document
from docx.shared import Inches
from PIL import Image

from app.engine import package
from app.engine.docx_io import load, paragraph_text

from test_web import format_job, signup, token, upload

LAYOUT = {"line_spacing": 2.0, "line_numbers": "continuous"}
PROFILE = {"name": "Journal of Tests", "layout": {}, "limits": {}, "required_sections": [], "reference_style": None}


def picture(colour, mode="RGBA"):
    buffer = io.BytesIO()
    Image.new(mode, (600, 300), colour).save(buffer, "PNG")
    buffer.seek(0)
    return buffer


def manuscript():
    doc = Document()
    doc.add_paragraph("A study of invented things", style="Title")
    doc.add_paragraph("Ada Lovelace, Alan Turing")
    doc.add_paragraph("Department of Examples, Invented University. ada@example.org")
    doc.add_heading("Abstract", 1)
    doc.add_paragraph("We invented a thing.")
    doc.add_heading("Introduction", 1)
    doc.add_paragraph("Table 1 shows the scores and Figure 1 shows the design.")
    doc.add_paragraph("Table 1. Scores.")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "main-cell"
    doc.add_paragraph("Note: invented values.")
    doc.add_picture(picture((10, 20, 30, 255)), width=Inches(5))
    doc.add_picture(picture((200, 20, 30, 0)), width=Inches(1))
    doc.add_paragraph("Figure 1. Design of the study.")
    doc.add_heading("Funding", 1)
    doc.add_paragraph("Funded by nobody.")
    doc.add_heading("References", 1)
    doc.add_paragraph("1. Doe J. A thing. 2020.")
    doc.add_heading("Supplementary material", 1)
    doc.add_paragraph("Table S1. Extra scores.")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "extra-cell"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def text_of(blob):
    return "\n".join(paragraph_text(p) for p in load(blob).element.body.iter() if p.tag.endswith("}p"))


def build(review=""):
    output, result = package.build(manuscript(), PROFILE, LAYOUT, "Journal of Tests", review)
    archive = zipfile.ZipFile(io.BytesIO(output))
    return {n: archive.read(n) for n in archive.namelist()}, result


def test_each_file_holds_its_own_part():
    files, result = build()
    assert set(files) == {"Title page.docx", "Manuscript.docx", "Manuscript (blinded).docx", "Tables.docx",
                          "Supplementary tables.docx", "Supplementary material.docx", "Figure legends.docx",
                          "Figures/Figure 1A.jpg", "Figures/Figure 1B.jpg", "Cover letter (to complete).docx", "Checklist.docx"}
    front = text_of(files["Title page.docx"])
    assert "Ada Lovelace" in front and "Funded by nobody." in front and "We invented" not in front
    assert "Tables: 1" in front and "Figures: 1" in front
    tables = text_of(files["Tables.docx"])
    assert "main-cell" in tables and "Table 1. Scores." in tables and "Note: invented values." in tables
    assert "extra-cell" not in tables and "Table 1 shows" not in tables
    assert "extra-cell" in text_of(files["Supplementary tables.docx"])
    assert text_of(files["Figure legends.docx"]).strip() == "Figure 1. Design of the study."


def test_blinded_copy_has_no_authors_figures_or_tables_anywhere_inside():
    files, result = build()
    blinded = files["Manuscript (blinded).docx"]
    text = text_of(blinded)
    for gone in ("Ada", "Turing", "ada@", "Funded by nobody", "main-cell", "extra-cell"):
        assert gone not in text
    assert "A study of invented things" in text and "Table 1 shows the scores" in text and "Table 1. Scores." in text
    assert not [n for n in zipfile.ZipFile(io.BytesIO(blinded)).namelist() if n.startswith("word/media/")]
    assert any("Ada Lovelace" in line for line in result["removed"])


def test_figures_are_jpeg_with_white_behind_transparency_and_low_resolution_is_flagged():
    files, result = build()
    first = Image.open(io.BytesIO(files["Figures/Figure 1A.jpg"]))
    second = Image.open(io.BytesIO(files["Figures/Figure 1B.jpg"]))
    assert first.format == "JPEG" and min(second.getpixel((5, 5))) > 250
    assert any("Figure 1A" in n and "dpi" in n for n in result["notes"])


def test_cropped_parts_stay_cropped():
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    doc = load(manuscript())
    blip = next(doc.element.body.iter(qn("a:blip")))
    rect = OxmlElement("a:srcRect")
    rect.set("r", "50000")
    blip.addnext(rect)
    out = io.BytesIO()
    doc.save(out)
    output, _ = package.build(out.getvalue(), PROFILE, LAYOUT, "J")
    archive = zipfile.ZipFile(io.BytesIO(output))
    assert Image.open(io.BytesIO(archive.read("Figures/Figure 1A.jpg"))).size == (300, 300)


def test_response_letter_keeps_every_line_and_writes_no_answers():
    review = """Reviewer 1
1. The sample is small.
Please justify it.
Response: We agree and added a power calculation.
2. Figure 1 is unclear.

Reviewer 2:
The title overstates the findings.

A second unnumbered point."""
    files, result = build(review)
    text = text_of(files["Response to reviewers.docx"])
    for line in ("The sample is small.", "Please justify it.", "We agree and added a power calculation.",
                 "Figure 1 is unclear.", "The title overstates the findings.", "A second unnumbered point."):
        assert line in text
    assert text.count("[Your response]") == 3
    assert any("3 reviewer comment" in n for n in result["notes"])


def test_package_route_is_pro_only_and_uses_one_download(client, sample):
    from app import db
    signup(client)
    job = upload(client, sample).url.path
    assert client.get(f"{job}/package").status_code == 402
    db.run("UPDATE users SET plan='pro'")
    page = client.post(f"{job}/package", data={"csrf": token(client), "extras": "1", "review": "Reviewer 1\n1. Shorten."})
    assert page.status_code == 200 and "Response to reviewers.docx" in page.text
    archive = zipfile.ZipFile(io.BytesIO(client.get(f"{job}/package.zip").content))
    assert "Figures/Figure 1.jpg" in archive.namelist()
    client.post(f"{job}/package", data={"csrf": token(client)})
    assert db.one("SELECT COUNT(*) FROM usage WHERE kind='format'")[0] == 1
    assert client.get(f"{job}/download").status_code == 200


def test_every_word_file_is_times_11_black_double_spaced():
    from docx.oxml.ns import qn
    files, _ = build("Reviewer 1\n1. Shorten it.")
    for name, blob in files.items():
        if not name.endswith(".docx"):
            continue
        doc = load(blob)
        for run in doc.element.body.iter(qn("w:r")):
            rpr = run.rPr
            assert rpr.rFonts.get(qn("w:ascii")) == "Times New Roman", name
            assert rpr.sz.get(qn("w:val")) == "22" and rpr.color.get(qn("w:val")) == "000000", name
        for paragraph in doc.element.body.iter(qn("w:p")):
            if paragraph_text(paragraph).strip():
                assert paragraph.pPr.spacing.get(qn("w:line")) == "480", name
        styles = doc.styles.element
        assert all(c.get(qn("w:val")) == "000000" and c.get(qn("w:themeColor")) is None for c in styles.iter(qn("w:color"))), name
        assert next(styles.iter(qn("w:pBdr"), qn("w:shd")), None) is None, name
        if name not in ("Title page.docx", "Manuscript.docx"):  # these two keep the uploader's own file details
            assert "python-docx" not in f"{doc.core_properties.author}{doc.core_properties.comments}", name
