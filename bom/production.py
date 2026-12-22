"""Render through ClipForge and submit only the audited cut to Beat Or Miss."""

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

from uploader.buffer import BufferUploader
from uploader.router import UploadRequest, UploadRouter
from uploader.youtube import validate_metadata

from .calendar import USER_AGENT
from .queue import checkpoint, get, require_due

OUTPUT = Path("output")
CHANNEL = "UC88We8Tq2wcTzZz1jlrNbpg"


def channel():
    import config
    adapter = BufferUploader(config.BUFFER_API_KEY, config.BUFFER_CHANNEL_ID, config.VIDEO_CATEGORY_ID)
    info = adapter.validate_channel()
    if (config.YOUTUBE_UPLOAD_PROVIDER != "buffer" or adapter.destination_id != CHANNEL
            or info["displayName"].casefold() != "beat or miss"
            or config.YOUTUBE_CHANNEL_ID not in ("", CHANNEL)):
        raise ValueError("Check the Beat Or Miss Buffer destination")
    return adapter


def preflight():
    from video.creator import _resolve_render_backend
    login = subprocess.run(["codex", "login", "status"], capture_output=True, text=True, timeout=30, check=False)
    if login.returncode or "Logged in using ChatGPT" not in login.stdout + login.stderr:
        raise ValueError("Codex needs ChatGPT sign-in")
    backend = _resolve_render_backend("gpu")
    if backend["mode"] != "gpu" or backend["codec"] != "h264_nvenc" or not backend["use_cuda"]:
        raise ValueError("Atlas needs NVENC and CUDA")
    channel()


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


def publish(db, row):
    require_due(row)
    if row["status"] != "audited":
        raise ValueError("Complete the editorial review and audit first")
    adapter = channel()
    request, digest, stamp = audit(row["id"])
    if digest != row["digest"] or stamp != row["audit"]:
        raise ValueError("Artifacts changed since review")
    checkpoint(db, row, "submitting", note="Reconcile existing receipt before any retry")
    router = UploadRouter({"youtube": adapter}, OUTPUT / "uploads.sqlite3")
    result = router.publish({"youtube": request})["youtube"]
    current = get(db, row["id"])
    if result.provider_id:
        checkpoint(db, current, "submitted", post=result.provider_id, note=result.message)
    elif result.status == "failed":
        checkpoint(db, current, "audited", note=result.message)
    if result.status not in ("uploaded", "submitted"):
        raise ValueError(result.message)


def public_video(url):
    parsed = urlparse(url)
    if parsed.hostname not in {"www.youtube.com", "youtube.com", "youtu.be", "m.youtube.com"}:
        return False
    video_id = parse_qs(parsed.query).get("v", [parsed.path.split("/")[-1]])[0]
    if not re.fullmatch(r"[\w-]{11}", video_id):
        return False
    page = requests.get("https://www.youtube.com/watch", params={"v": video_id},
                        headers={"User-Agent": USER_AGENT}, timeout=20)
    page.raise_for_status()
    match = re.search(r"ytInitialPlayerResponse\s*=\s*", page.text)
    if not match:
        return False
    player = json.JSONDecoder().raw_decode(page.text[match.end():])[0]
    details = player.get("videoDetails", {})
    visibility = player.get("microformat", {}).get("playerMicroformatRenderer", {})
    return (player.get("playabilityStatus", {}).get("status") == "OK"
            and details.get("videoId") == video_id and details.get("channelId") == CHANNEL
            and details.get("isPrivate") is False and visibility.get("isUnlisted") is False)


def receipt(digest):
    with closing(sqlite3.connect(f"file:{OUTPUT}/uploads.sqlite3?mode=ro", uri=True)) as db:
        record = db.execute("""SELECT provider_id FROM uploads
            WHERE platform='youtube' AND destination=? AND digest=?""", (CHANNEL, digest)).fetchone()
    if not record or not record[0]:
        raise ValueError("Submission outcome unknown. Inspect Buffer. Keep the report locked.")
    return record[0]


def verify(db, row):
    if row["status"] not in ("submitting", "submitted"):
        raise ValueError("Expected an existing submission")
    post_id = row["post"] or receipt(row["digest"])
    post = channel().get_post_status(post_id)
    url = post.get("externalLink") or ""
    live = post["status"] == "sent" and public_video(url)
    checkpoint(db, row, "published" if live else "submitted", post=post_id, url=url,
               note=f"Buffer {post['status']}. Public playback verified: {live}")
    if not live:
        raise ValueError(f"Buffer {post_id}: {post['status']}. Public playback unconfirmed.")
