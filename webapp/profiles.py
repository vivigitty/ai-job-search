"""Read candidate profiles for the web app.

Profiles are the ones tools/profile.py manages: profiles/<id>/tracked/ holds
each person's copy of CLAUDE.md and the skill files. For the active profile
the working copy is read instead, since it may hold edits not yet saved.

The structured facts a CV must not get wrong (name, contact details, job
titles, employers, dates, education) are parsed here from
01-candidate-profile.md, so they come from the profile and never from a
model's output.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILES = ROOT / "profiles"
SKILL = ".claude/skills/job-application-assistant"
FILES = {
    "claude": "CLAUDE.md",
    "candidate": f"{SKILL}/01-candidate-profile.md",
    "behavioral": f"{SKILL}/02-behavioral-profile.md",
    "evaluation": f"{SKILL}/04-job-evaluation.md",
    "interview": f"{SKILL}/07-interview-prep.md",
    "cv_example": "cv/main_example.tex",
}
WORKSPACE = "(workspace)"


@dataclass
class Role:
    title: str
    company: str
    dates: str
    location: str
    bullets: list[str] = field(default_factory=list)


@dataclass
class Degree:
    degree: str
    period: str
    institution: str
    topics: str


@dataclass
class Profile:
    id: str
    texts: dict
    name: str = ""
    location: str = ""
    phone: str = ""
    email: str = ""
    linkedin: str = ""
    roles: list[Role] = field(default_factory=list)
    education: list[Degree] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)

    @property
    def first_last(self) -> tuple[str, str]:
        clean = re.sub(r",.*$", "", self.name).strip()  # drop ", MBA" style suffixes
        parts = clean.split()
        if len(parts) < 2:
            return clean, ""
        return " ".join(parts[:-1]), parts[-1]

    @property
    def candidate_section(self) -> str:
        """The candidate part of CLAUDE.md: everything the evaluation needs, nothing it doesn't."""
        text = self.texts.get("claude", "")
        start = text.find("## Candidate Profile")
        end = text.find("## Repo Structure")
        return text[start:end].strip() if start != -1 else text

    @property
    def is_template(self) -> bool:
        return "[YOUR_NAME]" in self.texts.get("claude", "") or not self.name or "[" in self.name


def active_id() -> str | None:
    try:
        value = (PROFILES / ".active").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return value or None


def list_ids() -> list[str]:
    ids = sorted(p.name for p in PROFILES.glob("*") if (p / "tracked").is_dir()) if PROFILES.is_dir() else []
    return ids or [WORKSPACE]


def _base(pid: str) -> Path:
    if pid == WORKSPACE or pid == active_id():
        return ROOT
    base = PROFILES / pid / "tracked"
    if not base.is_dir() or pid.startswith(".") or "/" in pid or "\\" in pid:
        raise KeyError(pid)
    return base


def load(pid: str) -> Profile:
    base = _base(pid)
    texts = {}
    for key, rel in FILES.items():
        path = base / rel
        if not path.is_file():  # a profile saved before a file was personalised
            path = ROOT / rel
        texts[key] = path.read_text(encoding="utf-8") if path.is_file() else ""
    prof = Profile(id=pid, texts=texts)
    _parse_candidate(prof, texts["candidate"])
    return prof


_FIELD = re.compile(r"^- \*\*(\w[\w ]*):\*\*\s*(.*)$")
_ROLE = re.compile(r"^### (.+?) - (.+?) \(([^()]*\d[^()]*)\)\s*$")


def _parse_candidate(prof: Profile, text: str) -> None:
    section = ""
    role: Role | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            role = None
            continue
        if section == "identity":
            m = _FIELD.match(line)
            if m:
                key, value = m.group(1).lower(), m.group(2).strip()
                if key in ("name", "location", "phone", "email", "linkedin"):
                    setattr(prof, key, value)
            elif line.startswith("|") and not re.match(r"^\|\s*(Language|-)", line):
                cells = [c.strip() for c in line.strip("|").split("|")]
                if cells and cells[0] and not cells[0].startswith("["):
                    prof.languages.append(f"{cells[0]} ({cells[1]})" if len(cells) > 1 else cells[0])
        elif section == "education" and line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 3 and cells[0] not in ("Degree",) and not set(cells[0]) <= set("- "):
                prof.education.append(Degree(cells[0], cells[1], cells[2], cells[3] if len(cells) > 3 else ""))
        elif section == "professional experience":
            m = _ROLE.match(line)
            if m:
                role = Role(m.group(1).strip(), m.group(2).strip(), m.group(3).strip(), "")
                prof.roles.append(role)
            elif role is not None:
                if line.startswith("- "):
                    role.bullets.append(line[2:].strip())
                elif line.strip() and not role.location and not line.startswith("<!--"):
                    role.location = line.strip()
