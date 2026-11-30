"""학습 자료 수집 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import dataset  # noqa: E402


class DatasetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "timelapse").mkdir()
        self.photo = self.root / "timelapse" / "20261206-091500.jpg"
        self.photo.write_bytes(b"\xff\xd8 original")
        self.clock = datetime(2026, 12, 6, 9, 15, 3, tzinfo=dataset.KST)
        self.set = dataset.Dataset(self.root / "state" / "dataset", self.root, now=lambda: self.clock, daily_cap=3)

    def lines(self):
        return [json.loads(line) for line in self.set.index.read_text(encoding="utf-8").splitlines()]

    def test_timelapse_photo_is_listed_without_a_copy(self):
        self.set.reference("iphone", "full", self.photo, {"roi": [0.4, 0.7, 0.2, 0.07], "soil_raw": 1048})
        line = self.lines()[0]
        self.assertEqual(line["file"], "timelapse/20261206-091500.jpg")
        self.assertEqual((line["camera"], line["kind"], line["time"]), ("iphone", "full", "2026-12-06 09:15:03"))
        self.assertEqual((line["roi"], line["soil_raw"]), ([0.4, 0.7, 0.2, 0.07], 1048))
        self.assertEqual([p.name for p in self.set.directory.rglob("*.jpg")], [])

    def test_saved_photo_has_the_naming_rule_and_a_line(self):
        first = self.set.save("webcam", "cand", self.photo, {"blobs": [{"box": [1, 2, 3, 4]}]})
        second = self.set.save("webcam", "cand", self.photo, {})
        self.assertEqual(first, "state/dataset/webcam/2026-12-06/20261206-091503_webcam_cand_01.jpg")
        self.assertTrue(second.endswith("_webcam_cand_02.jpg"))
        self.assertEqual((self.root / first).read_bytes(), b"\xff\xd8 original")
        self.assertEqual(self.lines()[0]["blobs"], [{"box": [1, 2, 3, 4]}])

    def test_metadata_cannot_overwrite_the_file_or_time(self):
        self.set.save("iphone", "cand", self.photo, {"file": "x", "time": "y", "camera": "z", "streak": 2})
        line = self.lines()[0]
        self.assertTrue(line["file"].startswith("state/dataset/iphone/"))
        self.assertEqual((line["camera"], line["streak"]), ("iphone", 2))

    def test_daily_cap_is_per_camera_and_kind(self):
        saved = [self.set.save("iphone", "cand", self.photo) for _ in range(5)]
        self.assertEqual(sum(path is not None for path in saved), 3)
        self.assertEqual(len(self.lines()), 3)
        self.assertIsNotNone(self.set.save("iphone", "stack", self.photo))
        self.assertIsNotNone(self.set.save("webcam", "cand", self.photo))
        self.clock = datetime(2026, 12, 7, 6, 0, tzinfo=dataset.KST)
        self.assertIsNotNone(self.set.save("iphone", "cand", self.photo))


if __name__ == "__main__":
    unittest.main()
