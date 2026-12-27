import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock, patch

import gui
import pipeline
import requests
from agents.earnings_data import fetch_market_coverage
from agents.publish_metadata import PublicationDraft, prepare_youtube_metadata
from review import app as review
from uploader.router import UploadRejected, UploadRequest, UploadResult, UploadRouter, UploadUncertain
from uploader.youtube import YouTubeUploader, validate_metadata, video_id_from_url


class UploadRouterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        video = root / "short.mp4"
        video.write_bytes(b"test video")
        self.request = UploadRequest(video, "Title", "Description", thumbnail_path=root / "cover.jpg")
        self.adapter = Mock(destination_id="test-channel")
        self.adapter.upload.return_value = UploadResult("uploaded", "test-video", "https://example.test/video", "private")
        self.router = UploadRouter({"youtube": self.adapter}, root / "uploads.sqlite3")

    def publish(self):
        return self.router.publish({"youtube": self.request})["youtube"]

    def test_thumbnail_failure_keeps_success_receipt(self):
        self.adapter.set_thumbnail.side_effect = UploadRejected("Thumbnail failed.")
        first = self.publish()
        self.assertEqual(first.status, "uploaded")
        self.assertEqual(first.message, "Thumbnail failed.")
        self.assertEqual(self.publish(), first)
        self.adapter.upload.assert_called_once()

    def test_disclosure_is_saved_with_the_id_and_survives_reopening(self):
        self.request = replace(self.request, contains_synthetic_media=True)
        self.adapter.upload.return_value = replace(self.adapter.upload.return_value, synthetic_media_echoed=False)
        first = self.publish()
        self.assertIs(first.synthetic_media_requested, True)
        self.assertIs(first.synthetic_media_echoed, False)
        self.assertIn("Check YouTube Studio", first.disclosure_message)
        self.router = UploadRouter({"youtube": self.adapter}, self.router.receipt_path)
        self.assertEqual(self.publish(), first)
        self.adapter.upload.assert_called_once()

    def test_older_receipt_keeps_the_existing_id_and_unknown_disclosure(self):
        digest = hashlib.sha256(self.request.video_path.read_bytes()).hexdigest()
        with closing(sqlite3.connect(self.router.receipt_path)) as db, db:
            db.execute("""CREATE TABLE uploads (
                platform TEXT, destination TEXT, digest TEXT, status TEXT, video_id TEXT,
                url TEXT, privacy TEXT, message TEXT, accepted_at INTEGER,
                PRIMARY KEY (platform, destination, digest))""")
            db.execute("INSERT INTO uploads VALUES ('youtube', 'test-channel', ?, 'uploaded', ?, '', 'public', '', 1)",
                       (digest, "previous-id"))
        first = self.publish()
        self.assertEqual(first.video_id, "previous-id")
        self.assertIsNone(first.synthetic_media_requested)
        self.assertIsNone(first.synthetic_media_echoed)
        self.assertEqual(self.publish(), first)
        self.adapter.upload.assert_not_called()

    def test_uncertain_upload_blocks_retry(self):
        self.adapter.upload.side_effect = UploadUncertain("Connection lost.")
        self.assertEqual(self.publish().status, "uncertain")
        self.assertEqual(self.publish().status, "uncertain")
        self.adapter.upload.assert_called_once()

    def test_definite_refusal_can_retry(self):
        self.adapter.upload.side_effect = (UploadRejected("Authorize the channel."), self.adapter.upload.return_value)
        self.assertEqual(self.publish().status, "failed")
        self.assertEqual(self.publish().video_id, "test-video")

    def test_concurrent_upload_claim(self):
        started, release = Event(), Event()
        uploaded = self.adapter.upload.return_value

        def upload(*args, **kwargs):
            started.set()
            release.wait(3)
            return uploaded

        self.adapter.upload.side_effect = upload
        worker = Thread(target=self.publish)
        worker.start()
        try:
            self.assertTrue(started.wait(3))
            self.assertEqual(self.publish().status, "in_progress")
        finally:
            release.set()
            worker.join(3)
        self.assertEqual(self.publish().video_id, "test-video")
        self.adapter.upload.assert_called_once()


class YouTubeAdapterTests(unittest.TestCase):
    def test_legacy_links_require_real_youtube_urls(self):
        self.assertEqual(video_id_from_url("https://youtu.be/abcdefghijk"), "abcdefghijk")
        self.assertEqual(video_id_from_url("https://www.youtube.com/shorts/abcdefghijk"), "abcdefghijk")
        for url in ("https://youtube.com.example/shorts/abcdefghijk",
                    "https://www.youtube.com/feed/abcdefghijk",
                    "https://www.youtube.com/watch?v=legacy-post-id"):
            self.assertEqual(video_id_from_url(url), "")

    def test_video_verification_filters_other_channels(self):
        adapter = YouTubeUploader("target-id", "client.json", "token.json")
        with patch.object(adapter, "_service") as service:
            service.return_value.videos.return_value.list.return_value.execute.return_value = {
                "items": [{"id": "abcdefghijk", "snippet": {"channelId": "another-channel"}}]}
            self.assertEqual(adapter.videos(["abcdefghijk"]), {})

    @patch("uploader.youtube.build")
    def test_wrong_channel_fails_before_upload(self, build):
        service = build.return_value
        service.channels.return_value.list.return_value.execute.return_value = {"items": [{"id": "another-channel"}]}
        adapter = YouTubeUploader("target-id", "client.json", "token.json")
        with self.assertRaisesRegex(UploadRejected, "does not match"):
            adapter._verified_service(Mock())
        service.videos.assert_not_called()

    @patch("uploader.youtube.MediaFileUpload")
    def test_schedule_uses_private_upload_and_reports_confirmed_visibility(self, media):
        adapter = YouTubeUploader("target-id", "client.json", "token.json")
        service = Mock()
        insert = service.videos.return_value.insert
        date = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        insert.return_value.next_chunk.return_value = (None, {"id": "abcdefghijk", "status": {"privacyStatus": "private", "publishAt": date}})
        request = UploadRequest(Path("short.mp4"), "Title", "Description", privacy="public", publish_at=date,
                                contains_synthetic_media=True)
        with patch.object(adapter, "_service", return_value=service):
            result = adapter.upload(request)
        self.assertEqual(result.privacy, "private")
        self.assertEqual(insert.call_args.kwargs["body"]["status"], {
            "privacyStatus": "private", "publishAt": date,
            "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True,
        })

    @patch("uploader.youtube.MediaFileUpload")
    def test_disclosure_echo_distinguishes_booleans_from_omission(self, media):
        adapter = YouTubeUploader("target-id", "client.json", "token.json")
        service = Mock()
        with patch.object(adapter, "_service", return_value=service):
            for requested, echo, expected in (
                (True, {"containsSyntheticMedia": True}, True),
                (False, {"containsSyntheticMedia": False}, False),
                (True, {}, None),
                (True, {"containsSyntheticMedia": "false"}, None),
            ):
                with self.subTest(requested=requested, echo=echo):
                    service.videos.return_value.insert.return_value.next_chunk.return_value = (
                        None, {"id": "abcdefghijk", "status": {"privacyStatus": "private", **echo}})
                    request = UploadRequest(Path("short.mp4"), "Title", "Description",
                                            contains_synthetic_media=requested)
                    result = adapter.upload(request)
                    self.assertIs(result.synthetic_media_requested, requested)
                    self.assertIs(result.synthetic_media_echoed, expected)
                    self.assertEqual(result.status, "uploaded")

    def test_metadata_limits(self):
        validate_metadata("a" * 100, "é" * 2500, ("sector news", "oracle"))
        with self.assertRaises(UploadRejected):
            validate_metadata("a", "é" * 2501, ())
        with self.assertRaises(UploadRejected):
            validate_metadata("a", "Description", ("word " * 19,) * 6)


class PublicationMetadataTests(unittest.TestCase):
    @patch("agents.earnings_data._search_bing_news_rss")
    def test_market_coverage_uses_only_current_dated_sources(self, search):
        now = datetime.now(timezone.utc)
        search.return_value = [
            {"url": "https://example.test/fresh", "title": "Fresh", "pub_date": format_datetime(now - timedelta(hours=1))},
            {"url": "https://example.test/old", "title": "Old", "pub_date": format_datetime(now - timedelta(days=3))},
            {"url": "https://example.test/unknown", "title": "Undated", "pub_date": ""},
        ]
        self.assertEqual([item["headline"] for item in fetch_market_coverage("Oracle", now)], ["Fresh"])

    @patch("agents.earnings_data._search_google_news_rss")
    @patch("agents.earnings_data._search_bing_news_rss", return_value=[])
    def test_market_coverage_uses_second_feed_when_first_has_no_fresh_story(self, bing, google):
        now = datetime.now(timezone.utc)
        google.return_value = [{"url": "https://example.test/story", "title": "Fresh", "pub_date": format_datetime(now)}]
        self.assertEqual(fetch_market_coverage("Oracle", now)[0]["url"], "https://example.test/story")

    @patch("agents.publish_metadata.fetch_market_coverage")
    @patch("agents.publish_metadata.generate")
    def test_metadata_uses_relevant_source_and_rejects_new_numbers(self, generate, coverage):
        coverage.return_value = [{"headline": "Cloud spending rises", "url": "https://example.test/cloud",
                                  "published_at": datetime.now(timezone.utc).isoformat()}]
        script = {"title": "Oracle earnings", "description": "Oracle earnings in context.", "tags": ["ORCL"]}
        data = {"title": "Oracle and cloud spending", "description": "See Oracle's cloud spending tradeoff.",
                "tags": ["ORCL", "orcl", "cloud spending"], "hashtags": ["Cloud Spending"], "market_story": 0}
        generate.return_value = json.dumps(data)
        draft = prepare_youtube_metadata(script, {"company_name": "Oracle"})
        self.assertEqual(draft.tags, ("ORCL", "cloud spending"))
        self.assertNotIn("https://example.test/cloud", draft.description)
        self.assertNotIn("Market context:", draft.description)
        self.assertEqual(draft.market_source, "https://example.test/cloud")
        generate.return_value = json.dumps({**data, "description": "Read more at www.example.test."})
        link_fallback = prepare_youtube_metadata(script, {"company_name": "Oracle"})
        self.assertEqual(link_fallback.description, script["description"])
        self.assertFalse(link_fallback.market_source)
        generate.return_value = json.dumps({**data, "title": "Oracle spent $90 billion"})
        fallback = prepare_youtube_metadata(script, {"company_name": "Oracle"})
        self.assertEqual(fallback.title, script["title"])
        self.assertFalse(fallback.market_source)


class UploadEntryPointTests(unittest.TestCase):
    @patch("review.app.require_youtube_setup")
    def test_approval_returns_visible_edits_and_reject_returns_no_request(self, setup):
        client = review.app.test_client()
        data = {"video_path": "short.mp4", "is_short": True,
                "upload": {"title": "Draft", "description": "Draft description", "privacy": "private"}}
        with patch.dict(review._state, review_data=data, decision=None, approved_request=None):
            response = client.post("/api/approve", json={"title": "Edited", "privacy": "unlisted"})
            self.assertEqual(response.get_json()["status"], "approved")
            self.assertEqual(review._state["approved_request"].title, "Edited")
            self.assertEqual(review._state["approved_request"].privacy, "unlisted")
        with patch.dict(review._state, review_data=data, decision=None, approved_request=None):
            client.post("/api/reject")
            self.assertIsNone(review._state["approved_request"])

    @patch("pipeline.publish_youtube")
    @patch("pipeline.prepare_youtube_metadata", return_value=PublicationDraft("Title", "Description", ()))
    @patch("pipeline.start_review_server")
    def test_cli_auto_uses_public_and_skips_review(self, review_server, prepare, publish):
        publish.return_value = UploadResult("uploaded", "id", "https://example.test/video", "public")
        with tempfile.TemporaryDirectory() as directory:
            video = Path(directory) / "short.mp4"
            with patch("sys.argv", ["pipeline.py", "--shorts", "--auto-upload", "youtube"]):
                args = pipeline._parse_args()
            pipeline._publish_video(str(video), {}, {}, args)
        self.assertEqual(publish.call_args.args[0].privacy, "public")
        review_server.assert_not_called()

    @patch("gui.require_youtube_setup")
    @patch("gui._start_upload")
    def test_studio_manual_passes_editor_values_and_rejects_stale_selection(self, start, setup):
        state = copy.deepcopy(gui._state)
        client = gui.app.test_client()
        with tempfile.TemporaryDirectory() as directory, patch.dict(gui._state, state):
            video = Path(directory) / "short.mp4"
            video.touch()
            gui._state.update(video_path=video, upload_id="current", video_type="shorts")
            stale = client.post("/api/upload", json={"upload_id": "old", "title": "Old"})
            self.assertEqual(stale.status_code, 409)
            response = client.post("/api/upload", json={"upload_id": "current", "title": "Edited",
                                                        "description": "Edited description", "privacy": "private"})
            self.assertTrue(response.get_json()["ok"])
        self.assertEqual(start.call_args.args[0].title, "Edited")
        self.assertTrue(start.call_args.args[0].is_short)

    def test_studio_auto_requires_a_video_render(self):
        response = gui.app.test_client().post("/api/run", json={"steps": ["research"], "video_type": "shorts",
                                                               "auto_upload": {}})
        self.assertEqual(response.status_code, 400)

    @patch("review.app.require_youtube_setup")
    def test_review_server_returns_after_approval_http_response(self, setup):
        def approve(url):
            requests.post(url + "/api/approve", json={"title": "Approved title"}, timeout=3).raise_for_status()

        with patch.object(review.config, "REVIEW_PORT", 0), patch("review.app.webbrowser.open", side_effect=approve):
            confirmed = review.start_review_server({
                "video_path": "short.mp4", "is_short": True,
                "upload": {"title": "Draft", "description": "Description", "privacy": "private"},
            })
        self.assertEqual(confirmed.title, "Approved title")

    def test_studio_auto_uploads_rendered_video_with_public_default(self):
        jobs = []

        def track_thread(*args, **kwargs):
            worker = Thread(*args, **kwargs)
            jobs.append(worker)
            return worker

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "research.json").write_text(json.dumps({"topic": "Oracle"}), encoding="utf-8")
            (root / "script.json").write_text(json.dumps({"title": "Draft", "sections": []}), encoding="utf-8")
            (root / "narration.mp3").touch()
            finished = root / "final_short.mp4"
            finished.write_bytes(b"rendered short")
            result = UploadResult("uploaded", "id", "https://example.test/video", "public")
            with (
                patch.dict(gui._state, copy.deepcopy(gui._state)),
                patch.multiple(gui.config, OUTPUT_DIR=str(root), IMAGES_DIR=str(root)),
                patch("gui.require_youtube_setup"),
                patch("gui.validate_short"),
                patch("gui.threading.Thread", side_effect=track_thread),
                patch("gui._make_thumbnail", return_value=None),
                patch("video.creator.create_video", return_value=str(finished)),
                patch("gui.prepare_youtube_metadata", return_value=PublicationDraft("Title", "Description", ())),
                patch("gui.publish_youtube", return_value=result) as publish,
            ):
                response = gui.app.test_client().post("/api/run", json={
                    "steps": ["video"], "video_type": "shorts", "auto_upload": {},
                })
                self.assertTrue(response.get_json()["ok"])
                jobs[0].join(3)
                for job in jobs[1:]:
                    job.join(3)
                self.assertEqual(gui._state["yt_url"], result.url)
                confirmed = publish.call_args.args[0]
                self.assertEqual(confirmed.video_path, finished)
                self.assertEqual(confirmed.privacy, "public")
