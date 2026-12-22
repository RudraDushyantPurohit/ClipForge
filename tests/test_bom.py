import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from bom import calendar, production, queue
from uploader.router import UploadResult, UploadUncertain


class CalendarTests(unittest.TestCase):
    def test_pacific_holidays_and_early_close(self):
        evening = datetime(2026, 12, 23, 20, tzinfo=calendar.PACIFIC)
        plan = calendar.plan(evening)
        self.assertEqual(plan["AMC"].hour, 10)
        self.assertEqual(plan["before_close"].minute, 30)
        self.assertEqual(plan["next_evening_utc"], "04:00")
        holiday = calendar.plan(evening.replace(day=24))
        self.assertFalse(holiday["plan_tonight"])
        self.assertEqual(holiday["trading_day"], date(2026, 12, 28))
        sunday = calendar.plan(evening.replace(month=7, day=12))
        self.assertTrue(sunday["plan_tonight"])
        self.assertEqual(sunday["next_evening_utc"], "03:00")

    def test_calendar_checks_date_and_repeated_pages(self):
        html = """
        <div data-testid="calendar-event-pill" class="selected">
        <a href="/calendar?day=2026-12-22">2 Earnings</a></div>
        <tr data-testid="data-table-v2-row"><td data-testid-cell="ticker">TEST</td>
        <td data-testid-cell="eventname">Q1 2027</td><td data-testid-cell="companyshortname">Test</td>
        <td data-testid-cell="startdatetimetype">BMO</td><td data-testid-cell="intradaymarketcap">10B</td></tr>
        """
        with self.assertRaises(ValueError):
            calendar.parse_page(html, date(2026, 12, 23))
        with (patch("bom.calendar.requests.get", return_value=Mock(text=html)),
              self.assertRaisesRegex(ValueError, "repeated")):
            calendar.discover(date(2026, 12, 22))


class ManagerTests(unittest.TestCase):
    key = "test-q1-fy2027"
    second = "two-q4-fy2026"
    day = date(2026, 12, 22)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.clock = datetime(2026, 12, 22, 5, tzinfo=calendar.PACIFIC)
        for setting in (patch.object(queue, "ROOT", root / "bom"),
                        patch.object(production, "OUTPUT", root),
                        patch.object(queue, "now", side_effect=lambda: self.clock)):
            setting.start()
            self.addCleanup(setting.stop)
        self.db = queue.connect()
        self.addCleanup(self.db.close)
        queue.propose(self.db, self.key, self.day, "BMO", 1, "morning")
        queue.propose(self.db, self.second, self.day, "AMC", 2, "evening")

    def row(self):
        return queue.get(self.db, self.key)

    def test_approval_timing_priority_and_recovery(self):
        with self.assertRaises(ValueError):
            queue.require_due(self.row())
        with self.assertRaises(ValueError):
            queue.decide(self.db, "approve", [self.key, "bad"], "reply")
        self.assertEqual(self.row()["status"], "proposed")
        queue.decide(self.db, "approve", [self.key, self.second], "reply")
        queue.decide(self.db, "prioritize", [self.second])
        self.assertEqual(queue.pending(self.db)[0]["id"], self.second)
        with self.assertRaises(ValueError):
            queue.require_due(queue.get(self.db, self.second))
        queue.defer(self.db, self.row(), "Waiting for call")
        with self.assertRaises(ValueError):
            queue.require_due(self.row())
        self.clock = self.clock.replace(day=28, hour=15)
        db = queue.connect()
        self.addCleanup(db.close)
        queue.require_due(queue.get(db, self.key))
        self.assertIn("Waiting for call", queue.handover(db))
        queue.propose(db, self.second, date(2026, 12, 29), "BMO", 1, "moved")
        self.assertEqual(queue.get(db, self.second)["approval"], "reply")
        with self.assertRaises(ValueError):
            queue.require_due(queue.get(db, self.second))

    def test_cancellation_and_worker_lock(self):
        queue.decide(self.db, "approve", [self.key], "reply")
        old = self.row()
        with queue.worker():
            with self.assertRaises(ValueError), queue.worker():
                self.fail("Concurrent worker entered")
            queue.decide(self.db, "cancel", [self.key])
            with self.assertRaises(ValueError):
                queue.checkpoint(self.db, old, "rendered", digest="abc")
        self.assertEqual(self.row()["status"], "cancelled")
        with self.assertRaises(ValueError):
            queue.decide(self.db, "approve", [self.key], "reply")

    def prepare(self):
        queue.decide(self.db, "approve", [self.key], "reply")
        folder = production.OUTPUT / self.key
        folder.mkdir()
        self.video = folder / "final_short.mp4"
        self.video.write_bytes(b"video")
        self.log = folder / "gpu-render-final.log"
        self.log.write_text(f"GPU (h264_nvenc, cuda_frames=True)\nVideo rendered: {self.video}")
        stage = {"provider": "openai", "connection": "codex_cli"}
        images = [dict(stage, fingerprint=str(i), image_backend="codex_cli") for i in range(3)]
        generation = {"research": stage, "script": stage, "image": dict(stage, artifacts=images)}
        (folder / "generation.json").write_text(json.dumps(generation))
        (folder / "research.json").write_text(json.dumps({
            "ticker": "TEST", "quarter": "Q1", "fy": "FY2027", "earnings_call": {"transcript_found": True}}))
        (folder / "script.json").write_text("{}")
        (folder / "upload-metadata.json").write_text(json.dumps({"title": "Test", "description": "", "tags": []}))
        (folder / "fact-check.md").write_text("https://www.sec.gov/Archives/test https://example.test/call")
        queue.checkpoint(self.db, self.row(), "rendered", digest=production.file_hash(self.video))
        probe = {"format": {"duration": 81}, "streams": [
            {"codec_type": "video", "width": 1080, "height": 1920}, {"codec_type": "audio"}]}
        self.adapter = Mock(destination_id=production.CHANNEL)
        for setting in (patch("bom.production.subprocess.check_output", return_value=json.dumps(probe)),
                        patch("bom.production.channel", return_value=self.adapter)):
            setting.start()
            self.addCleanup(setting.stop)
        production.review(self.db, self.row())

    def test_verified_upload_once_even_after_regeneration(self):
        self.prepare()
        self.adapter.upload.return_value = UploadResult("submitted", provider_id="post")
        production.publish(self.db, self.row())
        self.adapter.get_post_status.return_value = {"status": "sent", "externalLink": "https://youtube.test"}
        with patch("bom.production.public_video", side_effect=[False, True]):
            with self.assertRaises(ValueError):
                production.verify(self.db, self.row())
            production.verify(self.db, self.row())
        self.video.write_bytes(b"rerendered")
        queue.propose(self.db, self.key, self.day, "AMC", 1, "duplicate")
        with self.assertRaises(ValueError):
            queue.decide(self.db, "approve", [self.key], "again")
        with self.assertRaises(ValueError):
            production.publish(self.db, self.row())
        self.assertEqual(self.row()["status"], "published")
        self.adapter.upload.assert_called_once()

    def test_lost_response_stays_locked(self):
        self.prepare()
        self.adapter.upload.side_effect = UploadUncertain("unknown")
        with self.assertRaises(ValueError):
            production.publish(self.db, self.row())
        for operation in (production.verify, production.publish):
            with self.assertRaises(ValueError):
                operation(self.db, self.row())
        self.adapter.upload.assert_called_once()
        self.assertEqual(self.row()["status"], "submitting")

    def test_crash_after_buffer_acceptance(self):
        self.prepare()
        self.adapter.upload.return_value = UploadResult("submitted", provider_id="post")
        production.publish(self.db, self.row())
        with self.db:
            self.db.execute("UPDATE reports SET status='submitting',post=NULL WHERE id=?", (self.key,))
        self.adapter.get_post_status.return_value = {"status": "sent", "externalLink": "https://youtube.test"}
        with patch("bom.production.public_video", return_value=True):
            production.verify(self.db, self.row())
        self.adapter.get_post_status.assert_called_once_with("post")
        self.assertEqual(self.row()["status"], "published")

    def test_changed_cut_or_cpu_fallback_blocks_upload(self):
        self.prepare()
        self.video.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            production.publish(self.db, self.row())
        self.log.write_text(self.log.read_text() + "retrying with CPU libx264")
        with self.assertRaisesRegex(ValueError, "fallback"):
            production.publish(self.db, self.row())
        self.adapter.upload.assert_not_called()

    def test_upload_snapshot_cannot_replace_audited_video(self):
        self.prepare()
        request, _, _ = production.audit(self.key)
        self.video.write_bytes(b"changed during upload")
        router = production.UploadRouter({"youtube": self.adapter}, production.OUTPUT / "uploads.sqlite3")
        result = router.publish({"youtube": request})["youtube"]
        self.assertEqual(result.status, "failed")
        self.adapter.upload.assert_not_called()
