"""Apply a journal's layout rules to a manuscript. Never edits wording."""
from __future__ import annotations

import io

from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches, Mm, Pt, RGBColor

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


# every Word file we hand back looks like this, whatever the source used
FONT, SIZE_PT, LINE_SPACING = "Times New Roman", 11, 2


def _plain_run(rpr) -> None:
    _set_font(rpr, FONT)
    rpr.sz_val = Pt(SIZE_PT)
    complex_size = rpr.find(qn("w:szCs"))
    if complex_size is not None:
        complex_size.set(qn("w:val"), str(SIZE_PT * 2))
    colour = rpr.get_or_add_color()
    colour.val = RGBColor(0, 0, 0)
    for attr in ("w:themeColor", "w:themeTint", "w:themeShade"):
        colour.attrib.pop(qn(attr), None)
    # theme decoration such as letter-spaced or small-capital titles
    for tag in ("w:spacing", "w:kern", "w:smallCaps", "w:shd"):
        for node in rpr.findall(qn(tag)):
            rpr.remove(node)


def _plain_spacing(ppr, lines: float) -> None:
    node = ppr.get_or_add_spacing()
    for attr in list(node.attrib):
        del node.attrib[attr]
    node.set(qn("w:before"), "0")
    node.set(qn("w:after"), "0")
    node.set(qn("w:line"), str(int(240 * lines)))
    node.set(qn("w:lineRule"), "auto")


def _other_parts(doc):
    """Headers, footers, footnotes and endnotes as editable XML, with a way to store changes."""
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header, section.first_page_footer,
                     section.even_page_header, section.even_page_footer):
            if not part.is_linked_to_previous:
                yield part._element, None
    for rel in doc.part.rels.values():
        if not rel.is_external and rel.reltype.endswith(("/footnotes", "/endnotes")):
            part = rel.target_part
            element = getattr(part, "_element", None)
            yield (element, None) if element is not None else (parse_xml(part.blob), part)


def house_style(doc) -> None:
    """Times New Roman 11 pt, black, double spaced, with no theme colours, borders or shading."""
    styles = doc.styles.element
    _normal(doc)
    for style in doc.styles:
        if style.type in (WD_STYLE_TYPE.PARAGRAPH, WD_STYLE_TYPE.CHARACTER):
            _plain_run(style.element.get_or_add_rPr())
        if style.type == WD_STYLE_TYPE.PARAGRAPH:
            _plain_spacing(style.element.get_or_add_pPr(), LINE_SPACING)
    for rpr in styles.iter(qn("w:rPr")):  # document defaults and table-style conditions
        for colour in rpr.findall(qn("w:color")):
            colour.attrib.clear()
            colour.set(qn("w:val"), "000000")

    def clean(root) -> None:
        for run in root.iter(qn("w:r")):
            _plain_run(run.get_or_add_rPr())
        for paragraph in root.iter(qn("w:p")):
            ppr = paragraph.get_or_add_pPr()
            # a line that only holds a picture stays single, or the gap around it doubles
            picture_only = (not "".join(t.text or "" for t in paragraph.iter(qn("w:t"))).strip()
                            and next(paragraph.iter(qn("w:drawing"), qn("w:pict")), None) is not None)
            _plain_spacing(ppr, 1 if picture_only else LINE_SPACING)

    for root, part in [(doc.element.body, None), *_other_parts(doc)]:
        clean(root)
        if part is not None:
            from lxml import etree
            part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    for root in (styles, doc.element.body):
        for node in list(root.iter(qn("w:pBdr"), qn("w:shd"))):
            node.getparent().remove(node)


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
    changes = ["Set all text to Times New Roman 11 pt, black and double spaced."]
    asked = [name for name, differs in (
        (layout.get("font_name"), layout.get("font_name") not in (None, "", FONT)),
        (f"{layout.get('font_size_pt') or 0:g} pt", layout.get("font_size_pt") not in (None, "", SIZE_PT)),
        (f"line spacing {layout.get('line_spacing') or 0:g}", layout.get("line_spacing") not in (None, "", LINE_SPACING)),
    ) if differs]
    if asked:
        changes.append(f"Note: this journal asks for {', '.join(asked)}. Change it in Word if the journal insists.")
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
    house_style(doc)
    return changes


def save(doc) -> bytes:
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


__all__ = ["apply_layout", "save", "load"]
