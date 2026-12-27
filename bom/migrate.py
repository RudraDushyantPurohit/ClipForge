"""Back up and migrate publisher records while uploads are paused."""

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from uploader.router import ensure_receipts
from uploader.youtube import VIDEO_ID, video_id_from_url

from . import production, queue


def backup(db, destination):
    if not destination.exists():
        with tempfile.NamedTemporaryFile(dir=destination.parent) as temporary:
            with closing(sqlite3.connect(temporary.name)) as copy:
                db.backup(copy)
                if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("SQLite backup failed its integrity check.")
            # Link only after validation. Keep the first snapshot on repeat runs.
            os.link(temporary.name, destination)


def trusted_id(record):
    value = record["video_id"] or ""
    linked = video_id_from_url(record["url"])
    if value and (not VIDEO_ID.fullmatch(value) or (linked and linked != value)):
        raise ValueError("Invalid or conflicting historical YouTube IDs.")
    return value or linked


def migrate(archive):
    archive = archive.expanduser().resolve()
    if not archive.exists():
        archive.mkdir(mode=0o700, parents=True)
    if archive.stat().st_mode & 0o077:
        raise ValueError("Use a private archive directory with mode 0700.")
    queue_path = queue.ROOT / "queue.sqlite3"
    uploads_path = production.OUTPUT / "uploads.sqlite3"
    if not queue_path.is_file() and not uploads_path.is_file():
        raise ValueError("No existing publishing databases to migrate.")
    if not queue_path.exists():
        queue.connect().close()
    with queue.worker(), closing(sqlite3.connect(queue_path)) as reports, closing(sqlite3.connect(uploads_path)) as uploads:
        reports.row_factory = uploads.row_factory = sqlite3.Row
        backup(reports, archive / "queue.sqlite3")
        backup(uploads, archive / "uploads.sqlite3")
        wakes = queue.ROOT / "wakes.json"
        if wakes.is_file() and not (archive / wakes.name).exists():
            with (archive / wakes.name).open("xb") as saved:
                saved.write(wakes.read_bytes())
        with reports, uploads:
            reports.execute("BEGIN IMMEDIATE")
            uploads.execute("BEGIN IMMEDIATE")
            upload_columns = {col[1] for col in uploads.execute("PRAGMA table_info(uploads)")}
            if not upload_columns:
                ensure_receipts(uploads)
                upload_columns.add("accepted_at")
            report_columns = {col[1] for col in reports.execute("PRAGMA table_info(reports)")}
            if ("accepted_at" in upload_columns and "provider_id" not in upload_columns
                    and "video_id" in report_columns and "post" not in report_columns):
                ensure_receipts(uploads, upgrade=True)
                return 0, 0, 0

            receipt_rows = uploads.execute("SELECT * FROM uploads").fetchall()
            report_rows = reports.execute("SELECT * FROM reports").fetchall()
            by_digest = {r["digest"]: trusted_id(r) for r in receipt_rows
                         if r["platform"] == "youtube" and r["destination"] == production.CHANNEL}
            report_ids = {}
            for row in report_rows:
                linked = video_id_from_url(row["url"])
                saved = by_digest.get(row["digest"], "")
                current = row["video_id"] if "video_id" in report_columns else None
                values = {value for value in (linked, saved, current) if value}
                if len(values) > 1:
                    raise ValueError(f"Conflicting video IDs for {row['id']}. Reconcile before migration.")
                if row["status"] in queue.SUBMITTED:
                    report_ids[row["id"]] = next(iter(values), "")
                    if report_ids[row["id"]] and row["digest"]:
                        by_digest[row["digest"]] = report_ids[row["id"]]
                if row["status"] == "published" and not report_ids[row["id"]]:
                    raise ValueError(f"Missing YouTube ID for published report {row['id']}.")
            ids = sorted({value for value in by_digest.values() if value} | {v for v in report_ids.values() if v})
            if ids and set(production.channel().videos(ids)) != set(ids):
                raise ValueError("Could not confirm ownership of all historical Beat Or Miss videos.")

            if "accepted_at" not in upload_columns:
                uploads.execute("ALTER TABLE uploads ADD COLUMN accepted_at INTEGER")
            if "provider_id" in upload_columns:
                uploads.execute("ALTER TABLE uploads DROP COLUMN provider_id")
            ensure_receipts(uploads, upgrade=True)
            locked = 0
            for row in receipt_rows:
                if row["platform"] != "youtube":
                    raise ValueError("Unknown receipt platform. Review it before migrating.")
                if row["destination"] != production.CHANNEL and row["video_id"]:
                    # Existing direct uploads to other channels keep their original receipts.
                    continue
                video_id = by_digest.get(row["digest"], "") if row["destination"] == production.CHANNEL else ""
                locked += not bool(video_id)
                if video_id:
                    uploads.execute("""UPDATE uploads SET video_id=?, status='uploaded',
                        url=?, message='' WHERE platform=? AND destination=? AND digest=?""",
                                    (video_id, f"https://www.youtube.com/watch?v={video_id}",
                                     row["platform"], row["destination"], row["digest"]))
                else:
                    uploads.execute("""UPDATE uploads SET status='uncertain', message=?
                        WHERE platform=? AND destination=? AND digest=?""",
                                    ("Historical submission needs YouTube Studio reconciliation.",
                                     row["platform"], row["destination"], row["digest"]))

            for digest, video_id in by_digest.items():
                if video_id:
                    uploads.execute("""INSERT OR IGNORE INTO uploads
                        (platform,destination,digest,status,video_id,url)
                        VALUES ('youtube',?,?,'uploaded',?,?)""",
                                    (production.CHANNEL, digest, video_id, f"https://www.youtube.com/watch?v={video_id}"))

            if "video_id" not in report_columns:
                reports.execute("ALTER TABLE reports ADD COLUMN video_id TEXT")
            if "post" in report_columns:
                reports.execute("ALTER TABLE reports DROP COLUMN post")
            for row in report_rows:
                if row["id"] not in report_ids:
                    continue
                video_id = report_ids[row["id"]]
                if video_id:
                    reports.execute("UPDATE reports SET video_id=?, note=? WHERE id=?",
                                    (video_id, "Historical video ownership verified during migration.", row["id"]))
                else:
                    locked += 1
                    reports.execute("UPDATE reports SET status='submitting', note=? WHERE id=?",
                                    ("Historical submission needs YouTube Studio reconciliation.", row["id"]))
            return len(report_rows), len(receipt_rows), locked


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    try:
        reports, receipts, locked = migrate(args.archive)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Reports reviewed: {reports}. Receipts reviewed: {receipts}. Unresolved records: {locked}.")


if __name__ == "__main__":
    main()
