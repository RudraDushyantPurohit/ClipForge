"""Connect ClipForge's publishing controls to the reusable upload package."""

from pathlib import Path

import config
from uploader.router import UploadRejected, UploadRequest, UploadRouter
from uploader.youtube import PRIVACY_CHOICES, YouTubeUploader, scheduled_time, validate_metadata


def youtube_uploader():
    return YouTubeUploader(config.YOUTUBE_CHANNEL_ID, config.YOUTUBE_CLIENT_SECRET,
                           config.YOUTUBE_TOKEN_FILE, config.VIDEO_CATEGORY_ID)


def require_youtube_setup():
    if not config.YOUTUBE_CHANNEL_ID or not Path(config.YOUTUBE_TOKEN_FILE).is_file():
        raise UploadRejected("Set YOUTUBE_CHANNEL_ID and run python -m uploader.youtube authorize. See SETUP.md.")


def validate_short(video_path):
    from moviepy.editor import VideoFileClip

    with VideoFileClip(str(video_path)) as rendered:
        if rendered.w > rendered.h or not config.SHORTS_MIN_SECONDS <= rendered.duration <= config.SHORTS_MAX_SECONDS:
            raise UploadRejected(f"Expected a square or vertical Short of {config.SHORTS_MIN_SECONDS}–{config.SHORTS_MAX_SECONDS}s.")


def upload_request(video_path, fields, *, is_short=False, thumbnail_path=None):
    title = fields.get("title", "")
    description = fields.get("description", "")
    tags = fields.get("tags", ())
    validate_metadata(title, description, tags)
    privacy = fields.get("privacy", config.VIDEO_PRIVACY)
    if privacy not in PRIVACY_CHOICES:
        raise UploadRejected("Choose private, unlisted, or public visibility.")
    publish_at = fields.get("publish_at", "")
    if publish_at:
        if privacy != "public":
            raise UploadRejected("Choose public visibility for scheduled YouTube uploads.")
        publish_at = scheduled_time(publish_at)
    made_for_kids = fields.get("made_for_kids", False)
    synthetic = fields.get("contains_synthetic_media", False)
    if type(made_for_kids) is not bool or type(synthetic) is not bool:
        raise UploadRejected("Choose valid YouTube audience and synthetic-content settings.")
    return UploadRequest(Path(video_path), title.strip(), description, tuple(tags), privacy, publish_at,
                         Path(thumbnail_path) if thumbnail_path else None, is_short, made_for_kids, synthetic)


def youtube_router(adapter, output=None):
    folder = Path(config.OUTPUT_DIR) if output is None else output
    return UploadRouter({"youtube": adapter}, folder / "uploads.sqlite3")


def publish_youtube(request, on_progress=None):
    require_youtube_setup()
    router = youtube_router(youtube_uploader())
    callback = (lambda platform, percent: on_progress(percent)) if on_progress else None
    return router.publish({"youtube": request}, callback)["youtube"]
