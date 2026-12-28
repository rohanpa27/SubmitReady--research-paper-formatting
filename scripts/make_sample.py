"""Create a fictional manuscript with the features real ones have, for testing and demos.
    python -m scripts.make_sample sample.docx
"""
import io
import sys
import zlib
import struct

from docx import Document
from docx.shared import Inches, Pt


def _png() -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    raw = b"".join(b"\x00" + b"\x40\x80\x80" * 60 for _ in range(30))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 60, 30, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def build() -> bytes:
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10)
    doc.add_paragraph("Sleep duration and memory recall in first-year students: a fictional example study", style="Title")
    doc.add_paragraph("Running title: Sleep and memory")
    doc.add_paragraph("Jane Doe, Richard Roe")
    doc.add_paragraph("Department of Examples, Invented University. Email: jane@example.org")
    doc.add_heading("Abstract", 1)
    doc.add_paragraph("Background: This is an invented example used to test formatting. " + "Students sleep variably. " * 10)
    doc.add_paragraph("Results: Recall differed between the invented groups. " + "The effect was small. " * 8)
    doc.add_paragraph("Keywords: sleep; memory; students; recall")
    doc.add_heading("Introduction", 1)
    p = doc.add_paragraph("Sleep supports memory [1]. The variable ")
    p.add_run("t").italic = True
    p.add_run("½ and the H")
    p.add_run("2").font.subscript = True
    p.add_run("O example must survive formatting, as must a Greek letter β and ")
    r = p.add_run("symbol-font text")
    r.font.name = "Symbol"
    doc.add_paragraph("Prior work is mixed. " * 40)
    doc.add_heading("Methods", 1)
    doc.add_paragraph("We simulated participants. " * 50)
    doc.add_heading("Results", 1)
    doc.add_paragraph("Table 1. Invented recall scores.")
    table = doc.add_table(rows=3, cols=2)
    table.style = "Table Grid"
    for i, row in enumerate([("Group", "Score"), ("Short sleep", "11.2"), ("Long sleep", "13.9")]):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    doc.add_picture(io.BytesIO(_png()), width=Inches(2))
    doc.add_paragraph("Figure 1. A placeholder figure.")
    doc.add_heading("Discussion", 1)
    doc.add_paragraph("These results are fictional. " * 30)
    doc.add_heading("Funding", 1)
    doc.add_paragraph("No funding was received for this fictional study.")
    doc.add_heading("References", 1)
    doc.add_paragraph("1. Doe JA, Roe B. A made-up study of sleep. Journal of Examples. 2020;12(3):45-52. doi:10.1000/xyz123")
    doc.add_paragraph("2. Poe C. Another invented paper. Example Review. 2019;4:100-110.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


if __name__ == "__main__":
    with open(sys.argv[1] if len(sys.argv) > 1 else "sample.docx", "wb") as handle:
        handle.write(build())
