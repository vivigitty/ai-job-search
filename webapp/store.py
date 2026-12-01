"""Local storage for the web app: one SQLite file under webapp_data/ (gitignored).

Tables:
  jobs      one row per posting, per profile; status is the application stage
  runs      every model call: provider, model, latency, tokens, success, output
  settings  provider choice, models, keys (local only, never committed)
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "webapp_data"
DB = DATA / "app.db"

STATUSES = ["new", "evaluated", "shortlisted", "applied", "interview", "offer",
            "rejected", "withdrawn", "no_response", "skipped"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  profile TEXT NOT NULL,
  url TEXT,
  title TEXT,
  company TEXT,
  location TEXT,
  posting TEXT NOT NULL,
  guard_verdict TEXT,
  status TEXT NOT NULL DEFAULT 'new',
  score REAL,
  verdict TEXT,
  evaluation TEXT,
  notes TEXT DEFAULT '',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_profile ON jobs(profile);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  profile TEXT NOT NULL,
  job_id INTEGER,
  action TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  ok INTEGER NOT NULL,
  latency_s REAL,
  input_tokens INTEGER,
  output_tokens INTEGER,
  output TEXT,
  error TEXT,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_profile ON runs(profile);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_setting(conn, key: str, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(conn, key: str, value) -> None:
    conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
    conn.commit()


def add_job(conn, profile: str, posting: str, *, url: str = "", guard_verdict: str = "",
            title: str = "", company: str = "") -> int:
    now = time.time()
    cur = conn.execute(
        "INSERT INTO jobs(profile, url, title, company, posting, guard_verdict, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?)", (profile, url, title, company, posting, guard_verdict, now, now))
    conn.commit()
    return cur.lastrowid


def find_job_by_url(conn, profile: str, url: str):
    if not url:
        return None
    return conn.execute("SELECT * FROM jobs WHERE profile=? AND url=?", (profile, url)).fetchone()


def get_job(conn, profile: str, job_id: int):
    return conn.execute("SELECT * FROM jobs WHERE profile=? AND id=?", (profile, job_id)).fetchone()


def jobs(conn, profile: str):
    return conn.execute(
        "SELECT * FROM jobs WHERE profile=? ORDER BY (score IS NULL), score DESC, created_at DESC",
        (profile,)).fetchall()


def update_job(conn, job_id: int, **fields) -> None:
    if not fields:
        return
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
    conn.commit()


def delete_job(conn, profile: str, job_id: int) -> None:
    conn.execute("DELETE FROM jobs WHERE profile=? AND id=?", (profile, job_id))
    conn.commit()


def record_run(conn, profile: str, action: str, provider: str, model: str, *, ok: bool,
               job_id: int | None = None, latency_s=None, input_tokens=None, output_tokens=None,
               output: str = "", error: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO runs(profile, job_id, action, provider, model, ok, latency_s, input_tokens, "
        "output_tokens, output, error, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (profile, job_id, action, provider, model, int(ok), latency_s, input_tokens, output_tokens,
         output, error, time.time()))
    conn.commit()
    return cur.lastrowid


def runs(conn, profile: str, *, job_id: int | None = None, action: str | None = None, limit: int = 50):
    sql, args = "SELECT * FROM runs WHERE profile=?", [profile]
    if job_id is not None:
        sql += " AND job_id=?"
        args.append(job_id)
    if action:
        sql += " AND action=?"
        args.append(action)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


def get_run(conn, profile: str, run_id: int):
    return conn.execute("SELECT * FROM runs WHERE profile=? AND id=?", (profile, run_id)).fetchone()


def dashboard(conn, profile: str) -> dict:
    by_status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) n FROM jobs WHERE profile=? GROUP BY status", (profile,))}
    verdicts = {r["verdict"]: r["n"] for r in conn.execute(
        "SELECT verdict, COUNT(*) n FROM jobs WHERE profile=? AND verdict IS NOT NULL GROUP BY verdict",
        (profile,))}
    providers = conn.execute(
        "SELECT provider, model, COUNT(*) n, SUM(ok) ok, AVG(CASE WHEN ok THEN latency_s END) latency, "
        "AVG(CASE WHEN ok THEN input_tokens END) tin, AVG(CASE WHEN ok THEN output_tokens END) tout "
        "FROM runs WHERE profile=? GROUP BY provider, model ORDER BY n DESC", (profile,)).fetchall()
    actions = {r["action"]: r["n"] for r in conn.execute(
        "SELECT action, COUNT(*) n FROM runs WHERE profile=? GROUP BY action", (profile,))}
    total = sum(by_status.values())
    return {"total": total, "by_status": by_status, "verdicts": verdicts,
            "providers": providers, "actions": actions}
