# Multiple Candidate Profiles

This workspace can run job searches for several people: you, a friend, a family
member. Each has their own CV, salary needs, locations and history. The
framework itself is single-candidate, so `tools/profile.py` swaps one person's
data in at a time and every command (`/setup`, `/scrape`, `/rank`, `/apply`,
`/interview`, ...) works on whoever is **active**.

## Quick start

```bash
python3 tools/profile.py install-hook     # once: blocks committing personal data
python3 tools/profile.py new vivek        # create an empty profile
python3 tools/profile.py use vivek        # make it active
# in Claude Code: /setup   (fills CLAUDE.md, the skill files, CV, search queries)
python3 tools/profile.py save             # snapshot after /setup or manual edits
```

On Windows, or anywhere `python3` is missing, type `python` instead of `python3` in every command on this page.

Add another person:

```bash
python3 tools/profile.py new alex
python3 tools/profile.py use alex          # parks vivek's data, loads blank template
# in Claude Code: /setup with alex's CV
```

Switch back with `python3 tools/profile.py use vivek`. Check where you are with
`python3 tools/profile.py status` or `list`.

Start a new Claude Code conversation after switching: `CLAUDE.md` is read when a
session starts, so a session opened before the switch still has the previous
person in context.

## What is per person

| Kind | Files | How it is swapped |
|------|-------|-------------------|
| Profile (tracked by git) | `CLAUDE.md`, `.claude/skills/job-application-assistant/01`-`07*.md`, `.claude/skills/job-scraper/search-queries.md`, `cv/main_example.tex` | copied to/from `profiles/<id>/tracked/` |
| Output (gitignored) | `job_search_tracker.csv`, `job_scraper/seen_jobs.json`, generated `cv/main_*` and `cover_letters/cover_*`, `documents/**`, `company_research/`, `upskill/` reports, `reports/`, `gmail_sync/`, `salary_data.json` | moved to/from `profiles/<id>/data/` |

Each person's salary, location, work mode, seniority and similar needs live in
the **Job Search Parameters** block of their `CLAUDE.md`.

Shared by everyone: the framework (skills, commands, tools, templates) and the
portal CLIs in `.agents/skills/`. If two people search in different countries,
install both markets' portals; each person's `search-queries.md` decides what
gets searched.

## Privacy rules

- `profiles/` is gitignored and must never be pushed. This repository is public.
- While a profile is active, the tracked profile files hold that person's
  details. The pre-commit hook (`install-hook`) refuses commits that include
  them. Run `python3 tools/profile.py deactivate` to get the clean template back
  before changing the framework or pulling upstream updates.
- Back up `profiles/` yourself (an encrypted disk, a private cloud folder). A
  Claude Code cloud session's container is deleted when it ends, along with
  anything that was never pushed.

## Upstream updates

After pulling new framework versions, a profile's saved copy of a skill file can
be older than the new template. If `/setup` or a skill warns about
`framework_version`, activate the profile and re-run `/setup` for the affected
section, then `save`.
