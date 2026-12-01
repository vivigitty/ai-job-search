"""Tests for the free-model web app (webapp/).

No network and no real model: llm.complete is replaced by a fake that returns
canned answers, and the provider request formats are checked against a local
mock HTTP server. Profiles come from a temporary directory, never from a real
candidate's data. Skipped when Flask is not installed.
"""
import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

try:
    import flask  # noqa: F401
except ImportError:  # pragma: no cover
    flask = None

REPO = Path(__file__).resolve().parent.parent
SKILL = ".claude/skills/job-application-assistant"

CANDIDATE = """# Candidate Profile

## Identity
- **Name:** Jane Example, PhD
- **Location:** Aarhus, Denmark
- **Phone:** +45 1234 5678
- **Email:** jane@example.org
- **LinkedIn:** https://www.linkedin.com/in/jane-example/

### Languages
| Language | Level | Notes |
|----------|-------|-------|
| English | C2 | |

## Education

| Degree | Period | Institution | Key Topics |
|--------|--------|-------------|------------|
| PhD Physics | 2010 - 2014 | Aarhus University | Waves |

## Professional Experience

### Data Lead - Acme & Co (2019 - Present)
Aarhus, Denmark (hybrid)
- Led a team of 12 engineers
- Cut costs by 30% with a cloud migration

### Analyst - Beta Corp (2014 - 2019)
Copenhagen, Denmark
- Built 40 dashboards
"""

CLAUDE_MD = """# Job Application Assistant for Jane Example

## Candidate Profile
- **Name:** Jane Example
- Target: data leadership roles in Aarhus. Salary floor 900k DKK.

## Repo Structure
- cv/
"""

EVAL_JSON = {
    "title": "Head of Data", "company": "Gamma", "location": "Aarhus",
    "salary_stated": "", "gates": {"eligibility": "PASS", "language": "PASS", "location": "PASS",
                                    "salary": "UNKNOWN", "seniority": "PASS"},
    "gate_notes": "", "scores": {"technical": 80, "experience": 70, "behavioral": 60, "career": 90},
    "score_notes": {}, "strengths": ["led a team"], "gaps": ["Kubernetes"], "keywords": ["SQL"],
    "recommendation": "Apply.",
}
CV_JSON = {
    "profile_statement": "Data lead with a 30% cost cut & 99 invented wins.",
    "competencies": [{"label": "Leadership", "text": "team of 12 {\\evil}"}],
    "roles": [{"index": 0, "bullets": ["Led a team of 12 engineers", "drive data strategy across the whole group"]}],
    "keywords_used": ["SQL"], "gaps_not_claimed": ["Kubernetes"],
}
LETTER_JSON = {"greeting": "Dear Hiring Manager,", "opening": "I am applying.", "body": "Body.",
               "bullets": [{"label": "Teams", "text": "Led 12 engineers"}],
               "company_paragraph": "Gamma builds tools.", "fit_paragraph": "I listen."}
POSTING = "Head of Data at Gamma in Aarhus. You will drive data strategy across the whole group. SQL required."


def fake_complete(provider, model, system, user, **kw):
    from webapp import llm
    if "two-page CV" in system:
        text = json.dumps(CV_JSON)
    elif "cover letter" in system:
        text = json.dumps(LETTER_JSON)
    elif "evaluates job postings" in system:
        text = "```json\n" + json.dumps(EVAL_JSON) + "\n```"
    else:
        text = "## Plan\n- learn Kubernetes"
    return llm.LLMResult(text, provider, model, 0.5, 100, 50)


@unittest.skipIf(flask is None, "Flask not installed")
class WebAppTest(unittest.TestCase):
    def setUp(self):
        from webapp import app as app_mod, profiles, store
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        tracked = root / "profiles" / "jane" / "tracked"
        (tracked / SKILL).mkdir(parents=True)
        (tracked / SKILL / "01-candidate-profile.md").write_text(CANDIDATE, encoding="utf-8")
        (tracked / "CLAUDE.md").write_text(CLAUDE_MD, encoding="utf-8")
        (tracked / "cv").mkdir()
        (tracked / "cv" / "main_example.tex").write_text(
            (REPO / "cv" / "main_example.tex").read_text(encoding="utf-8"), encoding="utf-8")
        patches = [
            mock.patch.object(profiles, "PROFILES", root / "profiles"),
            mock.patch.object(store, "DATA", root / "data"),
            mock.patch.object(store, "DB", root / "data" / "app.db"),
            mock.patch.object(app_mod, "OUTPUT", root / "data" / "output"),
            mock.patch("webapp.llm.complete", side_effect=fake_complete),
            mock.patch.dict(app_mod.PAUSE_BETWEEN_CALLS, {"gemini": 0, "groq": 0, "xai": 0, "ollama": 0}),
            mock.patch("webapp.latex.shutil.which", return_value=None),  # no LaTeX in tests
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.app_mod = app_mod
        self.client = app_mod.app.test_client()
        self.csrf = app_mod.CSRF_TOKEN
        self.root = root

    def post(self, url, **data):
        data.setdefault("csrf", self.csrf)
        return self.client.post(url, data=data, base_url="http://127.0.0.1:5000")

    def get(self, url):
        return self.client.get(url, base_url="http://127.0.0.1:5000")

    def test_security_guards(self):
        self.assertEqual(self.client.get("/", base_url="http://evil.example:5000").status_code, 403)
        self.assertEqual(self.post("/settings", csrf="wrong").status_code, 403)
        self.assertEqual(self.get("/").status_code, 200)

    def test_full_workflow(self):
        self.post("/settings", active="ollama", ollama_model="test-model")
        r = self.post("/jobs/add", text=POSTING)
        self.assertEqual(r.status_code, 302)
        r = self.post("/rank")
        self.assertEqual(r.status_code, 302)
        page = self.get("/jobs/1").get_data(as_text=True)
        # Weighted score is computed by the app: 80*.3 + 70*.25 + 60*.15 + 90*.3 = 77.5
        self.assertIn("77.5", page)
        self.assertIn("Strong Fit", page)

        self.post("/jobs/1/compare", ollama="on")
        self.assertIn("Run comparison", self.get("/jobs/1").get_data(as_text=True))

        self.post("/jobs/1/apply")
        out = self.root / "data" / "output" / "jane" / "job1"
        cv = (out / "cv.tex").read_text(encoding="utf-8")
        self.assertIn(r"\name{Jane}{Example}", cv)
        self.assertIn(r"Acme \& Co", cv)               # title/employer from the profile, escaped
        self.assertIn(r"\{\textbackslash{}evil\}", cv)  # model text cannot inject LaTeX
        self.assertIn("Copenhagen", cv)                 # skipped role falls back to profile bullets
        checks = json.loads((out / "checks.json").read_text(encoding="utf-8"))
        warnings = " ".join(checks["warnings"])
        self.assertIn("'99'", warnings)                 # invented number caught
        self.assertIn("drive data strategy across the whole group", warnings)  # echo caught
        self.assertIn("Beta Corp", (out / "cover_letter.tex").read_text(encoding="utf-8") + cv)
        self.assertFalse(checks["cv_compile"]["ok"])

        self.post("/jobs/1/interview")
        self.assertTrue((out / "interview_prep.md").is_file())
        self.post("/jobs/1/status", status="applied", notes="sent")
        self.post("/upskill")
        self.assertIn("learn Kubernetes", self.get("/upskill").get_data(as_text=True))
        dash = self.get("/").get_data(as_text=True)
        self.assertIn("test-model", dash)
        self.assertIn("applied", dash)
        self.assertEqual(self.get("/jobs/1/files/../../app.db").status_code, 404)

    def test_settings_rejects_odd_ollama_address(self):
        self.post("/settings", active="ollama", ollama_base_url="http://evil.example/steal?x=1")
        from webapp import store
        cfg = store.get_setting(store.connect(), "providers", {})
        self.assertEqual(cfg["ollama"]["base_url"], "")


class PromptLogicTest(unittest.TestCase):
    def test_score_and_gates(self):
        from webapp import prompts
        ev = prompts.normalise_evaluation(json.loads(json.dumps(EVAL_JSON)))
        self.assertEqual((ev["overall"], ev["verdict"]), (77.5, "Strong Fit"))
        ev["gates"]["salary"] = "fail"
        self.assertEqual(prompts.score(ev)[1], "Fails gate: salary")

    def test_parse_json_variants(self):
        from webapp import llm
        self.assertEqual(llm.parse_json('Sure! {"a": 1} hope that helps'), {"a": 1})
        with self.assertRaises(llm.LLMError):
            llm.parse_json("no json here")

    def test_copied_phrases(self):
        from webapp import prompts
        hits = prompts.copied_phrases("We will drive data strategy across the whole group now", POSTING)
        self.assertEqual(hits, ["will drive data strategy across the whole group"])


class _Mock(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Mock.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        if "generateContent" in self.path:
            out = {"candidates": [{"content": {"parts": [{"text": "{\"ok\": true}"}]}}],
                   "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2}}
        elif self.path == "/api/chat":
            out = {"message": {"content": "hi"}, "prompt_eval_count": 3, "eval_count": 2}
        else:
            out = {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class ProviderFormatTest(unittest.TestCase):
    def setUp(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _Mock)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        _Mock.seen.clear()

    def test_each_provider_request_shape(self):
        from webapp import llm
        r = llm.complete("gemini", "g-model", "sys", "usr", api_key="k", base_url=self.base, want_json=True)
        self.assertEqual((r.text, r.input_tokens), ('{"ok": true}', 3))
        path, headers, body = _Mock.seen[-1]
        self.assertEqual(path, "/models/g-model:generateContent")
        self.assertEqual(headers.get("x-goog-api-key"), "k")
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")

        r = llm.complete("groq", "l-model", "sys", "usr", api_key="k2", base_url=self.base, want_json=True)
        path, headers, body = _Mock.seen[-1]
        self.assertEqual((path, headers.get("authorization"), body["response_format"]),
                         ("/chat/completions", "Bearer k2", {"type": "json_object"}))

        r = llm.complete("ollama", "o-model", "sys", "usr", base_url=self.base, want_json=True)
        path, _, body = _Mock.seen[-1]
        self.assertEqual((path, body["format"], r.output_tokens), ("/api/chat", "json", 2))

    def test_missing_key(self):
        from webapp import llm
        with self.assertRaises(llm.LLMError):
            llm.complete("groq", "m", "s", "u", api_key="")


if __name__ == "__main__":
    unittest.main()
