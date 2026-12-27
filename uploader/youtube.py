"""Reusable YouTube Data API adapter for one OAuth-authorized channel."""

import argparse
import json
import re
import mimetypes
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from httplib2 import HttpLib2Error

from .router import UploadRejected, UploadRequest, UploadResult, UploadUncertain


SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
)
PRIVACY_CHOICES = ("private", "unlisted", "public")
TRANSPORT_ERRORS = (GoogleAuthError, HttpLib2Error, OSError)


VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
GOOGLE_REASONS = {
    "quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded", "rateLimitExceeded",
    "userRateLimitExceeded", "authError", "forbidden", "insufficientPermissions",
    "invalidTitle", "invalidDescription", "invalidTags", "invalidCategoryId",
    "invalidPublishAt", "invalidVideoMetadata", "backendError",
}


def video_id_from_url(url):
    parsed = urlparse(url or "")
    parts = parsed.path.strip("/").split("/")
    if parsed.scheme != "https":
        return ""
    if parsed.netloc in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if parsed.path == "/watch":
            value = parse_qs(parsed.query).get("v", [""])[0]
        elif len(parts) == 2 and parts[0] in ("shorts", "live"):
            value = parts[1]
        else:
            return ""
    elif parsed.netloc == "youtu.be" and len(parts) == 1:
        value = parts[0]
    else:
        return ""
    return value if VIDEO_ID.fullmatch(value) else ""


def google_reason(error):
    try:
        reasons = json.loads(error.content)["error"]["errors"]
        return next((item["reason"] for item in reasons if item.get("reason") in GOOGLE_REASONS), "")
    except (KeyError, TypeError, ValueError):
        return ""


def http_error(error):
    reason = google_reason(error)
    return f"HTTP {error.resp.status}" + (f", {reason}" if reason else "")


def validate_metadata(title, description, tags):
    if not isinstance(title, str) or not title.strip() or len(title) > 100 or any(c in title for c in "<>"):
        raise UploadRejected("Enter a YouTube title of 1 to 100 characters without angle brackets.")
    if not isinstance(description, str) or len(description.encode("utf-8")) > 5000 or any(c in description for c in "<>"):
        raise UploadRejected("Use a YouTube description of at most 5,000 UTF-8 bytes without angle brackets.")
    if not isinstance(tags, (tuple, list)) or any(not isinstance(tag, str) for tag in tags):
        raise UploadRejected("Enter YouTube tags as a list of text values.")
    tag_length = sum(len(tag) + (2 if " " in tag else 0) for tag in tags) + max(0, len(tags) - 1)
    if tag_length > 500 or any(not tag.strip() or len(tag) > 100 for tag in tags):
        raise UploadRejected("Use nonempty YouTube tags up to 100 characters each and 500 characters in total.")


def scheduled_time(value):
    if not isinstance(value, str) or "T" not in value:
        raise UploadRejected("Enter a future publish time with a time zone.")
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise UploadRejected("Enter a valid publish time with a time zone.") from None
    if timestamp.tzinfo is None or timestamp <= datetime.now(timezone.utc):
        raise UploadRejected("Enter a future publish time with a time zone.")
    return timestamp.astimezone(timezone.utc).isoformat()


class YouTubeUploader:
    def __init__(self, channel_id, client_secret_path, token_path, category_id="27"):
        self.destination_id = channel_id
        self.client_secret_path = Path(client_secret_path)
        self.token_path = Path(token_path)
        self.category_id = category_id

    def _save_credentials(self, credentials):
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.token_path.parent,
                                         prefix=".youtube-token-", suffix=".tmp", delete=False) as stream:
            temp_path = Path(stream.name)
        try:
            temp_path.write_text(credentials.to_json(), encoding="utf-8")
            temp_path.replace(self.token_path)
        finally:
            temp_path.unlink(missing_ok=True)

    def _verified_service(self, credentials):
        if not self.destination_id:
            raise UploadRejected("Set YOUTUBE_CHANNEL_ID to the channel that should receive the video.")
        try:
            service = build("youtube", "v3", credentials=credentials)
            channels = service.channels().list(part="id,snippet", mine=True).execute().get("items", [])
        except HttpError as error:
            raise UploadRejected(f"YouTube channel verification failed ({http_error(error)}). Check API access.",
                                 google_reason(error)) from None
        except TRANSPORT_ERRORS:
            raise UploadRejected("Could not verify YouTube authorization. Check access or authorize the channel again.") from None
        if len(channels) != 1 or channels[0]["id"] != self.destination_id:
            raise UploadRejected("The authorized YouTube channel does not match the configured channel ID.")
        return service, channels[0]["snippet"]["title"]

    def authorize(self):
        """Open the browser once, verify the selected channel, and save its token."""
        if not self.destination_id:
            raise UploadRejected("Set YOUTUBE_CHANNEL_ID before authorizing YouTube.")
        if not self.client_secret_path.is_file():
            raise UploadRejected("The YouTube desktop OAuth client JSON is missing. See SETUP.md.")
        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secret_path), SCOPES)
            credentials = flow.run_local_server(port=0, timeout_seconds=180, authorization_prompt_message="",
                                                prompt="consent")
        except Exception:
            raise UploadRejected("YouTube authorization did not complete. Check the desktop OAuth client and retry.") from None
        _, channel_name = self._verified_service(credentials)
        if not credentials.refresh_token:
            raise UploadRejected("YouTube did not grant offline access. Authorize the channel again.")
        try:
            self._save_credentials(credentials)
        except OSError:
            raise UploadRejected("Could not save the YouTube token at the configured path.") from None
        return channel_name

    def _service(self):
        try:
            credentials = Credentials.from_authorized_user_file(str(self.token_path), scopes=SCOPES)
            if not credentials.valid:
                credentials.refresh(Request())
                self._save_credentials(credentials)
        except (ValueError, *TRANSPORT_ERRORS):
            raise UploadRejected("YouTube needs one-time authorization. Run python -m uploader.youtube authorize.") from None
        return self._verified_service(credentials)[0]

    def check_channel(self):
        self._service()

    def videos(self, ids):
        if not ids or any(not VIDEO_ID.fullmatch(value) for value in ids):
            raise UploadRejected("Expected valid YouTube video IDs.")
        service = self._service()
        found = {}
        try:
            for offset in range(0, len(ids), 50):
                response = service.videos().list(part="id,snippet,status,processingDetails",
                                                id=",".join(ids[offset:offset + 50])).execute(num_retries=2)
                found.update((item["id"], item) for item in response.get("items", [])
                             if item.get("snippet", {}).get("channelId") == self.destination_id)
        except HttpError as error:
            raise UploadRejected(f"YouTube video verification failed ({http_error(error)}).",
                                 google_reason(error)) from None
        except TRANSPORT_ERRORS:
            raise UploadRejected("Could not verify video status. Retry verification.") from None
        return found

    def upload(self, request: UploadRequest, on_progress=None):
        validate_metadata(request.title, request.description, request.tags)
        if request.privacy not in PRIVACY_CHOICES:
            raise UploadRejected("Choose private, unlisted, or public visibility.")
        if request.publish_at and request.privacy != "public":
            raise UploadRejected("Scheduled videos become public. Choose public visibility to schedule one.")
        status = {
            "privacyStatus": "private" if request.publish_at else request.privacy,
            "selfDeclaredMadeForKids": request.made_for_kids,
            "containsSyntheticMedia": request.contains_synthetic_media,
        }
        if request.publish_at:
            status["publishAt"] = scheduled_time(request.publish_at)
        youtube = self._service()
        try:
            media = MediaFileUpload(str(request.video_path), mimetype="video/mp4", resumable=True,
                                    chunksize=5 * 1024 * 1024)
        except OSError:
            raise UploadRejected("Could not open the video file for upload.") from None
        insert = None
        try:
            insert = youtube.videos().insert(
                part="snippet,status",
                body={"snippet": {"title": request.title, "description": request.description,
                                  "tags": list(request.tags), "categoryId": self.category_id}, "status": status},
                media_body=media,
                notifySubscribers=status["privacyStatus"] == "public" or bool(request.publish_at),
            )
            response = None
            while response is None:
                progress, response = insert.next_chunk(num_retries=3)
                if progress and on_progress:
                    on_progress(int(progress.progress() * 100))
        except HttpError as error:
            code = error.resp.status
            if not getattr(insert, "resumable_uri", None) and code in (400, 401, 403, 413, 415, 422, 429):
                raise UploadRejected(f"YouTube rejected the upload ({http_error(error)}).",
                                     google_reason(error) or ("rateLimitExceeded" if code == 429 else "")) from None
            raise UploadUncertain(f"YouTube upload outcome unknown ({http_error(error)}). Check YouTube Studio.") from None
        except TRANSPORT_ERRORS:
            raise UploadUncertain("The upload connection ended. Check YouTube Studio before retrying.") from None
        finally:
            media.stream().close()

        video_id = response.get("id")
        if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id):
            raise UploadUncertain("YouTube returned no video ID. Check YouTube Studio before retrying.")
        returned_status = response.get("status") or {}
        actual_privacy = returned_status.get("privacyStatus", "")
        echoed_disclosure = returned_status.get("containsSyntheticMedia")
        message = ""
        if actual_privacy != status["privacyStatus"]:
            message = f"YouTube did not confirm the requested {status['privacyStatus']} visibility."
        if request.publish_at and not returned_status.get("publishAt"):
            message = " ".join(filter(None, (message, "YouTube did not confirm the requested publish time.")))
        elif request.publish_at and not message:
            message = f"Scheduled to go public at {status['publishAt']}."
        return UploadResult("uploaded", video_id, f"https://www.youtube.com/watch?v={video_id}", actual_privacy, message,
                            synthetic_media_requested=request.contains_synthetic_media,
                            synthetic_media_echoed=echoed_disclosure if type(echoed_disclosure) is bool else None)

    def set_thumbnail(self, request: UploadRequest, video_id):
        try:
            youtube = self._service()
            if request.is_short:
                for attempt in range(13):
                    videos = youtube.videos().list(part="processingDetails", id=video_id).execute().get("items", [])
                    state = videos[0].get("processingDetails", {}).get("processingStatus") if videos else None
                    if state == "succeeded":
                        break
                    if state in ("failed", "terminated") or attempt == 12:
                        raise UploadRejected("Short uploaded. Set its thumbnail in YouTube Studio after processing.")
                    time.sleep(5)
            mime_type = mimetypes.guess_type(request.thumbnail_path)[0]
            media = MediaFileUpload(str(request.thumbnail_path), mimetype=mime_type)
            youtube.thumbnails().set(videoId=video_id, media_body=media).execute(num_retries=2)
        except (HttpError, *TRANSPORT_ERRORS):
            raise UploadRejected("Video uploaded. YouTube did not accept the custom thumbnail.") from None


def main():
    import config

    parser = argparse.ArgumentParser(description="Authorize a YouTube channel for ClipForge")
    parser.add_argument("command", choices=["authorize"])
    parser.add_argument("--channel-id", default=config.YOUTUBE_CHANNEL_ID)
    parser.add_argument("--client-secret", default=config.YOUTUBE_CLIENT_SECRET)
    parser.add_argument("--token-file", default=config.YOUTUBE_TOKEN_FILE)
    args = parser.parse_args()
    try:
        channel = YouTubeUploader(args.channel_id, args.client_secret, args.token_file).authorize()
    except UploadRejected as error:
        parser.exit(1, f"{error}\n")
    print(f"Authorized YouTube channel: {channel}")


if __name__ == "__main__":
    main()
