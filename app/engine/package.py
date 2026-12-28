"""Split one manuscript into the separate files a journal submission asks for.

Each Word file is made by opening a fresh copy of the manuscript and deleting what does
not belong, so styles, footnotes and tables survive. Author wording is moved, never edited.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from PIL import Image

from . import anonymize as blind
from . import pipeline
from .analyze import analyze, count_words
from .docx_io import load, paragraph_text
from .format import apply_layout, save

# "Figure 1." or "Table S2:" starts a caption; "Figure 1 shows that" is body text
CAPTION = re.compile(r"^\s*(?P<supp>supplementa(?:ry|l)\s+)?(?P<kind>figure|fig\.?|table)\s*(?P<s>S)?(?P<n>\d+)\s*(?:[.:|–—-]|$)", re.I)
SUPPLEMENT_HEADING = re.compile(r"^\s*(supplementa(ry|l)|supporting information|online resource)", re.I)
TABLE_NOTE = re.compile(r"^\s*([*†‡§¶]|notes?\b|abbreviations?\b|[a-d]\s|data (are|is) |values (are|is) )", re.I)
STATEMENTS = {"Acknowledgements", "Funding", "Author contributions", "Competing interests"}
MAX_PIXELS = 60_000_000
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
BLIP, VML_IMAGE = qn("a:blip"), "{urn:schemas-microsoft-com:vml}imagedata"
CHART = "{http://schemas.openxmlformats.org/drawingml/2006/chart}chart"


@dataclass
class Block:
    """One top-level piece of the document body: a paragraph, table or content control."""
    element: object
    text: str
    is_table: bool = False
    part: str = "main"              # title_page, main, supplement
    caption: tuple | None = None    # ("figure" | "table", number, supplementary)
    images: list = field(default_factory=list)
    heading_names: tuple = ()
    is_heading: bool = False


def _blocks(doc) -> list[Block]:
    ms = analyze(doc)
    info = {p.element: p for p in ms.paragraphs}
    out = []
    for element in doc.element.body.iterchildren():
        if element.tag == qn("w:sectPr"):
            continue
        is_table = element.tag == qn("w:tbl")
        para = info.get(element)
        text = para.text if para else " ".join(paragraph_text(p) for p in element.iter(qn("w:p")))
        block = Block(element, text.strip(), is_table)
        if para:
            block.is_heading, block.heading_names = para.is_heading, tuple(para.names)
            match = CAPTION.match(para.text)
            if match:
                kind = "table" if match["kind"].lower() == "table" else "figure"
                block.caption = (kind, int(match["n"]), bool(match["supp"] or match["s"]))
        block.images = [node for node in element.iter(BLIP, VML_IMAGE)]
        out.append(block)

    start = next((i for i, b in enumerate(out) if set(b.heading_names) & {"Abstract", "Introduction", "Keywords"}
                  or re.match(r"^\s*abstract\b", b.text, re.I)), None)
    for i, b in enumerate(out):
        if start is not None and i < start:
            b.part = "title_page"
    supplement = False
    for b in out:
        if b.is_heading and SUPPLEMENT_HEADING.match(b.text):
            supplement = True
        if supplement:
            b.part = "supplement"
    return out


def _tables(blocks: list[Block]) -> list[dict]:
    """Each data table with its caption and notes."""
    found, used = [], set()
    for i, b in enumerate(blocks):
        if not b.is_table or b.part == "title_page" or b.images:
            continue
        before = i - 1
        while before >= 0 and not blocks[before].text and not blocks[before].is_table:
            before -= 1
        after = i + 1
        while after < len(blocks) and not blocks[after].text and not blocks[after].is_table:
            after += 1
        caption = None
        for j in (before, after):
            if 0 <= j < len(blocks) and j not in used and blocks[j].caption and blocks[j].caption[0] == "table":
                caption = j
                break
        members = [i] if caption is None else [caption, i]
        used.update(members)
        note = max(members) + 1
        while note < len(blocks) and not blocks[note].is_table and TABLE_NOTE.match(blocks[note].text):
            members.append(note)
            note += 1
        supplementary = b.part == "supplement" or (caption is not None and blocks[caption].caption[2])
        found.append({"members": sorted(members), "supplementary": supplementary,
                      "number": blocks[caption].caption[1] if caption is not None else None})
    return found


def _legends(blocks: list[Block]) -> list[int]:
    return [i for i, b in enumerate(blocks) if b.caption and b.caption[0] == "figure"]


def _drop_unused_relationships(doc) -> None:
    """Deleting a picture from the body leaves its file inside the .docx unless the link goes too."""
    used = {v for node in doc.element.body.iter() for k, v in node.attrib.items() if k.startswith(REL_NS)}
    for key, rel in list(doc.part.rels.items()):
        if key not in used and rel.reltype.endswith(("/image", "/chart", "/oleObject", "/package", "/hyperlink",
                                                     "/diagramData", "/diagramDrawing")):
            del doc.part.rels[key]


def _subset(data: bytes, keep: set[int]):
    """A copy of the manuscript holding only the chosen body blocks."""
    doc = load(data)
    for i, block in enumerate(_blocks(doc)):
        if i not in keep:
            block.element.getparent().remove(block.element)
        else:
            for properties in block.element.iter(qn("w:pPr")):
                for section in properties.findall(qn("w:sectPr")):
                    properties.remove(section)
    _drop_unused_relationships(doc)
    return doc


def _layout_only(layout: dict) -> dict:
    """Line numbers and double spacing belong in the manuscript, not in tables or title pages."""
    return {k: v for k, v in layout.items() if k in ("font_name", "page_size", "margin_in")}


# ---------------------------------------------------------------- figures

def _crop_of(blip):
    fill = blip.getparent()
    rect = fill.find(qn("a:srcRect")) if fill is not None else None
    if rect is None:
        return None
    return [max(0, int(rect.get(k, 0))) / 100_000 for k in ("l", "t", "r", "b")]


def _width_inches(node) -> float | None:
    for parent in node.iterancestors(qn("wp:inline"), qn("wp:anchor")):
        extent = parent.find(qn("wp:extent"))
        if extent is not None and extent.get("cx", "").isdigit():
            return int(extent.get("cx")) / 914_400 or None
    return None


def _to_jpeg(blob: bytes, crop) -> tuple[bytes, int, int]:
    with Image.open(io.BytesIO(blob)) as image:
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("too large")
        dpi = image.info.get("dpi")
        image.load()
        if image.mode in ("RGBA", "LA", "P", "PA"):
            rgba = image.convert("RGBA")
            picture = Image.new("RGB", rgba.size, "white")
            picture.paste(rgba, mask=rgba.getchannel("A"))
        else:
            picture = image.convert("RGB")
    if crop:  # what was cropped away in Word must not come back
        left, top, right, bottom = crop
        picture = picture.crop((round(picture.width * left), round(picture.height * top),
                                round(picture.width * (1 - right)), round(picture.height * (1 - bottom))))
    buffer = io.BytesIO()
    extra = {"dpi": dpi} if dpi and dpi[0] > 1 else {}
    picture.save(buffer, "JPEG", quality=95, subsampling=0, **extra)
    return buffer.getvalue(), picture.width, picture.height


def _figures(doc, blocks: list[Block], notes: list[str]) -> list[tuple[str, bytes]]:
    """Every picture after the title page, named from the caption it sits with."""
    events = []
    for i, b in enumerate(blocks):
        if b.part == "title_page":
            continue
        events += [("image", i, node) for node in b.images]
        if b.caption and b.caption[0] == "figure":
            events.append(("caption", i, b.caption))
    if not any(e[0] == "image" for e in events):
        return []
    captions_first = events[0][0] == "caption"
    labelled, waiting, current = [], [], None
    for kind, _, value in events:
        if kind == "caption":
            label = f"Figure {'S' if value[2] else ''}{value[1]}"
            if captions_first:
                current = label
            else:
                labelled += [(label, node) for node in waiting]
                waiting = []
        elif captions_first:
            labelled.append((current, value))
        else:
            waiting.append(value)
    labelled += [(None, node) for node in waiting]

    counts, seen, files, spare = {}, {}, [], 0
    for label, _ in labelled:
        counts[label] = counts.get(label, 0) + 1
    for label, node in labelled:
        if label is None:
            spare += 1
            name = f"Unlabelled image {spare}"
        else:
            seen[label] = seen.get(label, 0) + 1
            name = label if counts[label] == 1 else f"{label}{chr(64 + min(seen[label], 26))}"
        rid = node.get(qn("r:embed")) or node.get(qn("r:id"))
        rel = doc.part.rels.get(rid) if rid else None
        if rel is None or rel.is_external:
            notes.append(f"{name} is linked, not embedded in the file. Add it yourself.")
            continue
        blob = rel.target_part.blob
        try:
            jpeg, width, height = _to_jpeg(blob, _crop_of(node) if node.tag == BLIP else None)
        except Exception:
            suffix = str(rel.target_part.partname).rsplit(".", 1)[-1].lower()
            files.append((f"{name}.{suffix}", blob))
            notes.append(f"{name} is a .{suffix} file that cannot be turned into a JPEG here. "
                         "The original is included; export it from the program that made it.")
            continue
        files.append((f"{name}.jpg", jpeg))
        inches = _width_inches(node)
        if inches and width / inches < 250:
            notes.append(f"{name} is {width} × {height} pixels, about {width / inches:.0f} dpi at its size on the page. "
                         "Journals often ask for 300 dpi, so export a larger original if you have one.")
    return files


# ---------------------------------------------------------------- reviewer response

REVIEWER = re.compile(r"^\s*((reviewer|referee)\s*#?\s*\w{0,3}|(associate |handling |academic )?editor(-in-chief)?)(\s*(comments?|report))?\s*:?\s*$", re.I)
RESPONSE = re.compile(r"^\s*((authors?['’]?\s+)?(response|reply|answer))\s*\d*(\.\d+)?\s*[:.\-–]\s*", re.I)
NUMBERED = re.compile(r"^\s*((comment|point)\s*#?\s*\d+(\.\d+)?|\d{1,2}(\.\d{1,2})?[.)])\s*[:.\-–]?\s+", re.I)


def parse_review(text: str) -> list[dict]:
    """Group pasted reviewer comments, and any responses already drafted, without losing a line."""
    groups = [{"reviewer": "", "items": []}]
    item, answering, blank = None, False, False
    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            blank = True
            continue
        if REVIEWER.match(line):
            groups.append({"reviewer": line.rstrip(": "), "items": []})
            item, answering = None, False
        elif RESPONSE.match(line):
            if item is None:
                item = {"comment": [], "response": []}
                groups[-1]["items"].append(item)
            rest = RESPONSE.sub("", line, count=1)
            item["response"] += [rest] if rest else []
            answering = True
        elif item is None or NUMBERED.match(line) or (blank and not answering and not NUMBERED.match(" ".join(item["comment"][:1]))):
            item, answering = {"comment": [line], "response": []}, False
            groups[-1]["items"].append(item)
        else:
            item["response" if answering else "comment"].append(line)
        blank = False
    return [g for g in groups if g["items"] or g["reviewer"]]


def _new_doc(font: str | None):
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name, style.font.size = font or "Times New Roman", Pt(12)
    return doc


def response_letter(text: str, title: str, journal: str, font: str | None = None) -> tuple[bytes, int]:
    doc = _new_doc(font)
    doc.add_heading("Response to reviewers", 1)
    doc.add_paragraph(f"Manuscript: {title or '[title]'}")
    doc.add_paragraph(f"Journal: {journal}")
    doc.add_paragraph("Manuscript number: [number]")
    unanswered = 0
    for group in parse_review(text):
        doc.add_heading(group["reviewer"] or "Comments", 2)
        for n, item in enumerate(group["items"], 1):
            if item["comment"]:
                doc.add_paragraph().add_run(f"Comment {n}").bold = True
                for line in item["comment"]:
                    paragraph = doc.add_paragraph()
                    paragraph.paragraph_format.left_indent = Inches(0.4)
                    paragraph.add_run(line).italic = True
            doc.add_paragraph().add_run("Response").bold = True
            if item["response"]:
                for line in item["response"]:
                    doc.add_paragraph(line)
            else:
                unanswered += 1
                doc.add_paragraph("[Your response]")
    return save(doc), unanswered


def cover_letter(title: str, journal: str, revision: bool, font: str | None = None) -> bytes:
    doc = _new_doc(font)
    kind = "revised manuscript" if revision else "manuscript"
    for line in ("[Date]", f"Dear Editor of {journal},",
                 f"Please consider our {kind}, “{title or '[title]'}”, for publication in {journal}.",
                 "[In two or three sentences: what you studied and what you found.]",
                 "[Why it suits this journal’s readers.]",
                 "This work is not under consideration elsewhere, and all authors have approved this submission.",
                 "Sincerely,", "[Corresponding author name, affiliation and email]"):
        doc.add_paragraph(line)
    return save(doc)


# ---------------------------------------------------------------- the package

def _title_page(data: bytes, blocks: list[Block], layout: dict, summary: list[str]) -> bytes | None:
    front = [i for i, b in enumerate(blocks) if b.part == "title_page"]
    if not front:
        return None
    statements, taking = [], False
    for i, b in enumerate(blocks):
        if b.is_heading:
            taking = bool(set(b.heading_names) & STATEMENTS)
        if taking and b.part != "title_page":
            statements.append(i)
    doc = _subset(data, set(front) | set(statements))
    apply_layout(doc, _layout_only(layout))
    doc.add_paragraph("")
    for line in summary:
        doc.add_paragraph(line)
    return save(doc)


def _blinded(data: bytes, blocks: list[Block], layout: dict, notes: list[str]) -> tuple[bytes | None, list[str]]:
    doc = load(data)
    ms = analyze(doc)
    index_of = {p.element: i for i, p in enumerate(ms.paragraphs)}
    chosen = {c["index"] for c in blind.candidates(data)}
    for b in blocks:
        if b.part == "title_page" and not b.is_table and b.text != ms.title and b.element in index_of:
            chosen.add(index_of[b.element])
    removed = [ms.paragraphs[i].text.strip() for i in sorted(chosen) if ms.paragraphs[i].text.strip()]
    try:
        output, report = blind.anonymize(data, chosen)
    except blind.CannotAnonymize as exc:
        notes.append(f"No blinded manuscript was made. {exc}")
        return None, []
    notes += report["warnings"]

    doc = load(output)
    current = _blocks(doc)
    # table captions stay, so the text still says where each table goes; the tables are their own file
    moved = {i for t in _tables(current) for i in t["members"] if not current[i].caption}
    for i, b in enumerate(current):
        if i in moved or b.part == "supplement" or (b.part == "title_page" and b.is_table):
            b.element.getparent().remove(b.element)
    for node in list(doc.element.body.iter(qn("w:drawing"), qn("w:pict"), qn("w:object"))):
        paragraph = next(node.iterancestors(qn("w:p")), None)
        node.getparent().remove(node)
        # do not leave a blank line where a picture was (a table cell must keep its paragraph)
        if (paragraph is not None and paragraph.getparent() is doc.element.body and not paragraph_text(paragraph).strip()
                and next(paragraph.iter(qn("w:drawing"), qn("w:pict"), qn("w:object"), qn("w:sectPr")), None) is None):
            paragraph.getparent().remove(paragraph)
    _drop_unused_relationships(doc)
    apply_layout(doc, layout)
    return save(doc), removed


def build(data: bytes, profile: dict, extra_layout: dict | None, journal: str, review_text: str = "") -> tuple[bytes, dict]:
    """Return (zip bytes, {"files": [(name, description)], "notes": [...], "removed": [...], "report": {...}})."""
    doc = load(data)
    ms = analyze(doc)
    blocks = _blocks(doc)
    layout = {**(extra_layout or {}), **profile["layout"]}
    font = layout.get("font_name")
    files: list[tuple[str, bytes, str]] = []
    notes: list[str] = []

    # the same content-checked formatting as a single formatted copy
    formatted, report = pipeline.format_document(data, profile, extra_layout)

    # supplementary items are not counted against the main article
    figure_count = len({b.caption[1] for b in blocks if b.caption and b.caption[0] == "figure"
                        and not b.caption[2] and b.part == "main"}) or (ms.figures if not _legends(blocks) else 0)
    table_count = sum(not t["supplementary"] for t in _tables(blocks))
    summary = [f"Abstract word count: {count_words(ms.abstract)}", f"Main text word count: {ms.main_words}",
               f"Figures: {figure_count}", f"Tables: {table_count}", f"References: {len(ms.references)}"]
    title_page = _title_page(data, blocks, layout, summary)
    if title_page:
        files.append(("Title page.docx", title_page, "Title, authors and statements, with word and item counts"))
    else:
        notes.append("No title page was made: there is no Abstract or Introduction heading to mark where it ends.")
    files.append(("Manuscript.docx", formatted, "Your whole manuscript in the journal’s layout"))
    blinded, removed = _blinded(data, blocks, layout, notes)
    if blinded:
        files.append(("Manuscript (blinded).docx", blinded, "No title page, author details, figures or tables"))

    tables = _tables(blocks)
    for supplementary, name in ((False, "Tables.docx"), (True, "Supplementary tables.docx")):
        keep = {i for t in tables if t["supplementary"] == supplementary for i in t["members"]}
        if keep:
            part = _subset(data, keep)
            apply_layout(part, _layout_only(layout))
            files.append((name, save(part), f"{sum(t['supplementary'] == supplementary for t in tables)} table(s) with captions and notes"))
    legends = _legends(blocks)
    if legends:
        part = _subset(data, set(legends))
        apply_layout(part, _layout_only(layout))
        for paragraph in part.paragraphs:
            paragraph.paragraph_format.space_after = Pt(12)
        files.append(("Figure legends.docx", save(part), f"{len(legends)} legend(s)"))
    supplement = {i for i, b in enumerate(blocks) if b.part == "supplement"}
    if supplement:
        part = _subset(data, supplement)
        apply_layout(part, _layout_only(layout))
        files.append(("Supplementary material.docx", save(part), "Everything under your supplementary heading"))

    for name, blob in _figures(doc, blocks, notes):
        files.append((f"Figures/{name}", blob, "Figure"))
    body = doc.element.body
    if next(body.iter(CHART), None) is not None:
        notes.append("This file has charts drawn in Word. They are not exported as images. Save each as a picture from Word.")
    if next(body.iter(qn("w:txbxContent")), None) is not None:
        notes.append("This file has text boxes. Labels typed over a picture in Word are not part of the JPEG, so check each figure.")

    if review_text.strip():
        letter, unanswered = response_letter(review_text, ms.title, journal, font)
        files.append(("Response to reviewers.docx", letter, "Each comment with space for your response"))
        if unanswered:
            notes.append(f"{unanswered} reviewer comment(s) still need your response.")
        notes.append("Check that comments were split correctly. Journals may also ask for a copy with your changes tracked, which you make in Word.")
    files.append(("Cover letter (to complete).docx", cover_letter(ms.title, journal, bool(review_text.strip()), font),
                  "A short template. Fill in the bracketed parts"))

    listing = [(name, about) for name, _, about in files]
    checklist = _new_doc(font)
    checklist.add_heading("Before you submit", 1)
    checklist.add_paragraph(f"Journal: {journal}. Open every file and compare it with the journal’s instructions.")
    checklist.add_heading("Files", 2)
    for name, about in listing:
        checklist.add_paragraph(f"{name}: {about}")
    for heading, lines in (("To check", notes), ("Removed from the blinded manuscript", removed)):
        if lines:
            checklist.add_heading(heading, 2)
            for line in lines:
                checklist.add_paragraph(line, style="List Bullet")
    checklist.add_heading("Not included", 2)
    checklist.add_paragraph("Copyright or licence forms, ethics approval documents, reporting checklists and graphical abstracts. "
                            "Get these from the journal or your institution if it asks for them.")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, blob, _ in files:
            archive.writestr(name, blob)
        archive.writestr("Checklist.docx", save(checklist))
    listing.append(("Checklist.docx", "What is in the package and what to check"))
    return buffer.getvalue(), {"files": listing, "notes": notes, "removed": removed, "report": report}
