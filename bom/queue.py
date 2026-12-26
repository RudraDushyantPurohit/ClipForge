"""Durable report decisions and checkpoints for one Beat Or Miss channel."""

import fcntl
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from .calendar import PACIFIC, windows

ROOT = Path("output/bom")
ACTIVE = ("approved", "waiting", "rendering", "rendered", "audited")
SUBMITTED = ("submitting", "submitted", "published")


def report_id(value):
    key = value.lower()
    if not re.fullmatch(r"[a-z]{1,5}-q[1-4]-fy20\d{2}", key):
        raise ValueError("Use a report ID such as mu-q1-fy2027")
    return key


def now():
    return datetime.now(PACIFIC).replace(microsecond=0)


@contextmanager
def worker():
    # An OS lock is released even if Atlas restarts mid-render.
    with (ROOT / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("BOM is busy. Recheck the queue after this run.") from None
        yield


def connect():
    ROOT.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(ROOT / "queue.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS reports (
        id TEXT PRIMARY KEY, day TEXT NOT NULL, session TEXT NOT NULL,
        rank INTEGER NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'proposed',
        priority INTEGER, approval TEXT, approved_at TEXT, due INTEGER NOT NULL,
        note TEXT DEFAULT '', digest TEXT, audit TEXT, video_id TEXT, url TEXT
    )""")
    if "video_id" not in {row[1] for row in db.execute("PRAGMA table_info(reports)")}:
        db.close()
        raise ValueError("Migrate the BOM queue before using the new publisher.")
    return db


def get(db, key):
    row = db.execute("SELECT * FROM reports WHERE id=?", (report_id(key),)).fetchone()
    if not row:
        raise ValueError(f"Unknown report {key}")
    return row


def propose(db, key, day, session, rank, reason):
    start = windows(day)[session]
    with db:
        db.execute("""INSERT INTO reports(id,day,session,rank,reason,due) VALUES(?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET day=excluded.day, session=excluded.session,
            rank=excluded.rank, reason=excluded.reason,
            due=CASE WHEN reports.day!=excluded.day OR reports.session!=excluded.session
                     THEN excluded.due ELSE reports.due END
            WHERE reports.status IN ('proposed','approved','waiting','cancelled')""",
                   (report_id(key), day.isoformat(), session, rank, reason, int(start.timestamp())))


def decide(db, action, keys, reference=None):
    if action == "approve" and not (reference and reference.strip()):
        raise ValueError("Approval needs an explicit T3 user reply reference")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if action == "prioritize":
            db.execute("UPDATE reports SET priority=NULL WHERE priority IS NOT NULL")
        for index, key in enumerate(keys, 1):
            row = get(db, key)
            if row["status"] in SUBMITTED:
                raise ValueError(f"{key} already reached submission. Reconcile its receipt.")
            if action == "approve":
                if row["status"] in ACTIVE:
                    continue
                if row["approval"] == reference:
                    raise ValueError("The user cancelled this approval. A new reply is required.")
                db.execute("""UPDATE reports SET status='approved', approval=?, approved_at=?,
                              note='', audit=NULL, digest=NULL WHERE id=?""",
                           (reference, now().isoformat(), key))
            elif action == "cancel":
                db.execute("UPDATE reports SET status='cancelled', priority=NULL WHERE id=?", (key,))
            elif action == "prioritize":
                db.execute("UPDATE reports SET priority=? WHERE id=?", (index, key))
            else:
                raise ValueError("Invalid decision")


def require_due(row):
    if row["status"] not in ACTIVE or not row["approval"]:
        raise ValueError(f"{row['id']} is {row['status']}. Expected an approved report.")
    if row["due"] > now().timestamp():
        raise ValueError("Report is not due yet")


def checkpoint(db, row, status, **fields):
    # Reject stale writes if a user cancels or changes the event during a long step.
    with db:
        assignments = ", ".join(f"{name}=?" for name in fields)
        cursor = db.execute(f"""UPDATE reports SET status=?, {assignments}
            WHERE id=? AND status=? AND approved_at IS ? AND due=?""",
                            (status, *fields.values(), row["id"], row["status"],
                             row["approved_at"], row["due"]))
        if cursor.rowcount != 1:
            raise ValueError("Report changed. Reload its current state.")


def defer(db, row, reason):
    require_due(row)
    current = now()
    retry = current + timedelta(minutes=30 if 4 <= current.hour < 20 else 120)
    status = row["status"] if row["status"] in ("rendered", "audited") else "waiting"
    checkpoint(db, row, status, due=int(retry.timestamp()), note=reason)


def pending(db):
    return db.execute("""SELECT * FROM reports WHERE status NOT IN ('cancelled','published')
        ORDER BY priority IS NULL, priority, rank, day, id""").fetchall()


def handover(db):
    current = now()
    lines = ["# BOM handover", "", f"Updated {current:%F %T %Z}"]
    wake = []
    for row in pending(db):
        due = datetime.fromtimestamp(row["due"], PACIFIC)
        if row["status"] == "proposed" and due.date() < current.date():
            continue
        if row["status"] in ACTIVE:
            wake.append(max(current, due))
        if row["status"] == "submitted" or (
            row["status"] == "submitting" and row["note"] == "Reconcile existing receipt before any retry"
        ):
            wake.append(current + timedelta(minutes=30))
        detail = row["note"] or row["reason"]
        lines.append(f"- {row['id']} | {row['status']} | {due:%F %R %Z} {row['session']} | {detail}")
    if wake:
        lines.append(f"- Next work due {min(wake).isoformat()}")
    for row in db.execute("SELECT id,url FROM reports WHERE status='published' ORDER BY day DESC LIMIT 3"):
        lines.append(f"- {row['id']} | published | {row['url']}")
    return "\n".join(lines) + "\n"
