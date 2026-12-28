"""Apply a journal's layout rules to a manuscript. Never edits wording."""
from __future__ import annotations

import io

from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt

from .analyze import analyze
from .docx_io import load

SYMBOL_FONTS = ("symbol", "wingdings", "webdings", "mt extra", "courier", "consolas")
PAGE_SIZES = {"a4": (Mm(210), Mm(297)), "letter": (Inches(8.5), Inches(11))}

# schema order of sectPr children that follow the elements we insert
_AFTER_LNNUM = ("w:pgNumType", "w:cols", "w:formProt", "w:vAlign", "w:noEndnote", "w:titlePg",
                "w:textDirection", "w:bidi", "w:rtlGutter", "w:docGrid", "w:printerSettings", "w:sectPrChange")


def _set_font(rpr, name: str) -> None:
    fonts = rpr.get_or_add_rFonts()
    current = (fonts.get(qn("w:ascii")) or "").lower()
    if current.startswith(SYMBOL_FONTS):
        return
    for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme"):
        fonts.attrib.pop(qn(attr), None)
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        fonts.set(qn(attr), name)


def _normal(doc):
    try:
        return doc.styles["Normal"]
    except KeyError:
        return doc.styles.add_style("Normal", WD_STYLE_TYPE.PARAGRAPH)


def _apply_fonts(doc, paragraphs, font, size) -> None:
    for style in doc.styles:
        if style.type != WD_STYLE_TYPE.PARAGRAPH and style.type != WD_STYLE_TYPE.CHARACTER:
            continue
        rpr = style.element.rPr
        if font and (rpr is not None and rpr.rFonts is not None or style.name == "Normal"):
            _set_font(style.element.get_or_add_rPr(), font)
    if size:
        _normal(doc).font.size = Pt(size)
    if font:
        for run in doc.element.body.iter(qn("w:r")):
            _set_font(run.get_or_add_rPr(), font)
    if size:
        for para in paragraphs:
            if para.in_table or para.is_heading or "Title" in para.names:
                continue
            for run in para.element.iter(qn("w:r")):
                rpr = run.get_or_add_rPr()
                rpr.sz_val = Pt(size)


def _apply_spacing(doc, paragraphs, spacing) -> None:
    _normal(doc).paragraph_format.line_spacing = spacing
    for para in paragraphs:
        if para.in_table:
            continue
        ppr = para.element.get_or_add_pPr()
        # leave fixed-height paragraphs that only hold an image alone
        if not para.text.strip():
            continue
        node = ppr.get_or_add_spacing()
        node.set(qn("w:line"), str(int(240 * spacing)))
        node.set(qn("w:lineRule"), "auto")


def _line_numbers(sectPr, mode: str) -> None:
    for old in sectPr.findall(qn("w:lnNumType")):
        sectPr.remove(old)
    node = OxmlElement("w:lnNumType")
    node.set(qn("w:countBy"), "1")
    node.set(qn("w:restart"), "continuous" if mode == "continuous" else "newPage")
    follower = next((c for c in sectPr if c.tag in {qn(t) for t in _AFTER_LNNUM}), None)
    if follower is not None:
        follower.addprevious(node)
    else:
        sectPr.append(node)


def _has_page_field(container) -> bool:
    element = container._element
    text = " ".join(t.text or "" for t in element.iter(qn("w:instrText")))
    text += " ".join(f.get(qn("w:instr"), "") for f in element.iter(qn("w:fldSimple")))
    return "PAGE" in text.split()


def _add_page_numbers(doc) -> bool:
    sections = doc.sections
    if any(_has_page_field(part) for s in sections for part in (s.header, s.footer)
           if not part.is_linked_to_previous):
        return False
    footers = [sections[0].footer]
    footers += [s.footer for s in list(sections)[1:] if not s.footer.is_linked_to_previous]
    if sections[0].different_first_page_header_footer:
        footers.append(sections[0].first_page_footer)
    for footer in footers:
        footer.is_linked_to_previous = False
        paragraph = footer.add_paragraph()
        paragraph.alignment = 1
        properties = paragraph._p.get_or_add_pPr()
        properties.find(qn("w:jc")).addprevious(OxmlElement("w:suppressLineNumbers"))
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), "PAGE")
        run = OxmlElement("w:r")
        text = OxmlElement("w:t")
        text.text = "1"
        run.append(text)
        field.append(run)
        paragraph._p.append(field)
    return True


def apply_layout(doc, layout: dict) -> list[str]:
    """Mutate doc in place and return a plain-language list of changes."""
    changes: list[str] = []
    paragraphs = analyze(doc).paragraphs
    size, font = layout.get("font_size_pt"), layout.get("font_name")
    if font or size:
        _apply_fonts(doc, paragraphs, font, size)
        changes.append("Set the font to " + " ".join(x for x in (font, f"{size:g} pt (body text)" if size else "") if x) + ".")
    if layout.get("line_spacing"):
        _apply_spacing(doc, paragraphs, layout["line_spacing"])
        changes.append(f"Set line spacing to {layout['line_spacing']:g}.")
    for section in doc.sections:
        if layout.get("page_size"):
            width, height = PAGE_SIZES[layout["page_size"]]
            if section.page_width and section.page_height and section.page_width > section.page_height:
                width, height = height, width
            section.page_width, section.page_height = width, height
        if layout.get("margin_in"):
            for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
                setattr(section, side, Inches(layout["margin_in"]))
        if layout.get("line_numbers"):
            _line_numbers(section._sectPr, layout["line_numbers"])
        if layout.get("single_column"):
            cols = section._sectPr.find(qn("w:cols"))
            if cols is not None:
                cols.attrib.pop(qn("w:num"), None)
                for child in list(cols):
                    cols.remove(child)
    if layout.get("page_size"):
        changes.append(f"Set the page size to {layout['page_size'].upper() if layout['page_size'] == 'a4' else 'US Letter'}.")
    if layout.get("margin_in"):
        changes.append(f"Set all margins to {layout['margin_in']:g} inch.")
    if layout.get("line_numbers"):
        changes.append("Added continuous line numbers." if layout["line_numbers"] == "continuous" else "Added line numbers that restart on each page.")
    if layout.get("single_column"):
        changes.append("Set the text to a single column.")
    if layout.get("page_numbers"):
        changes.append("Added page numbers." if _add_page_numbers(doc) else "Page numbers were already present.")
    return changes


def save(doc) -> bytes:
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


__all__ = ["apply_layout", "save", "load"]
