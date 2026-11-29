"""타임랩스 저장 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gateway  # noqa: E402
import timelapse  # noqa: E402

JPEG = b"\xff\xd8" + b"\x00" * 1000 + b"\xff\xd9"


class SlotTest(unittest.TestCase):
    def test_quarter_hours(self):
        kst = timelapse.KST
        self.assertEqual(timelapse.slot_name(datetime(2026, 11, 29, 20, 0, tzinfo=kst), 15), "20261129-200000")
        self.assertEqual(timelapse.slot_name(datetime(2026, 11, 29, 20, 14, 59, tzinfo=kst), 15), "20261129-200000")
        self.assertEqual(timelapse.slot_name(datetime(2026, 11, 29, 20, 15, tzinfo=kst), 15), "20261129-201500")
        self.assertEqual(timelapse.slot_name(datetime(2026, 11, 29, 20, 44, tzinfo=kst), 15), "20261129-203000")
        self.assertEqual(timelapse.slot_name(datetime(2026, 11, 29, 23, 59, tzinfo=kst), 15), "20261129-234500")

    def test_interval_rejects_odd_values(self):
        self.assertEqual(timelapse.interval_minutes("15"), 15)
        self.assertEqual(timelapse.interval_minutes("7"), 15)
        self.assertEqual(timelapse.interval_minutes(None), 15)


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.when = datetime(2026, 11, 29, 20, 16, tzinfo=timelapse.KST)
        self.saver = timelapse.Saver(self.dir, 15, now=lambda: self.when)

    def test_one_file_per_slot(self):
        self.assertTrue(self.saver.needs_save())
        saved = self.saver.save(JPEG)
        self.assertEqual(saved.name, "20261129-201500.jpg")
        self.assertEqual(saved.read_bytes()[:2], b"\xff\xd8")
        self.assertIsNone(self.saver.save(JPEG))
        self.assertEqual(list(self.dir.glob("*.jpg")), [saved])
        self.assertFalse(list(self.dir.glob("*.tmp")))

    def test_rejects_non_jpeg(self):
        self.assertIsNone(self.saver.save(b"not a photo"))
        self.assertFalse(self.dir.exists() and any(self.dir.iterdir()))
        self.assertEqual(self.saver.last_error, "사진이 아니에요")

    def test_status_counts_today(self):
        self.saver.save(JPEG)
        later = timelapse.Saver(self.dir, 15, now=lambda: datetime(2026, 11, 29, 20, 30, tzinfo=timelapse.KST))
        later.save(JPEG)
        other_day = timelapse.Saver(self.dir, 15, now=lambda: datetime(2026, 11, 30, 0, 1, tzinfo=timelapse.KST))
        other_day.save(JPEG)
        status = self.saver.status()
        self.assertEqual(status["saved_today"], 2)
        self.assertEqual(status["saved_total"], 3)
        self.assertEqual(status["last_file"], "20261130-000000.jpg")
        self.assertEqual(status["interval_minutes"], 15)

    def test_frames_and_safe_path(self):
        self.saver.save(JPEG)
        later = timelapse.Saver(self.dir, 15, now=lambda: datetime(2026, 11, 29, 20, 30, tzinfo=timelapse.KST))
        later.save(JPEG)
        other = timelapse.Saver(self.dir, 15, now=lambda: datetime(2026, 11, 30, 0, 1, tzinfo=timelapse.KST))
        other.save(JPEG)
        (self.dir / "note.txt").write_bytes(b"no")
        listed = self.saver.frames()
        self.assertEqual(listed["days"], ["20261129", "20261130"])
        self.assertEqual([item["time"] for item in listed["frames"]], ["20:15", "20:30", "00:00"])
        self.assertEqual(listed["frames"][0]["at"], "2026-11-29 20:15")
        one_day = self.saver.frames("20261129")
        self.assertEqual(len(one_day["frames"]), 2)
        self.assertEqual(len(one_day["days"]), 2)
        with self.assertRaises(ValueError):
            self.saver.frames("29")
        saved = self.saver.frame_path("20261129-201500.jpg")
        self.assertEqual(saved.read_bytes(), JPEG)
        self.assertIsNone(self.saver.frame_path("../secret.jpg"))
        self.assertIsNone(self.saver.frame_path("note.txt"))
        self.assertIsNone(self.saver.frame_path("20261129-201500.jpg/../../etc/passwd"))


class BaselineTest(unittest.TestCase):
    def test_first_sample_is_silent(self):
        states = {}
        last = gateway.adopt_alerts(states, {
            "water_low": True,
            "climate_ok": True,
            "auto": {"locked": False, "last_water": "2026-11-29 18:00:00"},
        })
        self.assertTrue(states["water"]["bad"])
        self.assertFalse(states["climate"]["bad"])
        self.assertFalse(states["lock"]["bad"])
        self.assertEqual(last, "2026-11-29 18:00:00")
