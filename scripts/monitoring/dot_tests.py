"""Local, single-flight test handoff. Queue entries never contain commands."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import uuid
ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / ".tmp" / "dot-tests"
SUITES = {"ping": None, "p0": [], "p1": ["--p1"]}

def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)

def fingerprint():
    if git("branch", "--show-current").strip() != b"main":
        raise RuntimeError("Expected local main")
    head = git("rev-parse", "HEAD").strip()
    paths = ["backend", "scripts/monitoring", "scripts/verify.mjs", "package.json", "package-lock.json"]
    digest = hashlib.sha256(head)
    digest.update(git("diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--", *paths))
    for name in sorted(git("ls-files", "-z", "--others", "--exclude-standard", "--", *paths).split(b"\0")):
        if name:
            digest.update(name + b"\0")
            digest.update(hashlib.sha256((ROOT / os.fsdecode(name)).read_bytes()).digest())
    return head.decode() + "/" + digest.hexdigest()

def open_db(readonly=False):
    path = DIRECTORY / "queue.sqlite"
    if readonly:
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    else:
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, suite TEXT, revision TEXT, state TEXT,
            created INTEGER, started INTEGER, finished INTEGER, result TEXT)""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_job ON jobs((1))
                      WHERE state IN ('queued','running')""")
    db.row_factory = sqlite3.Row
    return db

def enqueue(db, suite):
    revision = fingerprint()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running')").fetchone():
            raise SystemExit("Busy. Check status before dispatching again.")
        db.execute("INSERT INTO jobs(id,suite,revision,state,created) VALUES (?,?,?,'queued',?)",  (uuid.uuid4().hex, suite, revision, int(time.time())))

def execute(job):
    if job["revision"] != fingerprint():
        return "stale", "Source changed before pickup"
    flags = SUITES[job["suite"]]
    if flags is None:
        return "acknowledged", "Local Python and queue accessible. No tests run."
    script = Path(__file__).with_name("verify_fabric_p0.py")
    run = subprocess.run([sys.executable, str(script), "--summary", *flags], cwd=ROOT,
                         env=dict(os.environ, PYTHONUTF8="1"), capture_output=True, encoding="utf8",
                         errors="replace")
    summary = re.findall(r"^.*\b\d+ passed\b.*$", run.stdout, re.M)
    logs = re.findall(r"^Exit \d+ \| (.+)$", run.stdout, re.M)
    log = Path(logs[-1]).name if logs else None
    cleaned = "No new test databases remain." in run.stdout
    evidence = json.dumps(dict(exit=run.returncode, summary=summary[-1][:200] if summary else None,  log=log, cleanup=cleaned))
    if job["revision"] != fingerprint():
        return "stale", evidence
    if run.returncode or not summary or not cleaned or not log or not (ROOT / ".tmp" / log).is_file():
        return "failed", evidence
    return "passed", evidence

def work(db):
    with db:
        job = db.execute("""UPDATE jobs SET state='running', started=?
                            WHERE state='queued' RETURNING *""", (int(time.time()),)).fetchone()
    if not job:
        return
    try:
        state, result = execute(job)
    except Exception as exc:
        state, result = "failed", type(exc).__name__
    with db:
        db.execute("UPDATE jobs SET state=?, result=?, finished=? WHERE id=? AND state='running'",  (state, result, int(time.time()), job["id"]))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["status", "work", "enqueue"])
    parser.add_argument("suite", nargs="?", choices=SUITES)
    args = parser.parse_args()
    if (args.action == "enqueue") != bool(args.suite):
        parser.error("Only enqueue requires a suite")
    db = open_db(args.action == "status")
    if args.action == "enqueue":
        enqueue(db, args.suite)
    elif args.action == "work":
        work(db)
    row = db.execute("SELECT * FROM jobs ORDER BY rowid DESC LIMIT 1").fetchone()
    if row:
        data = dict(row)
        if data["state"] == "passed":
            data["current"] = data["revision"] == fingerprint()
        if data["state"] in ("running", "queued"):
            data["age_seconds"] = int(time.time()) - (data["started"] or data["created"])
        print(json.dumps(data))
    else:
        print("idle")
    db.close()
if __name__ == "__main__":
    main()
