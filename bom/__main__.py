"""Command interface for the T3 manager. Run from the ClipForge checkout."""

import argparse
import json
import os
import subprocess
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

from . import calendar, queue


def arguments():
    parser = argparse.ArgumentParser(prog="python -m bom")
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("plan", "status", "preflight", "capacity"):
        commands.add_parser(name)
    commands.add_parser("calendar").add_argument("day", type=date.fromisoformat)
    for name in ("approve", "cancel", "prioritize"):
        cmd = commands.add_parser(name)
        cmd.add_argument("keys", nargs="+", type=queue.report_id)
        if name == "approve":
            cmd.add_argument("--ref", required=True, help="T3 user approval message reference")
    for name in ("propose", "defer", "render", "audit", "publish", "verify", "inspect", "import-live", "reconcile"):
        cmd = commands.add_parser(name)
        cmd.add_argument("key", type=queue.report_id)
        if name in ("propose", "import-live"):
            cmd.add_argument("day", type=date.fromisoformat)
            cmd.add_argument("session", choices=("BMO", "AMC"))
        if name == "propose":
            cmd.add_argument("rank", type=int)
        if name in ("propose", "defer"):
            cmd.add_argument("reason")
        if name == "reconcile":
            cmd.add_argument("video_id", help="Video already matched to this submission in YouTube Studio")
        if name == "render":
            cmd.add_argument("--from-step", choices=("research", "script", "visuals", "narration", "video"),
                             default="research")
    return parser.parse_args()


def production_step(db, args):
    os.environ.update(OPENAI_API_KEY="", CODEX_API_KEY="", IMAGEIO_FFMPEG_EXE="/usr/bin/ffmpeg",
                      PATH=f"{Path.home()}/.local/bin:{os.environ['PATH']}")
    from . import production

    if args.action == "preflight":
        production.preflight()
        print("Beat Or Miss, ChatGPT sign-in, CUDA and NVENC verified.")
        return
    if args.action == "import-live":
        _, digest, _ = production.audit(args.key)
        saved = production.receipt(digest)
        if not saved or not saved.video_id:
            raise ValueError("Import requires an existing YouTube video receipt.")
        with db:
            db.execute("""INSERT OR IGNORE INTO reports(id,day,session,rank,reason,due,status,digest,video_id)
                          VALUES(?,?,?,0,'Historical receipt',0,'submitted',?,?)""",
                       (args.key, args.day.isoformat(), args.session, digest, saved.video_id))
    row = queue.get(db, args.key)
    if args.action == "render":
        production.render(db, row, args.from_step)
    elif args.action == "audit":
        production.review(db, row)
    elif args.action == "publish":
        result = production.publish(db, row)
        print(result.disclosure_message)
    elif args.action == "reconcile":
        production.reconcile(db, row, args.video_id)
    elif row["status"] != "published":
        production.verify(db, row)


def run(db, args):
    if args.action == "propose":
        queue.propose(db, args.key, args.day, args.session, args.rank, args.reason)
    elif args.action in ("approve", "prioritize", "cancel"):
        queue.decide(db, args.action, args.keys, getattr(args, "ref", None))
    elif args.action == "inspect":
        report = dict(queue.get(db, args.key))
        if report["status"] in queue.SUBMITTED and report["digest"]:
            from .production import receipt

            saved = receipt(report["digest"])
            if saved:
                report["upload_disclosure"] = {
                    "requested": saved.synthetic_media_requested,
                    "echoed": saved.synthetic_media_echoed,
                    "message": saved.disclosure_message,
                }
        print(json.dumps(report, indent=2))
        return
    elif args.action != "status":
        with queue.worker():
            if args.action == "defer":
                queue.defer(db, queue.get(db, args.key), args.reason)
            else:
                production_step(db, args)


def main():
    args = arguments()
    if args.action == "plan":
        print(json.dumps(calendar.plan(queue.now()), default=str, indent=2))
        return
    if args.action == "capacity":
        from .production import upload_window

        count, allowance, reset = upload_window()
        print(f"Local receipts today: {count}/{allowance}. Next quota day: {reset:%F %R %Z}.")
        print("Estimate only. Other clients and channel limits can reduce availability.")
        return
    if args.action == "calendar":
        print(json.dumps(calendar.discover(args.day), ensure_ascii=False))
        return
    with closing(queue.connect()) as db:
        try:
            run(db, args)
        finally:
            with db:
                db.execute("BEGIN IMMEDIATE")
                summary = queue.handover(db)
                temp = queue.ROOT / "handover.tmp"
                temp.write_text(summary)
                temp.replace(queue.ROOT / "handover.md")
        if args.action != "inspect":
            print(summary)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
