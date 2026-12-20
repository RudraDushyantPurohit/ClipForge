import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from uploader.buffer import BufferUploader
from uploader.router import UploadRejected, UploadRequest, UploadResult, UploadRouter, UploadUncertain


class BufferTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.video = Path(self.directory.name) / "short.mp4"
        self.video.write_bytes(b"video")
        self.request = UploadRequest(self.video, "Title", "Description #Stocks", privacy="private", is_short=True)
        self.adapter = BufferUploader("test-key", "buffer-channel")
        self.adapter.destination_id = "youtube-channel"
        self.adapter.organization_id = "org"

    @patch("uploader.buffer.requests.post")
    def test_upload_sends_metadata_and_confirms_status(self, post):
        asset = Mock(status_code=201)
        asset.json.return_value = {"id": "asset", "status": "ready"}
        created = Mock(status_code=200)
        created.json.return_value = {"data": {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "post", "status": "sent", "externalLink": "https://youtube.com/watch?v=abc"}}}}
        post.side_effect = [asset, created]
        result = self.adapter.upload(self.request)
        self.assertEqual(result.status, "uploaded")
        self.assertEqual(result.provider_id, "post")
        self.assertEqual(result.video_id, "")
        data = post.call_args_list[1].kwargs["json"]["variables"]["input"]
        self.assertEqual(data["mode"], "shareNow")
        self.assertEqual(data["metadata"]["youtube"]["privacy"], "private")
        self.assertEqual(data["assets"], [{"video": {"id": "asset"}}])

    @patch("uploader.buffer.requests.post", side_effect=requests.Timeout())
    def test_lost_post_response_is_uncertain(self, post):
        with self.assertRaises(UploadUncertain):
            self.adapter._query("mutation", mutation=True)

    def test_rejects_schedule_before_transfer(self):
        from dataclasses import replace
        with self.assertRaises(UploadRejected):
            self.adapter.upload(replace(self.request, publish_at="2027-01-01T00:00:00Z"))

    def test_receipt_blocks_duplicate_and_refreshes_pending(self):
        adapter = Mock(destination_id="youtube-channel")
        adapter.upload.return_value = UploadResult("submitted", provider_id="post", message="Pending")
        adapter.refresh_result.return_value = UploadResult("uploaded", provider_id="post", url="https://example.test")
        router = UploadRouter({"youtube": adapter}, Path(self.directory.name) / "receipts.sqlite")
        self.assertEqual(router.publish({"youtube": self.request})["youtube"].status, "submitted")
        self.assertEqual(router.publish({"youtube": self.request})["youtube"].status, "uploaded")
        self.assertEqual(router.publish({"youtube": self.request})["youtube"].status, "uploaded")
        adapter.upload.assert_called_once()


if __name__ == "__main__":
    unittest.main()
