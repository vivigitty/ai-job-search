# Job Search Lab: the workflow on free models

A local web app that runs the job search workflow on **free-tier or local models**: Google Gemini, Groq, xAI Grok or Ollama. It needs no Claude subscription. Each skill is a button, every model call is stored, and the dashboard is built from what is stored, including a side-by-side comparison of how the providers perform.

It runs only on your own computer (`127.0.0.1`). Your profile, postings, keys and drafts stay in `webapp_data/`, which git ignores.

## Start it

You need Python 3.10 or newer. Use `python` instead of `python3` on Windows.

```bash
python -m pip install -r webapp/requirements.txt
```

```bash
python -m webapp
```

Then open http://127.0.0.1:5000. To use another port, set `PORT` (e.g. `PORT=5050`).

## Set up a model (Settings page)

| Provider | Cost | Get a key |
|---|---|---|
| Google Gemini | Free tier with daily limits | aistudio.google.com → Get API key |
| Groq | Free tier with per-minute limits | console.groq.com → API Keys |
| xAI Grok | Paid; trial credits when offered | console.x.ai |
| Ollama | Free, runs locally, fully private | install from ollama.com, then `ollama pull llama3.1:8b` |

Paste the key, pick the active provider, then save. **List models** shows which model names your key can use; the defaults are only starting points. Keys can also come from the environment variables `GEMINI_API_KEY`, `GROQ_API_KEY` and `XAI_API_KEY`, and `OLLAMA_HOST` sets the Ollama address.

Read each provider's terms before sending personal data. Free tiers may use your prompts to improve their models. Ollama never sends anything off your machine.

## Buttons and what they do

| Button | Equivalent skill | Notes |
|---|---|---|
| Add postings | `/scrape` | Free models cannot search job boards, so you paste links or text. Links are fetched with `tools/fetch_page.py` (robots.txt respected). Every posting is screened by `tools/posting_guard.py` for hidden text and injected instructions. |
| Rank new postings | `/rank` | Scores up to 8 new postings per click, pausing between calls to stay inside free-tier limits. |
| Evaluate fit | fit evaluation | The model judges gates and four scores; the app computes the weighted overall score and verdict itself. |
| Compare providers | (new) | Scores the same posting with every provider you tick, side by side. |
| Draft CV + cover letter | `/apply` | The model writes only the profile statement, competencies, bullets and letter text. Names, contacts, titles, employers, dates and education come from your profile. Automatic checks flag numbers not found in your profile and phrases of five or more words copied from the posting. |
| Interview prep | `/interview` | Pitch, likely questions mapped to your STAR examples, gaps, and questions to ask. |
| Status + notes | `/outcome` | Tracks the pipeline shown on the dashboard. |
| Build learning plan | `/upskill` | Built from the gaps across all evaluated postings. |
| Dashboard | `/html-report` | Pipeline, verdicts, top matches, provider performance, recent activity. |

## PDFs

If `lualatex` and `xelatex` are installed, the app compiles the CV and the cover letter and checks the page counts (2 and 1). Otherwise it writes the `.tex` files. You can then compile them on Overleaf: the CV with LuaLaTeX, and the cover letter with XeLaTeX, uploaded together with `cover_letters/cover.cls` and the `cover_letters/OpenFonts/` folder.

## Profiles

The profile picker lists every profile under `profiles/` (see `PROFILES.md`). The app reads each person's saved files, so you can switch people without running `tools/profile.py use`. To create or change a profile, use `/setup` in Claude Code, or edit the files under `profiles/<id>/tracked/`.

## Limits to keep in mind

- Free and small models follow long instructions less reliably. Read every drafted line against your real experience before sending it.
- The cover letter uses only what the posting says about the company. The app cannot verify outside company facts, so it doesn't ask the model for them.
- Rate limits: if a call fails with HTTP 429, wait a minute or switch provider.
