"""Render through ClipForge and submit only the audited cut to Beat Or Miss."""

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import requests

from publishing import youtube_router
from uploader.router import UploadRequest, ensure_receipts, read_receipt
from uploader.youtube import VIDEO_ID, YouTubeUploader, validate_metadata

from .calendar import USER_AGENT
from .queue import checkpoint, get, now, require_due

OUTPUT = Path("output")
CHANNEL = "UC88We8Tq2wcTzZz1jlrNbpg"


def channel():
    import config
    return YouTubeUploader(CHANNEL, "", Path(config.BOM_YOUTUBE_TOKEN_FILE).expanduser(),
                           config.VIDEO_CATEGORY_ID)


def preflight():
    from video.creator import _resolve_render_backend
    login = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, timeout=30, check=False)
    if login.returncode or "Logged in using ChatGPT" not in login.stdout + login.stderr:
        raise ValueError("Codex needs ChatGPT sign-in")
    backend = _resolve_render_backend("gpu")
    if backend["mode"] != "gpu" or backend["codec"] != "h264_nvenc" or not backend["use_cuda"]:
        raise ValueError("Atlas needs NVENC and CUDA")
    channel().check_channel()


def render(db, row, step):
    require_due(row)
    preflight()
    key = row["id"]
    folder = OUTPUT / key
    folder.mkdir(exist_ok=True)
    command = [sys.executable, "-u", "pipeline.py", "--shorts", "--topic", key.upper().replace("-", " "),
               "--provider", "openai", "--connection", "codex_cli", "--research-provider", "openai",
               "--script-provider", "openai", "--image-provider", "openai", "--no-review", "--device", "gpu",
               "--from-step", step]
    checkpoint(db, row, "rendering", note=f"From {step}", digest=None, audit=None)
    current = get(db, key)
    require_due(current)
    with (folder / "gpu-render-final.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    digest = file_hash(folder / "final_short.mp4")
    checkpoint(db, current, "rendered", note="Check final claims and metadata", digest=digest)


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit(key):
    folder = OUTPUT / key
    video = folder / "final_short.mp4"
    log = (folder / "gpu-render-final.log").read_text()
    if ("GPU (h264_nvenc" not in log or "cuda_frames=True" not in log
            or "libx264" in log or f"Video rendered: {video}" not in log):
        raise ValueError("Missing successful NVENC/CUDA render or CPU fallback detected")
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                                     "-of", "json", str(video)], timeout=30)
    info = json.loads(probe)
    streams = {stream["codec_type"]: stream for stream in info["streams"]}
    picture = streams.get("video")
    if (not picture or picture["width"] >= picture["height"] or "audio" not in streams
            or not 60 <= float(info["format"]["duration"]) <= 120):
        raise ValueError("Expected vertical video and audio lasting 60 to 120 seconds")
    generation = json.loads((folder / "generation.json").read_text())
    images = generation["image"]["artifacts"]
    stages = [generation[name] for name in ("research", "script", "image")]
    if (len(images) != 3 or len({image["fingerprint"] for image in images}) != 3
            or any(image["image_backend"] != "codex_cli" for image in images)
            or any(item["provider"] != "openai" or item["connection"] != "codex_cli"
                   for item in stages + images)):
        raise ValueError("Check Codex provenance for all three backgrounds, research and script")
    research = json.loads((folder / "research.json").read_text())
    identity = "-".join(research[name] for name in ("ticker", "quarter", "fy")).lower()
    facts = (folder / "fact-check.md").read_text()
    if (identity != key or research["earnings_call"]["transcript_found"] is not True
            or not re.search(r"https://(?:www\.)?sec\.gov/Archives/", facts, re.IGNORECASE)
            or len(set(re.findall(r"https?://[^)\s]+", facts))) < 2):
        raise ValueError("Check the fiscal period, SEC release and call evidence")
    metadata = json.loads((folder / "upload-metadata.json").read_text())
    validate_metadata(metadata["title"], metadata["description"], metadata["tags"])
    digest = file_hash(video)
    request = UploadRequest(video, metadata["title"], metadata["description"], tuple(metadata["tags"]),
                            privacy="public", is_short=True, contains_synthetic_media=True,
                            expected_digest=digest)
    files = ["research.json", "script.json", "generation.json", "gpu-render-final.log",
             "fact-check.md", "upload-metadata.json"]
    stamp = hashlib.sha256("".join(file_hash(folder / name) for name in files).encode()).hexdigest()
    return request, digest, stamp


def review(db, row):
    require_due(row)
    if row["status"] != "rendered":
        raise ValueError("Review requires a completed render")
    _, digest, stamp = audit(row["id"])
    if digest != row["digest"]:
        raise ValueError("Video changed since rendering")
    checkpoint(db, row, "audited", audit=stamp, note="Verified for publication")


def receipt(digest):
    path = OUTPUT / "uploads.sqlite3"
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        ensure_receipts(db)
        return read_receipt(db, ("youtube", CHANNEL, digest))


def upload_window():
    import config

    try:
        limit = int(config.BOM_YOUTUBE_DAILY_UPLOAD_LIMIT)
        if limit <= 0:
            raise ValueError
    except ValueError:
        raise ValueError("Set BOM_YOUTUBE_DAILY_UPLOAD_LIMIT to a positive integer.") from None
    midnight = now().replace(hour=0, minute=0, second=0)
    path = OUTPUT / "uploads.sqlite3"
    count = 0
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            ensure_receipts(db)
            count = db.execute("""SELECT COUNT(*) FROM uploads
                WHERE platform='youtube' AND destination=? AND accepted_at>=?""",
                               (CHANNEL, int(midnight.timestamp()))).fetchone()[0]
    return count, limit, midnight + timedelta(days=1)


def retry_time(reason):
    if reason in ("quotaExceeded", "dailyLimitExceeded"):
        return now().replace(hour=0, minute=0, second=0) + timedelta(days=1)
    if reason == "uploadLimitExceeded":
        return now() + timedelta(hours=24)
    return now() + timedelta(minutes=30)


def publish(db, row):
    require_due(row)
    if row["status"] != "audited":
        raise ValueError("Complete the editorial review and audit first")
    request, digest, stamp = audit(row["id"])
    if digest != row["digest"] or stamp != row["audit"]:
        raise ValueError("Artifacts changed since review")

    prior = receipt(digest)
    if prior is None:
        count, limit, reset = upload_window()
        if count >= limit:
            message = "Local YouTube receipts reached the configured daily upload allowance."
            checkpoint(db, row, "audited", note=message, due=int(reset.timestamp()))
            raise ValueError(message)

    checkpoint(db, row, "submitting", note="Reconcile existing receipt before any retry")
    result = youtube_router(channel(), OUTPUT).publish({"youtube": request})["youtube"]
    current = get(db, row["id"])
    if result.video_id:
        checkpoint(db, current, "submitted", video_id=result.video_id, url=result.url,
                   note=result.message or "YouTube accepted the video. Verify processing and visibility.")
        return result
    elif result.status == "failed":
        checkpoint(db, current, "audited", note=result.message, due=int(retry_time(result.reason).timestamp()))
        raise ValueError(result.message)
    else:
        checkpoint(db, current, "submitting", note=result.message)
        raise ValueError(result.message)


def public_video(video_id):
    # A separate anonymous playback check after the authenticated API status check.
    try:
        page = requests.get("https://www.youtube.com/watch", params={"v": video_id},
                            headers={"User-Agent": USER_AGENT}, timeout=20)
        page.raise_for_status()
        match = re.search(r"ytInitialPlayerResponse\s*=\s*", page.text)
        if not match:
            return False
        player = json.JSONDecoder().raw_decode(page.text[match.end():])[0]
    except (requests.RequestException, ValueError):
        return False
    details = player.get("videoDetails", {})
    return (player.get("playabilityStatus", {}).get("status") == "OK"
            and details.get("videoId") == video_id and details.get("channelId") == CHANNEL)


def reconcile(db, row, video_id):
    """Record an operator-confirmed video after an interrupted insert."""
    if row["status"] not in ("submitting", "submitted") or row["video_id"]:
        raise ValueError("Reconciliation requires a locked report without a video ID.")
    if not VIDEO_ID.fullmatch(video_id):
        raise ValueError("Enter the exact YouTube video ID shown in Studio.")
    adapter = channel()
    request, digest, stamp = audit(row["id"])
    if (digest, stamp) != (row["digest"], row["audit"]):
        raise ValueError("Reviewed artifacts have changed. Keep the report locked.")
    item = adapter.videos([video_id]).get(video_id)
    if not item or item["snippet"].get("title") != request.title:
        raise ValueError("YouTube did not confirm the expected channel and reviewed title.")
    key = ("youtube", CHANNEL, digest)
    url = f"https://www.youtube.com/watch?v={video_id}"
    with closing(sqlite3.connect(OUTPUT / "uploads.sqlite3")) as receipts, receipts:
        receipts.execute("BEGIN IMMEDIATE")
        ensure_receipts(receipts)
        saved = read_receipt(receipts, key)
        if saved and saved.video_id and saved.video_id != video_id:
            raise ValueError("An existing receipt names another video. Keep the report locked.")
        receipts.execute("""INSERT INTO uploads(platform,destination,digest,status,video_id,url,privacy)
            VALUES (?,?,?,'uploaded',?,?,?) ON CONFLICT(platform,destination,digest) DO UPDATE SET
            status=excluded.status, video_id=excluded.video_id, url=excluded.url,
            privacy=excluded.privacy, message=''""",
                         (*key, video_id, url, item.get("status", {}).get("privacyStatus", "")))
    verify(db, row)


def verify(db, row):
    if row["status"] not in ("submitting", "submitted"):
        raise ValueError("Expected an existing submission")
    saved = receipt(row["digest"])
    video_id = row["video_id"] or (saved.video_id if saved else "")
    if not video_id:
        note = "Submission outcome unknown. Reconcile in YouTube Studio. Keep the report locked."
        checkpoint(db, row, "submitting", note=note)
        raise ValueError(note)
    if saved and saved.video_id and saved.video_id != video_id:
        raise ValueError("Report and receipt disagree about the video ID. Keep the report locked.")
    video = channel().videos([video_id]).get(video_id)
    verified = False
    if not video:
        note = "YouTube video missing or owned by another channel."
    else:
        status = video.get("status", {})
        processing = video.get("processingDetails", {}).get("processingStatus")
        upload_status = status.get("uploadStatus")
        if upload_status in ("deleted", "failed", "rejected") or processing in ("failed", "terminated"):
            note = "YouTube processing failed or the video was removed. Inspect YouTube Studio."
        elif processing != "succeeded":
            note = "YouTube processing has not succeeded yet."
        elif status.get("privacyStatus") != "public":
            note = ("YouTube publication is scheduled." if status.get("publishAt")
                    else "YouTube video is not public. Inspect visibility in Studio.")
        else:
            verified = public_video(video_id)
            note = "YouTube public playback verified." if verified else "YouTube API confirms public. Playback unconfirmed."
    checkpoint(db, row, "published" if verified else "submitted", video_id=video_id,
               url=f"https://www.youtube.com/watch?v={video_id}", note=note)
    if not verified:
        raise ValueError(note)
