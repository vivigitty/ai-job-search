#!/usr/bin/env python3
"""Multi-person profile switcher for the job search workspace.

The framework assumes one candidate: /setup writes that person's details into
tracked files (CLAUDE.md, the job-application-assistant skill files, the CV
example and the scraper queries), and /scrape, /rank and /apply write their
output to fixed gitignored paths. This tool keeps one copy of all of that per
person under profiles/<id>/ (gitignored, never pushed) and swaps a person's
copy into place, so every existing skill works unchanged for whoever is active.

    python tools/profile.py list          (use `python` on Windows, `python3` elsewhere)
    python3 tools/profile.py new <id> [--from-current]
    python3 tools/profile.py use <id>
    python3 tools/profile.py save
    python3 tools/profile.py status
    python3 tools/profile.py deactivate
    python3 tools/profile.py install-hook

Layout:
    profiles/.active              id of the active profile (absent = none)
    profiles/<id>/tracked/<path>  that person's copy of each TRACKED file
    profiles/<id>/data/<path>     that person's personal output, parked while
                                  another profile is active

Tracked files are copied: the working copy is the live one while a profile is
active, `save` snapshots it, and switching away snapshots it then loads the
next person's copy (or the committed template for a fresh profile). Personal
output is moved, never copied, so one person's tracker or generated CVs can
never end up in another person's searches.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILES = ROOT / "profiles"
ACTIVE = PROFILES / ".active"

# Files /setup personalizes. They are tracked by git, so while a profile is
# active they differ from the committed template and must not be committed.
TRACKED = [
    "CLAUDE.md",
    ".claude/skills/job-application-assistant/01-candidate-profile.md",
    ".claude/skills/job-application-assistant/02-behavioral-profile.md",
    ".claude/skills/job-application-assistant/03-writing-style.md",
    ".claude/skills/job-application-assistant/04-job-evaluation.md",
    ".claude/skills/job-application-assistant/05-cv-templates.md",
    ".claude/skills/job-application-assistant/06-cover-letter-templates.md",
    ".claude/skills/job-application-assistant/07-interview-prep.md",
    ".claude/skills/job-scraper/search-queries.md",
    "cv/main_example.tex",
]

# Personal output, all gitignored. Globs relative to ROOT; tracked files that
# happen to match (main_example.tex, .gitkeep, the skill's own SKILL.md) are
# filtered out by checking git's index.
PERSONAL_GLOBS = [
    "job_search_tracker.csv",
    "salary_data.json",
    "*_BehavioralReport.pdf",
    "linkedin_Profile.pdf",
    "job_scraper/*",
    ".claude/skills/job-scraper/job_scraper/*",
    "cv/main_*.*",
    "cv/*.txt",
    "cv/*.jpg", "cv/*.jpeg", "cv/*.png",
    "cover_letters/cover_*.*",
    "cover_letters/Cover_*.*",
    "cover_letters/*.jpg", "cover_letters/*.jpeg", "cover_letters/*.png",
    "documents/*/**/*",
    "company_research/*.json",
    "upskill/*.md",
    ".claude/skills/upskill/upskill/report-*.md",
    "reports/**/*",
    "gmail_sync/**/*",
]

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

# The hook calls whichever interpreter ran install-hook, so it works where only
# `python` exists (Windows) as well as where only `python3` does.
HOOK = """#!/bin/sh
# Installed by tools/profile.py install-hook: refuse to commit a person's
# profile data into this (public) repository.
exec "{python}" tools/profile.py check-commit
"""


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=check)


def tracked_set() -> set[str]:
    out = git("ls-files", "-z").stdout.decode("utf-8")
    return {p for p in out.split("\0") if p}


def personal_files() -> list[str]:
    tracked = tracked_set()
    found: set[str] = set()
    for pattern in PERSONAL_GLOBS:
        for p in ROOT.glob(pattern):
            if p.is_file() and not p.is_symlink():
                rel = p.relative_to(ROOT).as_posix()
                if rel not in tracked and not rel.startswith("profiles/"):
                    found.add(rel)
    return sorted(found)


def active() -> str | None:
    try:
        value = ACTIVE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return value or None


def set_active(pid: str | None) -> None:
    PROFILES.mkdir(exist_ok=True)
    if pid is None:
        ACTIVE.unlink(missing_ok=True)
    else:
        ACTIVE.write_text(pid + "\n", encoding="utf-8")


def check_id(pid: str) -> str:
    if not ID_RE.match(pid):
        die(f"profile id {pid!r} must be lowercase letters, digits, '-' or '_' (max 40)")
    return pid


def pdir(pid: str) -> Path:
    return PROFILES / pid


def existing(pid: str) -> Path:
    d = pdir(check_id(pid))
    if not d.is_dir():
        die(f"no profile {pid!r}; create it with: python3 tools/profile.py new {pid}")
    return d


def template_bytes(rel: str) -> bytes:
    return git("show", f"HEAD:{rel}").stdout


def dirty_tracked() -> list[str]:
    """TRACKED files whose working copy differs from the committed template."""
    out = git("status", "--porcelain", "-z", "--", *TRACKED).stdout.decode("utf-8")
    return sorted({entry[3:] for entry in out.split("\0") if len(entry) > 3})


def snapshot_tracked(pid: str) -> None:
    dest = pdir(pid) / "tracked"
    for rel in TRACKED:
        src = ROOT / rel
        if src.is_file():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)


def load_tracked(pid: str | None) -> None:
    """Write pid's copy of each TRACKED file into place (template if none)."""
    for rel in TRACKED:
        target = ROOT / rel
        saved = pdir(pid) / "tracked" / rel if pid else None
        if saved is not None and saved.is_file():
            shutil.copy2(saved, target)
        else:
            target.write_bytes(template_bytes(rel))


def park_personal(pid: str) -> int:
    files = personal_files()
    for rel in files:
        target = pdir(pid) / "data" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            die(f"refusing to overwrite parked file {target.relative_to(ROOT)}")
        shutil.move(str(ROOT / rel), str(target))
    return len(files)


def unpark_personal(pid: str) -> int:
    data = pdir(pid) / "data"
    if not data.is_dir():
        return 0
    moved = 0
    for src in sorted(p for p in data.rglob("*") if p.is_file()):
        rel = src.relative_to(data)
        target = ROOT / rel
        if target.exists():
            die(f"{rel} already exists in the workspace; move it away and retry")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(target))
        moved += 1
    for d in sorted((p for p in data.rglob("*") if p.is_dir()), reverse=True):
        d.rmdir()
    return moved


def switch_out() -> str | None:
    """Save and park the active profile, leaving the template in place."""
    cur = active()
    if cur is None:
        stray = dirty_tracked() or personal_files()
        if stray:
            die(
                "no active profile, but the workspace holds personal data "
                f"(e.g. {stray[0]}). Claim it first with: "
                "python3 tools/profile.py new <id> --from-current"
            )
        return None
    snapshot_tracked(cur)
    n = park_personal(cur)
    load_tracked(None)
    set_active(None)
    print(f"saved and parked '{cur}' ({n} personal file(s))")
    return cur


def cmd_list(_args) -> None:
    cur = active()
    ids = sorted(p.name for p in PROFILES.glob("*") if p.is_dir()) if PROFILES.is_dir() else []
    if not ids:
        print("no profiles yet; create one with: python3 tools/profile.py new <id>")
    for pid in ids:
        print(("* " if pid == cur else "  ") + pid)


def cmd_status(_args) -> None:
    cur = active()
    print(f"active profile: {cur or '(none - committed template in place)'}")
    dirty = dirty_tracked()
    print(f"personalized tracked files: {len(dirty)}")
    for rel in dirty:
        print(f"  {rel}")
    print(f"personal output files in workspace: {len(personal_files())}")
    if cur is None and dirty:
        print("warning: personal edits with no active profile; run `new <id> --from-current`")


def cmd_new(args) -> None:
    pid = check_id(args.id)
    d = pdir(pid)
    if d.exists():
        die(f"profile {pid!r} already exists")
    if args.from_current:
        if active() is not None:
            die(f"'{active()}' is active; --from-current only claims an unowned workspace")
        (d / "tracked").mkdir(parents=True)
        snapshot_tracked(pid)
        set_active(pid)
        print(f"created '{pid}' from the current workspace and made it active")
        return
    (d / "tracked").mkdir(parents=True)
    print(f"created empty profile '{pid}'")
    print(f"next: python3 tools/profile.py use {pid}   then run /setup in Claude Code")


def cmd_use(args) -> None:
    pid = check_id(args.id)
    existing(pid)
    if active() == pid:
        print(f"'{pid}' is already active")
        return
    switch_out()
    load_tracked(pid)
    n = unpark_personal(pid)
    set_active(pid)
    print(f"'{pid}' is active ({n} personal file(s) restored)")
    if "[YOUR_NAME]" in (ROOT / "CLAUDE.md").read_text(encoding="utf-8"):
        print("this profile is still the blank template: run /setup in Claude Code to fill it")


def cmd_save(_args) -> None:
    cur = active()
    if cur is None:
        die("no active profile to save")
    snapshot_tracked(cur)
    print(f"saved tracked files for '{cur}'")


def cmd_deactivate(_args) -> None:
    if switch_out() is None:
        print("no active profile; workspace already holds the template")


def cmd_install_hook(_args) -> None:
    hooks = Path(git("rev-parse", "--git-path", "hooks").stdout.decode().strip())
    hook = (ROOT / hooks / "pre-commit") if not hooks.is_absolute() else hooks / "pre-commit"
    script = HOOK.format(python=Path(sys.executable).as_posix())
    if hook.exists() and "tools/profile.py check-commit" not in hook.read_text(
        encoding="utf-8", errors="replace"
    ):
        die(f"{hook} already exists; add `python3 tools/profile.py check-commit` to it yourself")
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(script, encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    print(f"installed {hook}")


def cmd_check_commit(_args) -> None:
    staged = git("diff", "--cached", "--name-only", "-z").stdout.decode("utf-8").split("\0")
    bad = [p for p in staged if p in TRACKED or p.startswith("profiles/")]
    if bad and active() is not None:
        print(
            f"profile '{active()}' is active, so these staged files hold personal data:",
            file=sys.stderr,
        )
        for p in bad:
            print(f"  {p}", file=sys.stderr)
        print(
            "unstage them (git restore --staged <file>), or run "
            "`python3 tools/profile.py deactivate` before changing the template.",
            file=sys.stderr,
        )
        sys.exit(1)
    if any(p.startswith("profiles/") for p in bad):
        die("profiles/ must never be committed")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    p = sub.add_parser("new")
    p.add_argument("id")
    p.add_argument("--from-current", action="store_true",
                   help="claim the current (already /setup-filled) workspace as this profile")
    p.set_defaults(fn=cmd_new)
    p = sub.add_parser("use")
    p.add_argument("id")
    p.set_defaults(fn=cmd_use)
    sub.add_parser("save").set_defaults(fn=cmd_save)
    sub.add_parser("deactivate").set_defaults(fn=cmd_deactivate)
    sub.add_parser("install-hook").set_defaults(fn=cmd_install_hook)
    sub.add_parser("check-commit").set_defaults(fn=cmd_check_commit)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
