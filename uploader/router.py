"""Route prepared videos and record each destination's upload result."""

import hashlib
import os
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path


class UploadRejected(ValueError):
    """The adapter knows the video was not created."""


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
    provider_id: str = ""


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
                db.execute("""CREATE TABLE IF NOT EXISTS uploads (
                    platform TEXT, destination TEXT, digest TEXT,
                    status TEXT, video_id TEXT DEFAULT '', url TEXT DEFAULT '',
                    privacy TEXT DEFAULT '', message TEXT DEFAULT '',
                    PRIMARY KEY (platform, destination, digest))""")
                columns = {row[1] for row in db.execute("PRAGMA table_info(uploads)")}
                if "provider_id" not in columns:
                    db.execute("ALTER TABLE uploads ADD COLUMN provider_id TEXT DEFAULT ''")
                claim = db.execute("""INSERT OR IGNORE INTO uploads
                    (platform, destination, digest, status) VALUES (?, ?, ?, 'in_progress')""", key)
                if not claim.rowcount:
                    saved = db.execute("""SELECT status, video_id, url, privacy, message, provider_id FROM uploads
                        WHERE platform = ? AND destination = ? AND digest = ?""", key).fetchone()
                    if saved[0] == "in_progress":
                        return UploadResult("in_progress", message=(
                            "An upload was already started. If it was interrupted, check the destination before retrying."
                        ))
                    previous = UploadResult(*saved)
                    if previous.status == "submitted" and previous.provider_id and hasattr(adapter, "refresh_result"):
                        previous = adapter.refresh_result(previous)
                        db.execute("""UPDATE uploads SET status = ?, video_id = ?, url = ?, privacy = ?, message = ?
                            WHERE platform = ? AND destination = ? AND digest = ?""",
                            (previous.status, previous.video_id, previous.url, previous.privacy, previous.message, *key))
                    return previous

            try:
                result = adapter.upload(request, on_progress=progress)
            except UploadRejected as error:
                with db:
                    db.execute("DELETE FROM uploads WHERE platform = ? AND destination = ? AND digest = ?", key)
                return UploadResult("failed", message=str(error))
            except UploadUncertain as error:
                result = UploadResult("uncertain", message=str(error))

            with db:
                db.execute("""UPDATE uploads SET status = ?, video_id = ?, url = ?, privacy = ?, message = ?, provider_id = ?
                    WHERE platform = ? AND destination = ? AND digest = ?""",
                    (result.status, result.video_id, result.url, result.privacy, result.message, result.provider_id, *key))
            if result.video_id and request.thumbnail_path and hasattr(adapter, "set_thumbnail"):
                try:
                    adapter.set_thumbnail(request, result.video_id)
                except (UploadRejected, UploadUncertain) as error:
                    result = replace(result, message=" ".join(filter(None, (result.message, str(error)))))
                    with db:
                        db.execute("UPDATE uploads SET message = ? WHERE platform = ? AND destination = ? AND digest = ?",
                                   (result.message, *key))
            return result
