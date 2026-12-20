"""Buffer API adapter for publishing YouTube Shorts."""

import argparse
import base64
import os
from pathlib import Path

import requests

from .router import UploadRejected, UploadResult, UploadUncertain


class BufferUploader:
    def __init__(self, api_key, channel_id, category_id="27"):
        self.api_key = api_key
        self.channel_id = channel_id
        self.category_id = category_id
        self.destination_id = ""
        self.organization_id = ""

    def _query(self, query, variables=None, *, mutation=False):
        try:
            response = requests.post("https://api.buffer.com", headers={"Authorization": f"Bearer {self.api_key}"},
                                     json={"query": query, "variables": variables or {}}, timeout=30)
            if response.status_code >= 500 and mutation:
                raise UploadUncertain("Buffer may have created the post. Check Buffer before retrying.")
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError):
            if mutation:
                raise UploadUncertain("Buffer may have created the post. Check Buffer before retrying.") from None
            raise UploadRejected("Could not access Buffer. Check the API key, permissions and connection.") from None
        if data.get("errors") or not isinstance(data.get("data"), dict):
            if mutation:
                raise UploadUncertain("Buffer returned an unexpected response. Check Buffer before retrying.")
            raise UploadRejected("Buffer could not complete the request. Check the key and channel permissions.")
        return data["data"]

    def list_channels(self):
        if not self.api_key:
            raise UploadRejected("Set BUFFER_API_KEY. See SETUP.md.")
        account = self._query("query { account { organizations { id } } }")
        channels = []
        for organization in account["account"]["organizations"]:
            data = self._query("query($id: OrganizationId!) { channels(input: {organizationId: $id}) { id displayName service serviceId organizationId isDisconnected isLocked } }", {"id": organization["id"]})
            channels.extend(channel for channel in data["channels"] if channel["service"].lower() == "youtube")
        return channels

    def validate_channel(self):
        if not self.api_key or not self.channel_id:
            raise UploadRejected("Set BUFFER_API_KEY and BUFFER_CHANNEL_ID. See SETUP.md.")
        data = self._query("query($id: ChannelId!) { channel(input: {id: $id}) { id displayName service serviceId organizationId isDisconnected isLocked } }", {"id": self.channel_id})
        channel = data["channel"]
        if (channel["service"].lower() != "youtube" or channel["isDisconnected"] or channel["isLocked"]
                or not channel.get("serviceId") or not channel.get("organizationId")):
            raise UploadRejected("The configured Buffer channel is not an active YouTube channel.")
        self.destination_id = channel["serviceId"]
        self.organization_id = channel["organizationId"]
        return channel

    def upload(self, request, on_progress=None):
        if request.publish_at:
            raise UploadRejected("Scheduling through Buffer is not available yet.")
        if not request.is_short:
            raise UploadRejected("Buffer publishing currently supports Shorts only.")
        size = request.video_path.stat().st_size
        if size > 100 * 1024 * 1024:
            raise UploadRejected("Buffer uploads currently support files up to 100 MiB.")
        encode = lambda value: base64.b64encode(value.encode()).decode()
        headers = {"Authorization": f"Bearer {self.api_key}", "Tus-Resumable": "1.0.0",
                   "Content-Type": "application/offset+octet-stream", "Upload-Length": str(size),
                   "Upload-Metadata": f"filename {encode(request.video_path.name)},organizationId {encode(self.organization_id)}"}
        try:
            with request.video_path.open("rb") as stream:
                response = requests.post("https://uploads.buffer.com/uploads", headers=headers, data=stream, timeout=(30, 300))
            response.raise_for_status()
            asset = response.json()
            if asset.get("status") != "ready" or not asset.get("id"):
                raise ValueError("asset not ready")
        except (requests.RequestException, ValueError, OSError):
            raise UploadRejected("Buffer could not store the video. Check the connection and upload permissions.") from None
        if on_progress:
            on_progress(90)
        fields = {"channelId": self.channel_id, "text": request.description, "mode": "shareNow", "needsApproval": False,
                  "schedulingType": "automatic", "assets": [{"video": {"id": asset["id"]}}],
                  "metadata": {"youtube": {"title": request.title, "categoryId": self.category_id,
                               "type": "short", "privacy": request.privacy, "madeForKids": request.made_for_kids,
                               "isAiGenerated": request.contains_synthetic_media}}}
        result = self._query("mutation($input: CreatePostInput!) { createPost(input: $input) { __typename ... on PostActionSuccess { post { id status externalLink } } ... on MutationError { message } } }", {"input": fields}, mutation=True)["createPost"]
        if result.get("__typename") != "PostActionSuccess":
            raise UploadRejected("Buffer rejected the post. Check its channel settings and permissions.")
        post = result.get("post") or {}
        if not post.get("id"):
            raise UploadUncertain("Buffer returned no post ID. Check Buffer before retrying.")
        post_id = post["id"]
        message = f"Buffer post {post_id}. "
        if post.get("status") == "sent":
            return UploadResult("uploaded", "", post.get("externalLink") or "", "", message + "Buffer reports the post was sent. Verify visibility in YouTube Studio.", post_id)
        if post.get("status") == "error":
            return UploadResult("failed", "", "", "", message + "Publishing failed. Check Buffer for details.", post_id)
        return UploadResult("submitted", "", "", "", message + "Accepted by Buffer. Check Buffer for publishing status.", post_id)

    def get_post_status(self, post_id):
        return self._query("query($id: PostId!) { post(input: {id: $id}) { id status externalLink } }", {"id": post_id})["post"]

    def refresh_result(self, result):
        try:
            post = self.get_post_status(result.provider_id)
        except UploadRejected:
            return result
        if post.get("status") == "sent":
            return UploadResult("uploaded", "", post.get("externalLink") or "", "", f"Buffer reports post {result.provider_id} was sent.", result.provider_id)
        if post.get("status") == "error":
            return UploadResult("failed", "", "", "", f"Buffer post {result.provider_id} failed. Check Buffer for details.", result.provider_id)
        return result


def main():
    from dotenv import load_dotenv
    load_dotenv()
    parser = argparse.ArgumentParser(description="List connected Buffer YouTube channels")
    parser.add_argument("command", choices=["channels"])
    parser.parse_args()
    try:
        channels = BufferUploader(os.getenv("BUFFER_API_KEY", ""), "").list_channels()
        for channel in channels:
            print(f"{channel['displayName']} | Buffer channel ID: {channel['id']} | YouTube channel ID: {channel['serviceId']}")
        if not channels:
            print("No connected YouTube channels found.")
    except UploadRejected as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
