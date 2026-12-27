import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from bom import calendar, production, queue
from uploader.router import UploadRejected, UploadResult, UploadRouter, UploadUncertain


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

    def accepted_upload(self):
        self.adapter.upload.return_value = UploadResult("uploaded", "abcdefghijk", privacy="public")
        self.adapter.videos.return_value = {"abcdefghijk": {
            "status": {"privacyStatus": "public", "uploadStatus": "processed"},
            "processingDetails": {"processingStatus": "succeeded"},
        }}

    def test_verified_upload_once_even_after_regeneration(self):
        self.prepare()
        self.accepted_upload()
        accepted = production.publish(self.db, self.row())
        self.assertIs(accepted.synthetic_media_requested, True)
        self.assertIsNone(accepted.synthetic_media_echoed)
        self.assertIn("Check YouTube Studio", accepted.disclosure_message)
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

    def test_crash_after_receipt_written(self):
        self.prepare()
        self.accepted_upload()
        self.adapter.upload.return_value = UploadResult("uploaded", "abcdefghijk", privacy="public",
                                                        synthetic_media_echoed=True)
        production.publish(self.db, self.row())
        with self.db:
            self.db.execute("UPDATE reports SET status='submitting',video_id=NULL WHERE id=?", (self.key,))
        with patch("bom.production.public_video", return_value=True):
            production.verify(self.db, self.row())
        self.adapter.videos.assert_called_once_with(["abcdefghijk"])
        self.assertEqual(self.row()["status"], "published")
        saved = production.receipt(self.row()["digest"])
        self.assertIs(saved.synthetic_media_requested, True)
        self.assertIs(saved.synthetic_media_echoed, True)
        self.adapter.upload.assert_called_once()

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
        router = UploadRouter({"youtube": self.adapter}, production.OUTPUT / "uploads.sqlite3")
        result = router.publish({"youtube": request})["youtube"]
        self.assertEqual(result.status, "failed")
        self.adapter.upload.assert_not_called()

    def test_processing_and_private_results_stay_submitted(self):
        self.prepare()
        self.accepted_upload()
        production.publish(self.db, self.row())
        item = self.adapter.videos.return_value["abcdefghijk"]
        item["processingDetails"]["processingStatus"] = "processing"
        with patch("bom.production.public_video") as playback:
            with self.assertRaisesRegex(ValueError, "processing"):
                production.verify(self.db, self.row())
            item["processingDetails"]["processingStatus"] = "succeeded"
            item["status"]["privacyStatus"] = "private"
            with self.assertRaisesRegex(ValueError, "not public"):
                production.verify(self.db, self.row())
            playback.assert_not_called()
        self.assertEqual(self.row()["status"], "submitted")

    def test_daily_limit_preserves_audit(self):
        self.prepare()
        original = self.row()
        self.adapter.upload.side_effect = UploadRejected("Quota exceeded.", "quotaExceeded")
        with self.assertRaisesRegex(ValueError, "Quota"):
            production.publish(self.db, self.row())
        row = self.row()
        self.assertEqual(row["status"], "audited")
        self.assertEqual(row["audit"], original["audit"])
        self.assertEqual(row["due"], int(production.retry_time("quotaExceeded").timestamp()))


class MigrationTests(unittest.TestCase):
    def test_migrate_archives_old_ids_and_locks_uncertain_receipts(self):
        import sqlite3
        from contextlib import closing

        from bom.migrate import migrate

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bom_root = root / "bom"
            archive = root / "archive"
            with patch.object(queue, "ROOT", bom_root), patch.object(production, "OUTPUT", root):
                with closing(queue.connect()) as db, db:
                    queue.propose(db, "test-q1-fy2027", date(2026, 12, 22), "BMO", 1, "reason")
                    db.execute("ALTER TABLE reports RENAME COLUMN video_id TO post")
                    db.execute("""UPDATE reports SET status='published', digest='done', post='legacy',
                        url='https://youtu.be/abcdefghijk', approval='owner', approved_at='saved', audit='stamp'""")
                key = ("youtube", production.CHANNEL)
                with closing(sqlite3.connect(root / "uploads.sqlite3")) as db, db:
                    db.execute("""CREATE TABLE uploads(platform TEXT, destination TEXT, digest TEXT,
                        status TEXT, video_id TEXT, url TEXT, privacy TEXT, message TEXT, provider_id TEXT,
                        PRIMARY KEY(platform,destination,digest))""")
                    db.executemany("INSERT INTO uploads VALUES (?,?,?,?,?,?,?,?,?)", [
                        (*key, "done", "uploaded", "", "https://youtu.be/abcdefghijk", "public", "", "legacy"),
                        (*key, "pending", "submitted", "", "", "", "", "old"),
                    ])
                with patch.object(production, "channel") as adapter:
                    adapter.return_value.videos.return_value = {"abcdefghijk": {}}
                    self.assertEqual(migrate(archive), (1, 2, 1))
                    self.assertEqual(migrate(archive), (0, 0, 0))
                    adapter.return_value.videos.assert_called_once_with(["abcdefghijk"])
                with closing(queue.connect()) as db:
                    row = queue.get(db, "test-q1-fy2027")
                    self.assertEqual(row["video_id"], "abcdefghijk")
                    self.assertEqual((row["approval"], row["approved_at"], row["audit"]), ("owner", "saved", "stamp"))
                    self.assertNotIn("post", row.keys())
                self.assertEqual(production.receipt("pending").status, "uncertain")
            with closing(sqlite3.connect(archive / "uploads.sqlite3")) as db:
                self.assertEqual(db.execute("SELECT provider_id FROM uploads WHERE digest='done'").fetchone(),
                                 ("legacy",))
