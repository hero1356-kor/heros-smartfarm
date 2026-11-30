"""붉은 꽃 확인과 꽃 알림 흐름 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import bloom  # noqa: E402
import sprout  # noqa: E402
import sprout_check  # noqa: E402
from test_sprout import SIZE, pot_photo  # noqa: E402  같은 폴더의 가짜 화분 사진

try:
    from PIL import Image
except ImportError:
    Image = None

FLOWER = (190, 35, 45)
PINK = (235, 120, 170)
MAGENTA = (200, 60, 150)
FLOWER_SPOTS = [(430, 1000, 14), (600, 1080, 14), (520, 1180, 12), (380, 1120, 10)]


def flowers(extra=()):
    return pot_photo([(x, y, r, FLOWER) for x, y, r in FLOWER_SPOTS] + list(extra))


@unittest.skipIf(Image is None, "Pillow 없음")
class RedCheckTest(unittest.TestCase):
    roi = sprout_check.BLOOM_ROI

    def test_bare_pot_has_no_red(self):
        result = sprout_check.analyse(pot_photo(), pot_photo(), self.roi, "red")
        self.assertEqual((result["hit_px"], result["blobs"]), (0, []))
        self.assertEqual(result["mode"], "red")

    def test_painted_flowers_are_found_with_zones(self):
        result = sprout_check.analyse(flowers(), pot_photo(), self.roi, "red")
        self.assertEqual(len(result["blobs"]), len(FLOWER_SPOTS))   # 꽃 네 송이가 따로 잡힌다

    def test_pink_and_magenta_flowers_are_found(self):
        for color in (PINK, MAGENTA):
            result = sprout_check.analyse(pot_photo([(505, 900, 14, color)]), pot_photo(), self.roi, "red")
            self.assertTrue(result["blobs"], color)

    def test_brown_and_reddish_stem_colors_are_not_flowers(self):
        stems = [(505, 900, 14, (160, 90, 80)), (420, 1000, 14, (110, 70, 45))]   # 붉은빛 줄기, 갈색 흙
        result = sprout_check.analyse(pot_photo(stems), pot_photo(), self.roi, "red")
        self.assertEqual(result["blobs"], [])

    def test_tiny_red_speck_is_not_a_flower(self):
        result = sprout_check.analyse(pot_photo([(505, 900, 4, FLOWER)]), pot_photo(), self.roi, "red")
        self.assertEqual(result["blobs"], [])

    def test_flower_high_above_the_pot_is_inside_the_area(self):
        result = sprout_check.analyse(pot_photo([(505, 520, 14, PINK)]), pot_photo(), self.roi, "red")
        self.assertTrue(result["blobs"])

    def test_purple_edge_turning_pink_is_not_a_flower(self):
        """기준 사진에서 보랏빛이던 포스터 가장자리가 노출 변화로 분홍이 되어도 꽃이 아니다 (11/29 타임랩스 오탐)."""
        before = pot_photo([(330, 800, 40, (150, 60, 170))])        # 색상 약 287°
        after = pot_photo([(330, 800, 40, (190, 50, 150))])         # 색상 약 317°, 꽃 색 범위
        self.assertEqual(sprout_check.analyse(after, before, self.roi, "red")["blobs"], [])

    def test_flower_in_front_of_dark_cloth_is_found(self):
        before = pot_photo([(600, 700, 60, (28, 25, 44))])          # 보랏빛 조명 아래 어두운 천
        after = pot_photo([(600, 700, 60, (28, 25, 44)), (600, 700, 14, PINK)])
        self.assertTrue(sprout_check.analyse(after, before, self.roi, "red")["blobs"])

    def test_static_red_object_in_baseline_is_ignored(self):
        patch = [(330, 1000, 40, (200, 40, 60))]
        result = sprout_check.analyse(pot_photo(patch), pot_photo(patch), self.roi, "red")
        self.assertEqual(result["blobs"], [])

    def test_new_flower_found_after_pot_moved(self):
        patch = [(330, 1000, 40, (200, 40, 60))]
        before = pot_photo(patch)
        moved = Image.new("RGB", SIZE, (30, 30, 40))
        moved.paste(flowers(patch), (60, 0))
        result = sprout_check.analyse(moved, before, self.roi, "red")
        self.assertLessEqual(abs(result["shift"][0] - 60), 3, result["shift"])
        self.assertTrue(result["blobs"])

    def test_green_mode_ignores_red_flowers(self):
        result = sprout_check.analyse(flowers(), pot_photo(), sprout_check.DEFAULT_ROI, "green")
        self.assertEqual(result["blobs"], [])

    def test_program_red_flag(self):
        with tempfile.TemporaryDirectory() as d:
            frame, base = Path(d) / "f.jpg", Path(d) / "b.jpg"
            flowers().save(frame, quality=90)
            pot_photo().save(base, quality=90)
            done = subprocess.run([sys.executable, str(HERE.parent / "sprout_check.py"), "--red", str(frame), str(base)],
                                  capture_output=True, text=True, timeout=60, env=dict(os.environ))
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["mode"], "red")
        self.assertTrue(result["blobs"])


class FlowerWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.frame = self.dir / "frame.jpg"
        self.frame.write_bytes(b"\xff\xd8 fake")
        self.results = []
        self.sent = []
        self.clock = datetime(2027, 1, 1, 9, 0, tzinfo=sprout.KST)

    def runner(self, frame, baseline):
        return self.results.pop(0)

    def baseline_bytes(self):
        return (self.dir / "sprout_baseline.jpg").read_bytes()

    def test_baseline_is_refreshed_daily_while_nothing_is_seen(self):
        w = self.watch()
        self.frame.write_bytes(b"\xff\xd8 day1")
        self.results = [self.seen(), self.seen(), self.seen()]
        w.check(self.frame, "2026-11-29", refresh_hours=24)          # 기준 사진
        self.frame.write_bytes(b"\xff\xd8 day1 later")
        self.clock = datetime(2027, 1, 1, 20, 0, tzinfo=sprout.KST)
        w.check(self.frame, "2026-11-29", refresh_hours=24)          # 11시간 뒤: 그대로
        self.assertEqual(self.baseline_bytes(), b"\xff\xd8 day1")
        self.frame.write_bytes(b"\xff\xd8 day2")
        self.clock = datetime(2027, 1, 2, 9, 30, tzinfo=sprout.KST)
        w.check(self.frame, "2026-11-29", refresh_hours=24)          # 하루 넘음: 새로
        self.assertEqual(self.baseline_bytes(), b"\xff\xd8 day2")
        self.assertEqual(w.status()["baseline_at"], "2027-01-02 09:30")

    def test_baseline_is_kept_while_something_is_seen_or_refresh_is_off(self):
        w = self.watch()
        self.frame.write_bytes(b"\xff\xd8 base")
        self.results = [self.seen(), self.seen("중앙"), self.seen()]
        w.check(self.frame, "2026-11-29", refresh_hours=24)
        self.frame.write_bytes(b"\xff\xd8 later")
        self.clock = datetime(2027, 1, 3, 9, 0, tzinfo=sprout.KST)
        w.check(self.frame, "2026-11-29", refresh_hours=24)          # 뭔가 보이면 바꾸지 않는다
        w.check(self.frame, "2026-11-29")                            # 알림 기간에는 바꾸지 않는다
        self.assertEqual(self.baseline_bytes(), b"\xff\xd8 base")

    def watch(self):
        return sprout.SproutWatch(self.dir, self.runner, lambda kind, msg: self.sent.append((kind, msg)),
                                  now=lambda: self.clock, kind="flower", label="꽃이 핀 것 같아요")

    @staticmethod
    def seen(*zones, bright=70):
        return {"ok": True, "bright": bright, "hit_px": 10 * len(zones), "new_px": 10 * len(zones),
                "blobs": [{"px": 10, "zone": z} for z in zones]}

    def test_seen_before_window_is_remembered_and_alerted_later(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen("중앙"), self.seen(), self.seen()]
        for _ in range(4):
            w.check(self.frame, "2026-11-29", may_alert=False)     # 예상일 2주 전이 아니면 알리지 않는다
        self.assertTrue(w.detected())
        self.assertFalse(w.done())
        self.assertEqual(self.sent, [])
        w.check(self.frame, "2026-11-29", may_alert=True)          # 기간이 되면 한 번 알린다
        self.assertEqual(self.sent, [("flower", "꽃이 핀 것 같아요 (사진 기준 중앙). 카메라로 직접 확인해 주세요.")])
        self.assertTrue(w.done())
        w.check(self.frame, "2026-11-29", may_alert=True)          # 알린 뒤에는 꽃을 다시 세거나 다시 알리지 않는다
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.results, [])

    def test_alert_message_uses_its_own_label(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("왼쪽 위"), self.seen("왼쪽 위"), self.seen("왼쪽 위")]
        for _ in range(4):
            w.check(self.frame, "2026-11-29")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "flower")
        self.assertIn("꽃이 핀 것 같아요", self.sent[0][1])
        self.assertNotIn("싹", self.sent[0][1])

    def test_old_saved_detection_is_not_alerted_again(self):
        (self.dir / "sprout.json").write_text(json.dumps({
            "started_on": "2026-11-29", "has_baseline": True, "detected_at": "2027-01-10 09:00",
            "zones": ["중앙"], "streak": 3, "last": None}), encoding="utf-8")
        w = self.watch()
        self.assertTrue(w.done())
        self.results = [self.seen()]
        w.check(self.frame, "2026-11-29", may_alert=True)
        self.assertEqual(self.sent, [])

    def test_restart_keeps_pending_alert(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen("중앙")]
        for _ in range(4):
            w.check(self.frame, "2026-11-29", may_alert=False)
        again = self.watch()                                        # 게이트웨이 재시작
        self.assertTrue(again.detected())
        self.assertFalse(again.done())
        self.results.append(self.seen())
        again.check(self.frame, "2026-11-29", may_alert=True)
        self.assertEqual(len(self.sent), 1)


class ObservedStageTest(unittest.TestCase):
    def test_stage_from_detections(self):
        none = {"detected_at": None}
        sprout_seen = {"detected_at": "2026-12-05 09:00"}
        flower_seen = {"detected_at": "2027-01-20 09:00"}
        self.assertIsNone(sprout.observed_stage(none, none))
        self.assertEqual(sprout.observed_stage(sprout_seen, none), "새싹")
        self.assertEqual(sprout.observed_stage(sprout_seen, flower_seen), "꽃")
        self.assertEqual(sprout.observed_stage(none, flower_seen), "꽃")
        self.assertIsNone(sprout.observed_stage(None, None))


class FlowerWindowTest(unittest.TestCase):
    def test_window_opens_two_weeks_before_expected_date(self):
        self.assertFalse(bloom.flower_window_open("2026-11-29", "balsam", date(2027, 1, 8)))
        self.assertTrue(bloom.flower_window_open("2026-11-29", "balsam", date(2027, 1, 9)))
        self.assertTrue(bloom.flower_window_open("2026-11-29", "balsam", date(2027, 2, 1)))

    def test_no_window_for_other_plants_or_no_start(self):
        self.assertFalse(bloom.flower_window_open("2026-11-29", "basil", date(2027, 2, 1)))
        self.assertFalse(bloom.flower_window_open(None, "balsam", date(2027, 2, 1)))


if __name__ == "__main__":
    unittest.main()
