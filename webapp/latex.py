"""Turn the model's JSON into the repo's LaTeX templates, and compile when LaTeX exists.

The CV uses the profile's own cv/main_example.tex preamble (moderncv, banking
style); names, contact details, titles, employers, dates and education come
from the parsed profile. Only the profile statement, competencies and bullets
come from the model, and every one of them is escaped here, so model output
can never inject LaTeX commands.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from .profiles import ROOT, Profile

COVER_DIR = ROOT / "cover_letters"

_ESCAPES = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
    "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    "₹": "INR ", "<": r"\textless{}", ">": r"\textgreater{}",
}
_ESC_RE = re.compile("|".join(re.escape(k) for k in _ESCAPES))


def esc(text) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)  # stray Markdown bold
    return _ESC_RE.sub(lambda m: _ESCAPES[m.group(0)], text)


def _url(text: str) -> str:
    # Inside \href only % and # need escaping; reject anything that is not a plain URL.
    if not re.match(r"^https?://[^\s{}\\]+$", text or ""):
        return ""
    return text.replace("%", r"\%").replace("#", r"\#")


def _preamble(profile: Profile) -> str:
    src = profile.texts.get("cv_example", "")
    cut = src.find("\\name{")
    if cut == -1:
        raise ValueError("cv/main_example.tex has no \\name{} line to build the preamble from")
    pre = src[:cut]
    return re.sub(r"pdftitle=\{[^}]*\}", "pdftitle={" + esc(profile.name) + " - CV}", pre)


def _short_location(loc: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", loc).strip()


def build_cv(profile: Profile, data: dict) -> str:
    first, last = profile.first_last
    lines = [_preamble(profile)]
    lines.append(f"\\name{{{esc(first)}}}{{{esc(last)}}}")
    if profile.location:
        lines.append(f"\\address{{{esc(profile.location)}}}{{}}{{}}")
    if profile.phone:
        lines.append(f"\\phone[mobile]{{{esc(profile.phone)}}}")
    if profile.email:
        lines.append(f"\\email{{{esc(profile.email)}}}")
    link = _url(profile.linkedin)
    if link:
        shown = esc(re.sub(r"^https?://(www\.)?", "", profile.linkedin).rstrip("/"))
        lines.append(f"\\extrainfo{{\\href{{{link}}}{{{shown}}}}}")
    lines += ["", "\\begin{document}", "\\makecvtitle", "", "\\vspace{6pt}",
              f"\\small{{{esc(data.get('profile_statement'))}}}", ""]

    comps = [c for c in data.get("competencies") or [] if isinstance(c, dict)]
    if comps:
        lines += ["\\section{Core Competencies}", "\\vspace{1pt}", "\\begin{itemize}"]
        lines += [f"\\item \\textbf{{{esc(c.get('label'))}}}: {esc(c.get('text'))}" for c in comps[:7]]
        lines += ["\\end{itemize}", ""]

    by_index = {}
    for r in data.get("roles") or []:
        try:
            by_index[int(r.get("index"))] = [b for b in r.get("bullets") or [] if str(b).strip()]
        except (TypeError, ValueError, AttributeError):
            continue
    lines += ["\\section{Professional Experience}", "\\vspace{3pt}", "\\begin{itemize}"]
    for i, role in enumerate(profile.roles):
        bullets = by_index.get(i) or role.bullets  # fall back to the profile's own bullets
        dates = esc(role.dates).replace(" - ", "--")
        lines.append("\\needspace{5\\baselineskip}")
        lines.append(f"\\item{{\\cventry{{{dates}}}{{{esc(role.title)}}}{{{esc(role.company)}}}"
                     f"{{{esc(_short_location(role.location))}}}{{}}{{\\vspace{{1pt}}")
        lines.append("\\begin{itemize}")
        lines += [f"    \\item {{{esc(b)}}}" for b in bullets]
        lines += ["\\end{itemize}}}", "\\vspace{3pt}"]
    lines += ["\\end{itemize}", ""]

    if profile.education:
        lines += ["\\section{Education}", "\\vspace{1pt}", "\\begin{itemize}"]
        for d in profile.education:
            period = esc(re.sub(r"^completed\s+", "", d.period)).replace(" - ", "--")
            lines.append(f"\\item{{\\cventry{{{period}}}{{{esc(d.degree)}}}{{{esc(d.institution)}}}{{}}{{}}{{}}}}")
        lines += ["\\end{itemize}", ""]
    if profile.languages:
        lines += ["\\section{Languages}", "\\vspace{1pt}", "\\begin{itemize}",
                  f"\\item {{{esc(', '.join(profile.languages))}.}}", "\\end{itemize}", ""]
    lines += ["\\section{References}", "\\vspace{1pt}", "\\begin{itemize}",
              "\\item{Available upon request.}", "\\end{itemize}", "", "\\end{document}", ""]
    tex = "\n".join(lines)
    if "\\usepackage{needspace}" not in tex:
        tex = tex.replace("\\usepackage{import}", "\\usepackage{import}\n\\usepackage{needspace}", 1)
    return tex


def build_letter(profile: Profile, data: dict) -> str:
    link = _url(profile.linkedin)
    contact = " | ".join(filter(None, [
        f"\\href{{mailto:{esc(profile.email)}}}{{{esc(profile.email)}}}" if profile.email else "",
        esc(profile.phone),
        f"\\urlstyle{{same}}\\href{{{link}}}{{LinkedIn}}" if link else "",
    ]))
    name = esc(re.sub(r",.*$", "", profile.name))
    bullets = [b for b in data.get("bullets") or [] if isinstance(b, dict)][:4]
    items = "\n".join(f"    \\item \\textbf{{{esc(b.get('label'))}:}} {esc(b.get('text'))}" for b in bullets)
    paras = [esc(data.get(k)) for k in ("opening", "body")]
    tail = [esc(data.get(k)) for k in ("company_paragraph", "fit_paragraph")]
    out = [
        "\\documentclass[]{cover}", "\\usepackage{fancyhdr}", "\\pagestyle{fancy}", "\\fancyhf{}",
        "\\rfoot{Page \\thepage \\hspace{0pt}}", "\\thispagestyle{empty}",
        "\\renewcommand{\\headrulewidth}{0pt}", "\\begin{document}", "",
        f"\\namesection{{}}{{\\Huge{{{name}}}}}{{ {contact}", "}", "",
        "\\currentdate{\\today}",
        f"\\lettercontent{{{esc(data.get('greeting') or 'Dear Hiring Manager,')}}}", "",
    ]
    out += [f"\\lettercontent{{{p}}}" for p in paras if p]
    if items:
        out += ["", "{\\raggedright\\fontspec[Path = OpenFonts/fonts/raleway/, BoldFont = Raleway-Bold]"
                "{Raleway-Medium}\\fontsize{11pt}{13pt}\\selectfont",
                "\\begin{itemize}", items, "\\end{itemize}\\par}", "\\vspace{6pt}", ""]
    out += [f"\\lettercontent{{{p}}}" for p in tail if p]
    out += ["\\lettercontent{I look forward to hearing from you.}", "", "\\begin{flushright}",
            "\\closing{Kind regards,}", "", f"\\signature{{{name}}}", "\\end{flushright}", "\\end{document}", ""]
    return "\n".join(out)


def engines() -> dict:
    return {e: shutil.which(e) for e in ("lualatex", "xelatex")}


_PAGES = re.compile(r"Output written on .*?\((\d+) pages?")


def _run(engine: str, tex: Path, cwd: Path) -> tuple[bool, int | None, str]:
    exe = shutil.which(engine)
    if not exe:
        return False, None, f"{engine} is not installed: compile on Overleaf instead."
    try:
        proc = subprocess.run([exe, "-interaction=nonstopmode", "-halt-on-error", tex.name],
                              cwd=cwd, capture_output=True, text=True, timeout=180,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return False, None, f"{engine} timed out"
    log = proc.stdout or ""
    m = _PAGES.search(log.replace("\n", ""))
    pages = int(m.group(1)) if m else None
    ok = proc.returncode == 0 and pages is not None
    return ok, pages, "\n".join(log.splitlines()[-25:])


def compile_cv(tex_path: Path) -> tuple[bool, int | None, str]:
    ok, pages, log = _run("lualatex", tex_path, tex_path.parent)
    _cleanup(tex_path)
    return ok, pages, log


def compile_letter(tex_path: Path) -> tuple[bool, int | None, str]:
    """cover.cls loads its fonts from OpenFonts/ relative to the working directory,
    so the letter is compiled inside cover_letters/ (its cover_* files are gitignored)
    and the results are moved back next to tex_path."""
    if not shutil.which("xelatex"):
        return False, None, "xelatex is not installed: compile on Overleaf instead."
    work = COVER_DIR / f"cover_webapp_{tex_path.parent.name}.tex"
    shutil.copyfile(tex_path, work)
    try:
        ok, pages, log = _run("xelatex", work, COVER_DIR)
        pdf = work.with_suffix(".pdf")
        if pdf.exists():
            shutil.move(str(pdf), tex_path.with_suffix(".pdf"))
    finally:
        _cleanup(work)
        work.unlink(missing_ok=True)
    return ok, pages, log


def _cleanup(tex_path: Path) -> None:
    for ext in (".aux", ".log", ".out", ".fls", ".fdb_latexmk", ".synctex.gz"):
        tex_path.with_suffix(ext).unlink(missing_ok=True)
