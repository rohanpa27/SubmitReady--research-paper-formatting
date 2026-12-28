import pytest

from app.engine import latex, pipeline
from app.engine.docx_io import BadDocument, load
from app.engine.analyze import analyze

from test_web import signup, token

SOURCE = rb"""\documentclass{article}
\usepackage{graphicx}
\newcommand{\eg}{for example}
\title{Sleep and memory in \textbf{students}}
\author{A. Person\thanks{Somewhere}}
\begin{document}
\maketitle
\begin{abstract}
We studied sleep in $n = 40$ students. % a comment that must not count
\end{abstract}
\keywords{sleep \sep memory \sep students}
\section{Introduction}
Sleep matters \cite{b,a}. See Figure~\ref{fig:one} and 50\% of cases.

\section*{Methods}
We measured it \citep{a}.
\begin{equation} E = mc^2 \end{equation}
\begin{figure}[t]\includegraphics[width=\linewidth]{x.png}\caption{A {nested} caption.}\label{fig:one}\end{figure}
\begin{thebibliography}{9}
\bibitem{a} Smith J. A first study of sleep. 2019. doi:10.1000/abc
\bibitem{b} Jones K. A second study of memory. 2020.
\end{thebibliography}
\end{document}
"""


def test_latex_is_read_as_a_manuscript():
    data, notes = latex.to_docx(SOURCE)
    ms = analyze(load(data))
    assert ms.title == "Sleep and memory in students"
    assert ms.abstract == "We studied sleep in x students."
    assert ms.keywords == ["sleep", "memory", "students"]
    assert {"Introduction", "Methods", "References"} <= ms.sections
    assert len(ms.references) == 2 and ms.figures == 1
    text = "\n".join(p.text for p in ms.paragraphs)
    assert "Sleep matters [1,2]. See Figure 1 and 50% of cases." in text
    assert "Figure 1. A nested caption." in text
    assert not any(bad in text for bad in ("\\", "comment", "mc^2", "x.png", "Somewhere", "A. Person", "example"))
    assert len(notes) == 1


@pytest.mark.parametrize("data", [b"just notes", b"\\section{x}", b"x" * (3 * 1024 * 1024)])
def test_unusable_latex_is_refused(data):
    with pytest.raises(BadDocument):
        latex.to_docx(data)


@pytest.mark.parametrize("data", [b"\\begin{document}" + b"{" * 100_000, b"\\begin{document}" + b"$" * 100_000,
                                  b"\\begin{document}" + b"\\cite{" * 50_000, b"\\begin{document}" + b"\\begin{figure}" * 20_000,
                                  b"\\begin{document}" + b"\\title[" * 40_000])
def test_malformed_latex_finishes_quickly(data):
    import time
    started = time.time()
    latex.to_docx(data)
    assert time.time() - started < 5


def test_latex_upload_is_checked_but_not_formatted(client):
    signup(client)
    page = client.post("/check", data={"csrf": token(client), "journal": "plos-one"},
                       files={"manuscript": ("paper.tex", SOURCE)})
    assert "LaTeX check" in page.text and "Readiness report" in page.text
    assert "Get the formatted copy" not in page.text
    refused = client.post(f"{page.url.path}/format", data={"csrf": token(client)})
    assert "made from Word files" in refused.text


BIB = rb"""@comment{ignore me}
@article{smith, author = {Smith, Jane and Jones, Kim}, title = {A {Study} of $x$ = y}, journal = "J. Sleep",
  year = 2019, doi = {https://doi.org/10.1000/abc}}
@book{unused, title={Never cited}, year={2001}}
"""
USES_BIB = b"\\begin{document}\\section{Introduction}Known \\citep{smith} and lost \\cite{gone}.\\bibliography{r}\\end{document}"


def test_bib_file_supplies_the_references():
    data, notes = latex.to_docx(USES_BIB, BIB)
    ms = analyze(load(data))
    assert [p.text for p in ms.references] == ["1. Smith, Jane, Jones, Kim. A Study of x = y. J. Sleep. 2019. doi:10.1000/abc"]
    assert any("Known [1] and lost." == p.text for p in ms.paragraphs)
    assert any("gone" in n for n in notes)
    everything, _ = latex.to_docx(USES_BIB.replace(b"\\bibliography", b"\\nocite{*}\\bibliography"), BIB)
    assert len(analyze(load(everything)).references) == 2


@pytest.mark.parametrize("bib", [b"@a{k," * 40_000, b"@a{k, t={" + b"{" * 100_000, b"@a{k, " + b"ti = " * 100_000, b"\xff\x00" * 100])
def test_malformed_bib_finishes_quickly(bib):
    import time
    started = time.time()
    latex.parse_bib(bib)
    assert time.time() - started < 5


def test_bib_upload_through_the_site(client):
    page = client.post("/check", data={"csrf": token(client), "journal": "plos-one"},
                       files={"manuscript": ("p.tex", USES_BIB), "bib": ("r.bib", BIB)})
    assert "Cited but not found" in page.text and "p.tex" in page.text
