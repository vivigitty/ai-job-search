"""Job search web app powered by free-tier or local models (Gemini, Groq, xAI Grok, Ollama).

Run from the repository root:

    python -m webapp            (Windows, or wherever `python` is Python 3)
    python3 -m webapp           (macOS / Linux)

then open http://127.0.0.1:5000. The app listens on this computer only.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_from_directory, url_for)

from . import latex, llm, prompts, store
from . import profiles as profiles_mod
from .profiles import ROOT

sys.path.insert(0, str(ROOT / "tools"))
import posting_guard  # noqa: E402  (repo tool: strips hidden text, flags injected instructions)

OUTPUT = store.DATA / "output"
RANK_BATCH = 8           # postings scored per "Rank" click, to stay inside free-tier limits
PAUSE_BETWEEN_CALLS = {"gemini": 4.0, "groq": 2.0, "xai": 0.5, "ollama": 0.0}
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)  # new per start: only guards this session's forms
CSRF_TOKEN = secrets.token_urlsafe(32)


# ---------------------------------------------------------------- request plumbing

@app.before_request
def _guard():
    # Only answer requests addressed to this machine by name (blocks DNS-rebinding),
    # and only accept form posts that carry this run's token (blocks other sites
    # in the same browser from triggering actions or changing settings).
    host = request.host or ""
    host = host[:host.find("]") + 1] if host.startswith("[") else host.split(":")[0]
    if host not in ALLOWED_HOSTS:
        abort(403)
    if request.method == "POST" and request.form.get("csrf") != CSRF_TOKEN:
        abort(403)
    g.db = store.connect()
    ids = profiles_mod.list_ids()
    chosen = request.cookies.get("profile")
    g.profile_id = chosen if chosen in ids else (profiles_mod.active_id() if profiles_mod.active_id() in ids else ids[0])


@app.teardown_request
def _close(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@app.context_processor
def _globals():
    return {
        "csrf": CSRF_TOKEN,
        "profile_ids": profiles_mod.list_ids(),
        "profile_id": g.get("profile_id"),
        "providers": llm.PROVIDERS,
        "provider_cfg": provider_config(),
        "statuses": store.STATUSES,
    }


@app.template_filter("fromjson")
def _fromjson(value):
    try:
        return json.loads(value) if value else {}
    except (TypeError, ValueError):
        return {}


@app.template_filter("ago")
def _ago(ts):
    if not ts:
        return ""
    d = time.time() - ts
    for unit, s in (("d", 86400), ("h", 3600), ("m", 60)):
        if d >= s:
            return f"{int(d // s)}{unit} ago"
    return "just now"


# ---------------------------------------------------------------- settings / providers

def provider_config() -> dict:
    cfg = store.get_setting(g.db, "providers", {}) if g.get("db") else {}
    out = {"active": cfg.get("active", "gemini")}
    for name, spec in llm.PROVIDERS.items():
        p = cfg.get(name, {})
        key = p.get("api_key") or (os.environ.get(spec["key_env"], "") if spec["key_env"] else "")
        out[name] = {
            "model": p.get("model") or spec["default_model"],
            "base_url": p.get("base_url") or ("" if name != "ollama" else os.environ.get("OLLAMA_HOST", "")),
            "api_key": key,
            "configured": bool(key) or not spec["needs_key"],
            "key_from_env": bool(spec["key_env"] and not p.get("api_key") and os.environ.get(spec["key_env"])),
        }
    return out


def call(action: str, system: str, user: str, *, want_json: bool, provider: str | None = None,
         job_id: int | None = None):
    """Run one model call with the chosen provider and record it for the dashboard."""
    cfg = provider_config()
    name = provider or cfg["active"]
    p = cfg[name]
    try:
        res = llm.complete(name, p["model"], system, user, api_key=p["api_key"],
                           base_url=p["base_url"], want_json=want_json)
        parsed = llm.parse_json(res.text) if want_json else None
    except llm.LLMError as exc:
        store.record_run(g.db, g.profile_id, action, name, p["model"], ok=False, job_id=job_id, error=str(exc))
        raise
    run_id = store.record_run(g.db, g.profile_id, action, name, p["model"], ok=True, job_id=job_id,
                              latency_s=round(res.latency_s, 2), input_tokens=res.input_tokens,
                              output_tokens=res.output_tokens,
                              output=json.dumps(parsed) if parsed is not None else res.text)
    return (parsed if want_json else res.text), run_id


def current_profile():
    try:
        prof = profiles_mod.load(g.profile_id)
    except KeyError:
        abort(404)
    if prof.is_template:
        flash("This profile is still the blank template. Fill it in first (run /setup in Claude Code, "
              "or edit the files under profiles/<id>/tracked/).", "warn")
    return prof


@app.route("/profile", methods=["POST"])
def choose_profile():
    pid = request.form.get("profile", "")
    resp = redirect(request.form.get("next") or url_for("dashboard"))
    if pid in profiles_mod.list_ids():
        resp.set_cookie("profile", pid, samesite="Strict", httponly=True)
    return resp


@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        cfg = store.get_setting(g.db, "providers", {})
        cfg["active"] = request.form.get("active") if request.form.get("active") in llm.PROVIDERS else "gemini"
        for name in llm.PROVIDERS:
            p = cfg.setdefault(name, {})
            p["model"] = request.form.get(f"{name}_model", "").strip()
            base = request.form.get(f"{name}_base_url", "").strip()
            if base and not re.match(r"^https?://[\w.\-]+(:\d+)?/?$", base):
                flash(f"Ignored the {name} address: give just a scheme, host and port.", "warn")
                base = p.get("base_url", "")
            p["base_url"] = base
            key = request.form.get(f"{name}_api_key", "").strip()
            if key == "__clear__":
                p["api_key"] = ""
            elif key:
                p["api_key"] = key
        store.set_setting(g.db, "providers", cfg)
        flash("Settings saved.", "ok")
        return redirect(url_for("settings"))
    return render_template("settings.html", models=None, engines=latex.engines())


@app.route("/settings/models/<name>", methods=["POST"])
def list_models(name):
    if name not in llm.PROVIDERS:
        abort(404)
    p = provider_config()[name]
    try:
        models = llm.list_models(name, api_key=p["api_key"], base_url=p["base_url"])
    except llm.LLMError as exc:
        flash(f"{llm.PROVIDERS[name]['label']}: {exc}", "error")
        return redirect(url_for("settings"))
    return render_template("settings.html", models={"name": name, "items": models}, engines=latex.engines())


# ---------------------------------------------------------------- dashboard

@app.route("/")
def dashboard():
    data = store.dashboard(g.db, g.profile_id)
    jobs = store.jobs(g.db, g.profile_id)
    top = [j for j in jobs if j["score"] is not None][:8]
    recent = store.runs(g.db, g.profile_id, limit=12)
    return render_template("dashboard.html", data=data, top=top, recent=recent)


# ---------------------------------------------------------------- jobs

def fetch_posting(url: str) -> tuple[str, str]:
    """Fetch with the repo's fetch_page.py (robots.txt enforced, public hosts only),
    then clean and screen with posting_guard."""
    fd, tmp = tempfile.mkstemp(prefix="webapp_fetch_", suffix=".html")
    os.close(fd)
    try:
        proc = subprocess.run([sys.executable, str(ROOT / "tools" / "fetch_page.py"), url, "--out", tmp],
                              capture_output=True, text=True, timeout=90, encoding="utf-8", errors="replace")
        raw = Path(tmp).read_text(encoding="utf-8", errors="replace") if proc.returncode == 0 else ""
    finally:
        Path(tmp).unlink(missing_ok=True)
    if not raw:
        reason = (proc.stdout + proc.stderr).strip().splitlines()
        raise ValueError(reason[-1] if reason else "fetch failed")
    text, findings = posting_guard.guard(raw, "auto")
    return text, findings.get("verdict", "")


@app.route("/jobs")
def jobs():
    return render_template("jobs.html", jobs=store.jobs(g.db, g.profile_id))


@app.route("/jobs/add", methods=["POST"])
def add_jobs():
    added = 0
    for url in [u.strip() for u in request.form.get("urls", "").splitlines() if u.strip()]:
        if not re.match(r"^https?://", url):
            flash(f"Skipped (not a web address): {url}", "warn")
            continue
        if store.find_job_by_url(g.db, g.profile_id, url):
            flash(f"Already added: {url}", "warn")
            continue
        try:
            text, verdict = fetch_posting(url)
        except (ValueError, subprocess.TimeoutExpired, OSError) as exc:
            flash(f"Could not fetch {url}: {exc}. Paste the posting text instead.", "error")
            continue
        store.add_job(g.db, g.profile_id, text[:40000], url=url, guard_verdict=verdict)
        added += 1
    pasted = request.form.get("text", "").strip()
    if pasted:
        for block in [b.strip() for b in re.split(r"\n-{3,}\n", pasted) if b.strip()]:
            text, findings = posting_guard.guard(block, "text")
            store.add_job(g.db, g.profile_id, text[:40000], url=request.form.get("text_url", "").strip(),
                          guard_verdict=findings.get("verdict", ""))
            added += 1
    if added:
        flash(f"Added {added} posting(s). Evaluate them one by one, or use Rank to score the new ones.", "ok")
    return redirect(url_for("jobs"))


def _job_or_404(job_id):
    job = store.get_job(g.db, g.profile_id, job_id)
    if job is None:
        abort(404)
    return job


def _job_dir(job_id: int) -> Path:
    d = OUTPUT / g.profile_id / f"job{job_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


@app.route("/jobs/<int:job_id>")
def job(job_id):
    j = _job_or_404(job_id)
    d = OUTPUT / g.profile_id / f"job{job_id}"
    files = sorted(p.name for p in d.iterdir()) if d.is_dir() else []
    checks = json.loads((d / "checks.json").read_text(encoding="utf-8")) if (d / "checks.json").is_file() else None
    evals = [r for r in store.runs(g.db, g.profile_id, job_id=job_id, limit=100) if r["action"] in ("evaluate", "compare")]
    comparison = []
    for r in evals:
        row = {"run": r, "eval": None}
        if r["ok"]:
            try:
                row["eval"] = prompts.normalise_evaluation(json.loads(r["output"]))
            except (TypeError, ValueError):
                pass
        comparison.append(row)
    other_runs = [r for r in store.runs(g.db, g.profile_id, job_id=job_id, limit=100) if r["action"] not in ("evaluate", "compare")]
    prep = d / "interview_prep.md"
    interview_text = prep.read_text(encoding="utf-8") if prep.is_file() else ""
    return render_template("job.html", job=j, evaluation=_fromjson(j["evaluation"]), files=files,
                           checks=checks, comparison=comparison, other_runs=other_runs,
                           interview_text=interview_text)


def _evaluate(job_row, provider=None, action="evaluate"):
    prof = current_profile()
    system, user = prompts.evaluate(prof, job_row["posting"])
    data, _ = call(action, system, user, want_json=True, provider=provider, job_id=job_row["id"])
    return prompts.normalise_evaluation(data)


def _save_evaluation(job_row, ev):
    fields = {"evaluation": json.dumps(ev), "score": ev["overall"], "verdict": ev["verdict"],
              "title": job_row["title"] or str(ev.get("title", ""))[:200],
              "company": job_row["company"] or str(ev.get("company", ""))[:200],
              "location": str(ev.get("location", ""))[:200]}
    if job_row["status"] == "new":
        fields["status"] = "evaluated"
    store.update_job(g.db, job_row["id"], **fields)


@app.route("/jobs/<int:job_id>/evaluate", methods=["POST"])
def evaluate(job_id):
    j = _job_or_404(job_id)
    try:
        _save_evaluation(j, _evaluate(j))
        flash("Evaluation done.", "ok")
    except llm.LLMError as exc:
        flash(f"Evaluation failed: {exc}", "error")
    return redirect(url_for("job", job_id=job_id))


@app.route("/jobs/<int:job_id>/compare", methods=["POST"])
def compare(job_id):
    j = _job_or_404(job_id)
    cfg = provider_config()
    chosen = [n for n in llm.PROVIDERS if request.form.get(n) and cfg[n]["configured"]]
    if not chosen:
        flash("Tick at least one provider that has a key (or Ollama).", "warn")
    for n in chosen:
        try:
            _evaluate(j, provider=n, action="compare")
        except llm.LLMError as exc:
            flash(f"{llm.PROVIDERS[n]['label']}: {exc}", "error")
    return redirect(url_for("job", job_id=job_id) + "#compare")


@app.route("/rank", methods=["POST"])
def rank():
    pending = [j for j in store.jobs(g.db, g.profile_id) if j["status"] == "new"][:RANK_BATCH]
    if not pending:
        flash("Nothing new to rank. Add postings first.", "warn")
        return redirect(url_for("jobs"))
    provider = provider_config()["active"]
    done = 0
    for i, j in enumerate(pending):
        if i:
            time.sleep(PAUSE_BETWEEN_CALLS.get(provider, 1.0))
        try:
            _save_evaluation(j, _evaluate(j))
            done += 1
        except llm.LLMError as exc:
            flash(f"Stopped after {done}: {exc}", "error")
            break
    flash(f"Ranked {done} posting(s). Strong and good fits are at the top.", "ok")
    return redirect(url_for("jobs"))


@app.route("/jobs/<int:job_id>/apply", methods=["POST"])
def apply(job_id):
    j = _job_or_404(job_id)
    prof = current_profile()
    ev = _fromjson(j["evaluation"]) or None
    if ev and str(ev.get("verdict", "")).startswith("Fails gate"):
        flash(f"Note: this posting {ev['verdict'].lower()}. Drafting anyway because you asked.", "warn")
    d = _job_dir(job_id)
    checks = {"generated_at": time.time(), "provider": provider_config()["active"], "warnings": []}
    try:
        s, u = prompts.cv(prof, j["posting"], ev)
        cv_data, _ = call("cv", s, u, want_json=True, job_id=job_id)
        time.sleep(PAUSE_BETWEEN_CALLS.get(checks["provider"], 1.0))
        s, u = prompts.letter(prof, j["posting"], ev)
        letter_data, _ = call("cover_letter", s, u, want_json=True, job_id=job_id)
    except llm.LLMError as exc:
        flash(f"Drafting failed: {exc}", "error")
        return redirect(url_for("job", job_id=job_id))

    cv_text = " ".join([str(cv_data.get("profile_statement", ""))]
                       + [f"{c.get('label', '')} {c.get('text', '')}" for c in cv_data.get("competencies") or [] if isinstance(c, dict)]
                       + [str(b) for r in cv_data.get("roles") or [] if isinstance(r, dict) for b in r.get("bullets") or []])
    letter_text = " ".join(str(v) for k, v in letter_data.items() if isinstance(v, str)) + " " + " ".join(
        f"{b.get('label', '')} {b.get('text', '')}" for b in letter_data.get("bullets") or [] if isinstance(b, dict))
    for label, text in (("CV", cv_text), ("Cover letter", letter_text)):
        for n in prompts.invented_numbers(text, prof):
            checks["warnings"].append(f"{label}: the number '{n}' is not in your profile. Check it is true.")
        for phrase in prompts.copied_phrases(text, j["posting"]):
            checks["warnings"].append(f"{label}: copies the posting's phrase \"{phrase}\". Reword it.")
    got = {int(r.get("index")) for r in cv_data.get("roles") or [] if isinstance(r, dict) and str(r.get("index", "")).isdigit()}
    missing = [r.title for i, r in enumerate(prof.roles) if i not in got]
    if missing:
        checks["warnings"].append("CV: the model skipped " + ", ".join(missing) + "; your profile's own bullets were used.")
    checks["keywords_used"] = cv_data.get("keywords_used") or []
    checks["gaps_not_claimed"] = cv_data.get("gaps_not_claimed") or []

    try:
        (d / "cv.tex").write_text(latex.build_cv(prof, cv_data), encoding="utf-8")
    except ValueError as exc:
        flash(f"CV not built: {exc}", "error")
        return redirect(url_for("job", job_id=job_id))
    (d / "cover_letter.tex").write_text(latex.build_letter(prof, letter_data), encoding="utf-8")
    (d / "cv.json").write_text(json.dumps(cv_data, indent=2), encoding="utf-8")
    (d / "cover_letter.json").write_text(json.dumps(letter_data, indent=2), encoding="utf-8")
    for p in (d / "cv.pdf", d / "cover_letter.pdf"):
        p.unlink(missing_ok=True)

    ok, pages, log = latex.compile_cv(d / "cv.tex")
    checks["cv_compile"] = {"ok": ok, "pages": pages, "log": "" if ok else log}
    if ok and pages != 2:
        checks["warnings"].append(f"CV is {pages} page(s), not 2. Ask for a redraft, or trim in Overleaf.")
    ok, pages, log = latex.compile_letter(d / "cover_letter.tex")
    checks["letter_compile"] = {"ok": ok, "pages": pages, "log": "" if ok else log}
    if ok and pages != 1:
        checks["warnings"].append(f"Cover letter is {pages} page(s), not 1. Shorten a paragraph.")
    (d / "checks.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
    flash("CV and cover letter drafted. Read the checks before using them.", "ok")
    return redirect(url_for("job", job_id=job_id) + "#documents")


@app.route("/jobs/<int:job_id>/interview", methods=["POST"])
def interview(job_id):
    j = _job_or_404(job_id)
    prof = current_profile()
    try:
        s, u = prompts.interview(prof, j["posting"], _fromjson(j["evaluation"]) or None)
        text, _ = call("interview", s, u, want_json=False, job_id=job_id)
        (_job_dir(job_id) / "interview_prep.md").write_text(text, encoding="utf-8")
        flash("Interview prep ready.", "ok")
    except llm.LLMError as exc:
        flash(f"Interview prep failed: {exc}", "error")
    return redirect(url_for("job", job_id=job_id) + "#interview")


@app.route("/jobs/<int:job_id>/status", methods=["POST"])
def set_status(job_id):
    _job_or_404(job_id)
    status = request.form.get("status")
    if status not in store.STATUSES:
        abort(400)
    store.update_job(g.db, job_id, status=status, notes=request.form.get("notes", "")[:4000])
    flash(f"Status set to {status.replace('_', ' ')}.", "ok")
    return redirect(url_for("job", job_id=job_id))


@app.route("/jobs/<int:job_id>/delete", methods=["POST"])
def delete(job_id):
    _job_or_404(job_id)
    store.delete_job(g.db, g.profile_id, job_id)
    flash("Posting deleted.", "ok")
    return redirect(url_for("jobs"))


@app.route("/jobs/<int:job_id>/files/<name>")
def job_file(job_id, name):
    _job_or_404(job_id)
    if name not in {"cv.tex", "cv.pdf", "cover_letter.tex", "cover_letter.pdf", "interview_prep.md",
                    "cv.json", "cover_letter.json"}:
        abort(404)
    return send_from_directory(OUTPUT / g.profile_id / f"job{job_id}", name,
                               as_attachment=request.args.get("download") == "1")


@app.route("/runs/<int:run_id>")
def run(run_id):
    r = store.get_run(g.db, g.profile_id, run_id)
    if r is None:
        abort(404)
    return render_template("run.html", run=r)


# ---------------------------------------------------------------- upskill

@app.route("/upskill", methods=["GET", "POST"])
def upskill():
    evaluated = [j for j in store.jobs(g.db, g.profile_id) if j["evaluation"]]
    counts = Counter()
    for j in evaluated:
        for gap in {str(x).strip().rstrip(".").lower() for x in _fromjson(j["evaluation"]).get("gaps", [])}:
            if gap:
                counts[gap] += 1
    gap_counts = counts.most_common(25)
    path = store.DATA / "output" / g.profile_id / "upskill.md"
    if request.method == "POST":
        if not evaluated:
            flash("Evaluate some postings first; the plan is built from their gaps.", "warn")
        else:
            try:
                s, u = prompts.upskill(current_profile(), gap_counts, len(evaluated))
                text, _ = call("upskill", s, u, want_json=False)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                flash("Learning plan updated.", "ok")
            except llm.LLMError as exc:
                flash(f"Upskill failed: {exc}", "error")
        return redirect(url_for("upskill"))
    plan = path.read_text(encoding="utf-8") if path.is_file() else ""
    return render_template("upskill.html", gap_counts=gap_counts, n_jobs=len(evaluated), plan=plan)


def main():
    port = int(os.environ.get("PORT", "5000"))
    print(f"Job search web app: http://127.0.0.1:{port}  (Ctrl+C to stop)")
    app.run(host="127.0.0.1", port=port, debug=False)
