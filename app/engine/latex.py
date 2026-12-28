"""Read a LaTeX source file well enough to run the checks on it.

The text is turned into a plain Word document so that every check works the same
way as for .docx uploads. Nothing is compiled or executed, and LaTeX files are
never rewritten.
"""
from __future__ import annotations

import io
import re

from docx import Document

from .docx_io import BadDocument

MAX_SOURCE = 2 * 1024 * 1024
MAX_ARGUMENT = 20_000  # bounds the work on unbalanced braces
HEADINGS = {"section": 1, "subsection": 2, "subsubsection": 3}
DROP_ENVIRONMENTS = ("equation", "equation*", "align", "align*", "gather", "gather*", "multline", "multline*",
                     "eqnarray", "eqnarray*", "displaymath", "tikzpicture", "lstlisting", "verbatim", "comment")
# commands whose argument is not prose
DROP_COMMANDS = ("label", "includegraphics", "usepackage", "documentclass", "bibliographystyle", "bibliography",
                 "vspace", "hspace", "vskip", "setlength", "newcommand", "renewcommand", "input", "include",
                 "author", "affil", "affiliation", "address", "email", "date", "thanks", "url", "footnote",
                 "addbibresource", "pagestyle", "thispagestyle", "graphicspath", "definecolor", "hypersetup")


def is_latex(data: bytes, filename: str) -> bool:
    return filename.lower().endswith(".tex") and not data.startswith(b"PK")


def _argument(text: str, start: int) -> tuple[str, int]:
    """The {...} group that starts at or after `start` (skipping [...]), and where it ends."""
    i, n = start, min(len(text), start + MAX_ARGUMENT)
    while i < n and text[i] in " \t\n*":
        i += 1
    while i < n and text[i] == "[":
        close = text.find("]", i, n)
        i = n if close < 0 else close + 1
        while i < n and text[i] in " \t\n":
            i += 1
    if i >= n or text[i] != "{":
        return "", start
    depth, j = 0, i
    while j < n:
        if text[j] == "\\":
            j += 2
            continue
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[i + 1:j], j + 1
        j += 1
    return text[i + 1:], n


def _find(text: str, command: str) -> str:
    match = re.search(r"\\" + command + r"(?![A-Za-z])", text)
    return _argument(text, match.end())[0] if match else ""


def _drop_commands(text: str) -> str:
    pattern = re.compile(r"\\(?:" + "|".join(DROP_COMMANDS) + r")(?![A-Za-z])")
    out, at = [], 0
    for match in pattern.finditer(text):
        if match.start() < at:
            continue
        out.append(text[at:match.start()])
        end = match.end()
        for _ in range(2):  # e.g. \setlength{\x}{1pt}
            _, after = _argument(text, end)
            if after == end:
                break
            end = after
            if not match.group(0).endswith(("command", "setlength", "definecolor")):
                break
        at = end
    out.append(text[at:])
    return "".join(out)


def _environment(text: str, name: str, replace) -> str:
    """Replace each \\begin{name}...\\end{name} with replace(content). One pass, whatever the input."""
    opening, closing = "\\begin{" + name + "}", "\\end{" + name + "}"
    out, at = [], 0
    while (start := text.find(opening, at)) >= 0 and (end := text.find(closing, start + len(opening))) >= 0:
        out.append(text[at:start])
        out.append(replace(text[start + len(opening):end]))
        at = end + len(closing)
    out.append(text[at:])
    return "".join(out)


def _extract(text: str, name: str) -> tuple[str, list[str]]:
    """The text without that environment, and what was inside each one."""
    found: list[str] = []
    return _environment(text, name, lambda content: found.append(content) or " "), found


def _without(text: str, command: str) -> str:
    """Remove the first use of a command together with its argument."""
    match = re.search(r"\\" + command + r"(?![A-Za-z])", text)
    if not match:
        return text
    return text[:match.start()] + text[_argument(text, match.end())[1]:]


def clean(text: str) -> str:
    """Prose only: commands removed, their readable arguments kept."""
    text = re.sub(r"(?<!\\)\$\$.{1,3000}?(?<!\\)\$\$|\\\[.{1,3000}?\\\]", " ", text, flags=re.S)
    text = re.sub(r"(?<!\\)\$[^$]{0,400}?(?<!\\)\$|\\\(.{0,400}?\\\)", " x ", text, flags=re.S)
    text = _drop_commands(text)
    text = re.sub(r"\\(?:begin|end)\{[^{}]*\}(?:\[[^\]]*\])?|\\item(?![A-Za-z])", " ", text)
    text = text.replace("~", " ").replace("---", "—").replace("--", "–").replace("``", "“").replace("''", "”")
    text = re.sub(r"\\([%&_#$])", "\x00\\1", text)
    text = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]\n]{0,200}\])?|\\.", " ", text)
    text = re.sub(r"[{}]", "", text).replace("\x00", "")
    return re.sub(r" ([.,;:])", r"\1", re.sub(r"\s+", " ", text)).strip()


def _paragraphs(text: str):
    for block in re.split(r"\n\s*\n|\\par(?![A-Za-z])", text):
        cleaned = clean(block)
        if cleaned:
            yield cleaned


def to_docx(data: bytes) -> tuple[bytes, list[str]]:
    """(a Word rendering of the prose, notes about what could not be read)."""
    if len(data) > MAX_SOURCE:
        raise BadDocument("That LaTeX file is over 2 MB. Upload the main text only.")
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = data.decode("latin-1")
    source = re.sub(r"(?<!\\)%.*", "", source.replace("\r\n", "\n"))
    source = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", source)
    if "\\begin{document}" not in source:
        raise BadDocument("This does not look like a complete LaTeX file: there is no \\begin{document}. Upload the main .tex file.")

    notes = ["LaTeX check: we read the text of this one file. Layout is set by your class file, so it is not checked."]
    if re.search(r"\\(input|include)\{", source):
        notes.append("Files pulled in with \\input or \\include were not read, so counts are lower than the full paper.")
    preamble, _, body = source.partition("\\begin{document}")
    body = body.split("\\end{document}")[0]
    title = clean(_find(source, "title"))
    keywords = clean(re.sub(r"\\sep(?![A-Za-z])|\\and(?![A-Za-z])", ";", _find(source, "keywords") or
                            "".join(_extract(source, "keyword")[1])))
    body = body.replace("\\maketitle", "")
    body = _without(_without(body, "title"), "keywords")
    body = _extract(body, "keyword")[0]

    # figures and tables: number them, keep the caption, and remember their labels
    floats, labels = [], {}

    def take(kind):
        def replace(content):
            number = sum(1 for f in floats if f[0] == kind) + 1
            floats.append((kind, number, clean(_find(content, "caption"))))
            for label in re.findall(r"\\label\{([^{}]{0,200})\}", content):
                labels[label] = str(number)
            return "\n\n"
        return replace

    for name, kind in (("figure", "Figure"), ("figure*", "Figure"), ("table", "Table"), ("table*", "Table")):
        body = _environment(body, name, take(kind))
    for name in DROP_ENVIRONMENTS:
        body = _extract(body, name)[0]
    body = _extract(body, "tabular")[0]

    body, lists = _extract(body, "thebibliography")
    bibliography = "".join(lists)
    entries = []
    for chunk in re.split(r"\\bibitem(?![A-Za-z])", bibliography)[1:]:
        key, end = _argument(chunk, 0)
        entries.append((key.strip(), clean(chunk[end:])))
    order = {key: i for i, (key, _) in enumerate(entries, 1)}

    def cite(match):
        numbers = sorted({order[k.strip()] for k in match.group(1).split(",") if k.strip() in order})
        return f"[{','.join(map(str, numbers))}]" if numbers else ""

    body = re.sub(r"\\[A-Za-z]{0,20}cite[A-Za-z]{0,10}\*?(?:\[[^\]\n]{0,200}\]){0,2}\{([^{}]{0,500})\}", cite, body)
    body = re.sub(r"\\(?:auto|c|C|eq)?ref\*?\{([^{}]{0,200})\}", lambda m: labels.get(m.group(1), ""), body)
    if not entries:
        notes.append("Your reference list is in a separate .bib file (or missing), so references and citations were not checked.")

    doc = Document()
    if title:
        doc.add_paragraph(title, style="Title")
    abstracts = _extract(source, "abstract")[1]
    body = _extract(body, "abstract")[0]
    if not abstracts and _find(source, "abstract"):
        abstracts = [_find(source, "abstract")]
    if abstracts:
        doc.add_heading("Abstract", 1)
        for paragraph in _paragraphs(abstracts[0]):
            doc.add_paragraph(paragraph)
    body = _without(body, "abstract")
    if keywords:
        doc.add_paragraph("Keywords: " + keywords)

    pieces = re.split(r"\\(section|subsection|subsubsection)(?![A-Za-z])", body)
    for paragraph in _paragraphs(pieces[0]):
        doc.add_paragraph(paragraph)
    for command, rest in zip(pieces[1::2], pieces[2::2]):
        heading, end = _argument(rest, 0)
        doc.add_heading(clean(heading), HEADINGS[command])
        for paragraph in _paragraphs(rest[end:]):
            doc.add_paragraph(paragraph)
    for kind, number, caption in floats:
        doc.add_paragraph(f"{kind} {number}. {caption}")
    if entries:
        doc.add_heading("References", 1)
        for number, (_, text) in enumerate(entries, 1):
            doc.add_paragraph(f"{number}. {text}")

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), notes
