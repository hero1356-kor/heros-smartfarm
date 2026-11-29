"""싹 감지 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests
사진 분석(sprout_check) 시험은 Pillow가 있을 때만 돈다.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sprout  # noqa: E402
import sprout_check  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

SIZE = (1080, 1920)
ROI_PX = (505, 1355, 300, 140)   # 기본 타원 (가운데 x, y, 반지름 x, y)


def pot_photo(greens=(), stones=True, light=1.0):
    """흙(갈색), 흰 돌, 검은 센서 기판이 있는 가짜 화분 사진. greens: (x, y, 크기, 색)."""
    def dim(color):
        return tuple(int(c * light) for c in color)
    image = Image.new("RGB", SIZE, dim((30, 30, 40)))
    draw = ImageDraw.Draw(image)
    cx, cy, rx, ry = ROI_PX
    draw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=dim((70, 45, 40)))
    if stones:
        draw.ellipse((300, 1260, 380, 1310), fill=dim((235, 235, 245)))
    draw.rectangle((690, 1130, 740, 1420), fill=dim((20, 20, 25)))
    for x, y, size, color in greens:
        draw.ellipse((x - size, y - size, x + size, y + size), fill=dim(color))
    return image


LEAF = (70, 125, 60)


@unittest.skipIf(Image is None, "Pillow 없음")
class CheckTest(unittest.TestCase):
    roi = sprout_check.DEFAULT_ROI

    def test_bare_soil_has_no_green(self):
        result = sprout_check.analyse(pot_photo(), pot_photo(), self.roi)
        self.assertEqual((result["green_px"], result["new_px"], result["blobs"]), (0, 0, []))
        self.assertGreater(result["bright"], 40)

    def test_new_sprout_found_with_zone(self):
        result = sprout_check.analyse(pot_photo([(505, 1355, 9, LEAF)]), pot_photo(), self.roi)
        self.assertEqual(len(result["blobs"]), 1)
        self.assertEqual(result["blobs"][0]["zone"], "중앙")
        result = sprout_check.analyse(pot_photo([(330, 1310, 9, LEAF), (680, 1400, 9, LEAF)]), pot_photo(), self.roi)
        self.assertEqual(sorted(b["zone"] for b in result["blobs"]), ["오른쪽 아래", "왼쪽 위"])

    def test_moved_pot_is_followed(self):
        """화분(또는 카메라)이 움직여도 기준 사진과 맞춰 본 뒤 같은 자리로 판단한다."""
        before = pot_photo()
        for dx, dy in ((60, 0), (-45, 30)):
            moved = Image.new("RGB", SIZE, (30, 30, 40))
            moved.paste(pot_photo([(505, 1355, 9, LEAF), (330, 1310, 9, LEAF)]), (dx, dy))
            result = sprout_check.analyse(moved, before, self.roi)
            self.assertLessEqual(abs(result["shift"][0] - dx), 3, result["shift"])
            self.assertLessEqual(abs(result["shift"][1] - dy), 3, result["shift"])
            self.assertEqual(sorted(b["zone"] for b in result["blobs"]), ["왼쪽 위", "중앙"])
            bare = Image.new("RGB", SIZE, (30, 30, 40))
            bare.paste(pot_photo(), (dx, dy))
            self.assertEqual(sprout_check.analyse(bare, before, self.roi)["blobs"], [])

    def test_tiny_speck_is_noise(self):
        result = sprout_check.analyse(pot_photo([(505, 1355, 2, LEAF)]), pot_photo(), self.roi)
        self.assertEqual(result["blobs"], [])

    def test_green_already_in_baseline_is_not_new(self):
        before = pot_photo([(505, 1355, 9, LEAF)])
        result = sprout_check.analyse(pot_photo([(505, 1355, 9, LEAF)]), before, self.roi)
        self.assertGreater(result["green_px"], 0)
        self.assertEqual(result["blobs"], [])

    def test_green_outside_pot_is_ignored(self):
        result = sprout_check.analyse(pot_photo([(150, 500, 30, LEAF)]), pot_photo(), self.roi)
        self.assertEqual(result["green_px"], 0)

    def test_dark_photo_is_dark(self):
        result = sprout_check.analyse(pot_photo(light=0.2), None, self.roi)
        self.assertLess(result["bright"], sprout.BRIGHT_MIN)

    def test_program_prints_json(self):
        with tempfile.TemporaryDirectory() as d:
            frame, base = Path(d) / "f.jpg", Path(d) / "b.jpg"
            pot_photo([(505, 1355, 9, LEAF)]).save(frame, quality=90)
            pot_photo().save(base, quality=90)
            done = subprocess.run([sys.executable, str(HERE.parent / "sprout_check.py"), str(frame), str(base)],
                                  capture_output=True, text=True, timeout=60, env=dict(os.environ))
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["blobs"][0]["zone"], "중앙")

    def test_bad_roi_is_reported(self):
        done = subprocess.run([sys.executable, str(HERE.parent / "sprout_check.py"), "/nonexistent.jpg"],
                              capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, FARM_SPROUT_ROI="1,2,3"))
        self.assertFalse(json.loads(done.stdout.strip().splitlines()[-1])["ok"])


class WatchTest(unittest.TestCase):
    """판단 흐름. 사진 분석은 가짜로 바꾼다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.frame = self.dir / "frame.jpg"
        self.frame.write_bytes(b"\xff\xd8 fake")
        self.results = []
        self.calls = []
        self.sent = []

    def runner(self, frame, baseline):
        self.calls.append(baseline)
        return self.results.pop(0)

    def watch(self):
        return sprout.SproutWatch(self.dir, self.runner, lambda kind, msg: self.sent.append((kind, msg)),
                                  now=lambda: datetime(2026, 12, 5, 9, 0))

    @staticmethod
    def seen(*zones, bright=70):
        return {"ok": True, "bright": bright, "green_px": 10 * len(zones), "new_px": 10 * len(zones),
                "blobs": [{"px": 10, "zone": z} for z in zones]}

    def test_first_bright_photo_becomes_baseline(self):
        w = self.watch()
        self.results = [self.seen(bright=10), self.seen(), self.seen()]
        w.check(self.frame, "2026-11-29")
        self.assertFalse(w.status()["has_baseline"])          # 어두우면 기준으로 안 쓴다
        w.check(self.frame, "2026-11-29")
        self.assertTrue((self.dir / "sprout_baseline.jpg").is_file())
        w.check(self.frame, "2026-11-29")
        self.assertEqual(self.calls, [None, None, self.dir / "sprout_baseline.jpg"])

    def test_alerts_once_after_three_in_a_row(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen("중앙", "왼쪽 위")]
        for _ in range(4):
            w.check(self.frame, "2026-11-29")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("중앙, 왼쪽 위", self.sent[0][1])
        self.assertIn("직접 확인", self.sent[0][1])
        self.assertTrue((self.dir / "sprout_found.jpg").is_file())
        w.check(self.frame, "2026-11-29")                        # 알린 뒤에는 분석하지 않는다
        self.assertEqual(len(self.calls), 4)
        again = self.watch()                                     # 다시 켜도 알린 상태를 기억한다
        self.assertTrue(again.detected())

    def test_a_gap_restarts_the_count(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen(), self.seen("중앙"), self.seen("중앙")]
        for _ in range(6):
            w.check(self.frame, "2026-11-29")
        self.assertEqual(self.sent, [])
        self.assertEqual(w.status()["streak"], 2)

    def test_analysis_error_is_skipped_and_recorded(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), {"ok": False, "error": "Pillow가 없어요"}]
        for _ in range(3):
            w.check(self.frame, "2026-11-29")
        self.assertEqual(w.status()["streak"], 1)
        self.assertEqual(w.status()["last"], {"time": "2026-12-05 09:00", "ok": False, "error": "Pillow가 없어요"})

    def test_dark_photos_do_not_break_the_count(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙", bright=5), self.seen("중앙"), self.seen("중앙")]
        for _ in range(5):
            w.check(self.frame, "2026-11-29")
        self.assertEqual(len(self.sent), 1)

    def test_new_start_date_starts_over(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen("중앙"), self.seen()]
        for _ in range(4):
            w.check(self.frame, "2026-11-29")
        self.assertTrue(w.detected())
        w.check(self.frame, "2026-12-10")
        self.assertFalse(w.detected())
        self.assertEqual(w.status()["started_on"], "2026-12-10")
        self.assertTrue(w.status()["has_baseline"])             # 새 기준 사진을 다시 잡았다


if __name__ == "__main__":
    unittest.main()
