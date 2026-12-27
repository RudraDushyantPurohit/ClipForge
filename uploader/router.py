"""Route prepared videos and record each destination's upload result."""

import hashlib
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path


class UploadRejected(ValueError):
    """The adapter knows the video was not created."""

    def __init__(self, message, reason=""):
        super().__init__(message)
        self.reason = reason


class UploadUncertain(RuntimeError):
    """The destination may already have received the video."""


@dataclass(frozen=True)
class UploadRequest:
    video_path: Path
    title: str
    description: str
    tags: tuple[str, ...] = ()
    privacy: str = "private"
    publish_at: str = ""
    thumbnail_path: Path | None = None
    is_short: bool = False
    made_for_kids: bool = False
    contains_synthetic_media: bool = False
    expected_digest: str = ""


@dataclass(frozen=True)
class UploadResult:
    status: str
    video_id: str = ""
    url: str = ""
    privacy: str = ""
    message: str = ""
    reason: str = ""
    synthetic_media_requested: bool | None = None
    synthetic_media_echoed: bool | None = None

    @property
    def disclosure_message(self):
        if self.synthetic_media_requested is None:
            return "AI use setting unknown for this receipt."
        if self.synthetic_media_echoed is None:
            return "YouTube did not echo the AI use setting. Check YouTube Studio."
        if self.synthetic_media_echoed != self.synthetic_media_requested:
            return "YouTube echoed a different AI use setting. Check YouTube Studio."
        setting = "Yes" if self.synthetic_media_echoed else "No"
        return f"YouTube confirmed AI use: {setting} at upload."


def ensure_receipts(db, *, upgrade=False):
    db.execute("""CREATE TABLE IF NOT EXISTS uploads (
        platform TEXT, destination TEXT, digest TEXT,
        status TEXT, video_id TEXT DEFAULT '', url TEXT DEFAULT '',
        privacy TEXT DEFAULT '', message TEXT DEFAULT '', accepted_at INTEGER,
        synthetic_media_requested INTEGER, synthetic_media_echoed INTEGER,
        PRIMARY KEY (platform, destination, digest))""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(uploads)")}
    if "accepted_at" not in columns:
        raise UploadRejected("Migrate existing upload receipts before using YouTube publication.")
    if upgrade:
        for name in ("synthetic_media_requested", "synthetic_media_echoed"):
            if name not in columns:
                db.execute(f"ALTER TABLE uploads ADD COLUMN {name} INTEGER")


def read_receipt(db, key):
    query = db.execute("""SELECT * FROM uploads
        WHERE platform=? AND destination=? AND digest=?""", key)
    row = query.fetchone()
    if row is None:
        return None
    record = dict(zip((column[0] for column in query.description), row))
    requested = record.get("synthetic_media_requested")
    echoed = record.get("synthetic_media_echoed")
    return UploadResult(record["status"], record["video_id"], record["url"], record["privacy"], record["message"],
                        synthetic_media_requested=None if requested is None else bool(requested),
                        synthetic_media_echoed=None if echoed is None else bool(echoed))


class UploadRouter:
    def __init__(self, adapters, receipt_path: Path):
        self.adapters = adapters
        self.receipt_path = receipt_path

    def publish(self, requests, on_progress=None):
        """Publish to each selected platform, reporting progress as (platform, percent)."""
        results = {}
        for platform, request in requests.items():
            adapter = self.adapters.get(platform)
            if adapter is None:
                results[platform] = UploadResult("failed", message=f"Unknown upload platform: {platform}")
                continue
            progress = (lambda percent: on_progress(platform, percent)) if on_progress else None
            results[platform] = self._publish(platform, adapter, request, progress)
        return results

    def _publish(self, platform, adapter, request, progress):
        if not adapter.destination_id:
            return UploadResult("failed", message=f"Configure the destination channel for {platform}.")
        digest = hashlib.sha256()
        with tempfile.TemporaryDirectory(prefix="clipforge-upload-") as directory:
            snapshot = Path(directory) / request.video_path.name
            try:
                with request.video_path.open("rb") as video, snapshot.open("wb") as copy:
                    before = os.fstat(video.fileno())
                    for chunk in iter(lambda: video.read(1024 * 1024), b""):
                        digest.update(chunk)
                        copy.write(chunk)
                    after = os.fstat(video.fileno())
            except OSError:
                return UploadResult("failed", message="Could not prepare the video file for upload.")
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or not after.st_size:
                return UploadResult("failed", message="Choose a finished, nonempty video file.")

            if request.expected_digest and digest.hexdigest() != request.expected_digest:
                return UploadResult("failed", message="Video changed since review.")
            key = (platform, adapter.destination_id, digest.hexdigest())
            return self._publish_snapshot(key, adapter, replace(request, video_path=snapshot), progress)

    def _publish_snapshot(self, key, adapter, request, progress):
        self.receipt_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.receipt_path)) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                try:
                    ensure_receipts(db, upgrade=True)
                except UploadRejected as error:
                    return UploadResult("failed", message=str(error))
                claim = db.execute("""INSERT OR IGNORE INTO uploads
                    (platform, destination, digest, status, synthetic_media_requested)
                    VALUES (?, ?, ?, 'in_progress', ?)""", (*key, request.contains_synthetic_media))
                if not claim.rowcount:
                    saved = read_receipt(db, key)
                    if saved.status == "in_progress":
                        return UploadResult("in_progress", message=(
                            "An upload was already started. Check YouTube Studio before retrying."
                        ))
                    return saved

            try:
                result = adapter.upload(request, on_progress=progress)
            except UploadRejected as error:
                with db:
                    db.execute("DELETE FROM uploads WHERE platform = ? AND destination = ? AND digest = ?", key)
                return UploadResult("failed", message=str(error), reason=error.reason)
            except UploadUncertain as error:
                result = UploadResult("uncertain", message=str(error))

            result = replace(result, synthetic_media_requested=request.contains_synthetic_media)
            with db:
                db.execute("""UPDATE uploads SET status=?, video_id=?, url=?, privacy=?, message=?, accepted_at=?,
                    synthetic_media_requested=?, synthetic_media_echoed=?
                    WHERE platform=? AND destination=? AND digest=?""",
                           (result.status, result.video_id, result.url, result.privacy, result.message,
                            int(time.time()) if result.video_id else None, result.synthetic_media_requested,
                            result.synthetic_media_echoed, *key))
            if result.video_id and request.thumbnail_path and hasattr(adapter, "set_thumbnail"):
                try:
                    adapter.set_thumbnail(request, result.video_id)
                except (UploadRejected, UploadUncertain) as error:
                    result = replace(result, message=" ".join(filter(None, (result.message, str(error)))))
                    with db:
                        db.execute("UPDATE uploads SET message = ? WHERE platform = ? AND destination = ? AND digest = ?",
                                   (result.message, *key))
            if result.video_id and progress:
                progress(100)
            return result
