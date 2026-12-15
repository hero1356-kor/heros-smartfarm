"""한 카메라가 화분 2개를 따로 보는지 시험. 텔레그램은 보내지 않는다.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gateway  # noqa: E402
import pot_zero  # noqa: E402
import sprout_check  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

ROIS = ("0.27,0.74,0.16,0.05", "0.74,0.74,0.16,0.05")
DAY = "2026-12-13"


def result(green=False, moved=False):
    blobs = [{"px": 20, "zone": "중앙", "at": [0.5, 0.5, 0.52, 0.52]}] if green else []
    return {"ok": True, "bright": 70, "hit_px": 0, "new_px": 0, "match": 0.3 if moved else 0.99, "moved": moved, "blobs": blobs}


class TwoPotWatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.frame = self.dir / "frame.jpg"
        self.frame.write_bytes(b"\xff\xd8 now")
        self.seen, self.next = [], {}                 # seen: 분석에 넘어간 환경 변수, next: 흙 영역 -> 다음 결과

        def runner(python, script, env):
            def run(frame, baseline):
                values = env()
                self.seen.append(values)
                return self.next.get(values["FARM_SPROUT_ROI"], result())
            return run

        self.sent = []
        self.marked = []

        def marker(python, script):
            def draw(photo, out, boxes):
                self.marked.append((photo, boxes))
                return True
            return draw

        for patch in (mock.patch.object(gateway, "check_runner", runner),
                      mock.patch.object(gateway, "mark_runner", marker),
                      mock.patch.object(gateway, "notify", lambda kind, message, telegram=True, photo=None:
                                        self.sent.append((kind, message, photo)))):
            patch.start()
            self.addCleanup(patch.stop)
        self.watchers, self.envs = gateway.pot_watchers((self.dir / "a", self.dir / "a" / "pot2"), ROIS, "script", {"X": "1"},
                                                        "{}에 싹이 난 것 같아요", "아이폰 카메라", "iphone")
        self.keys = [env()["FARM_SPROUT_ROI"] for env in self.envs]

    def check(self, times=1):
        for _ in range(times):
            for watcher in self.watchers:
                watcher.check(self.frame, DAY)

    def test_each_pot_has_its_own_area_and_knows_the_other(self):
        left, right = (env() for env in self.envs)
        self.assertEqual((left["FARM_SPROUT_ROI"], left["FARM_OTHER_ROI"]), (right["FARM_OTHER_ROI"], right["FARM_SPROUT_ROI"]))
        self.assertEqual(left["X"], "1")
        self.watchers[1].set_roi([0.7, 0.7, 0.15, 0.05])
        self.assertEqual(self.envs[0]()["FARM_OTHER_ROI"], "0.7000,0.7000,0.1500,0.0500")     # 바꾸면 바로 따라간다
        self.assertEqual(self.envs[0]()["FARM_SPROUT_ROI"], self.keys[0])

    def test_only_the_pot_with_a_sprout_alerts_by_name(self):
        self.check()                                  # 기준 사진
        self.next[self.keys[1]] = result(green=True)
        self.check(4)
        self.assertEqual(len(self.sent), 1)
        kind, message, photo = self.sent[0]
        self.assertEqual((kind, photo), ("sprout", self.dir / "a" / "pot2" / "sprout_found.jpg"))
        self.assertIn("오른쪽 화분(바질 2)", message)
        self.assertEqual([w.detected() for w in self.watchers], [False, True])
        self.next[self.keys[0]] = result(green=True)  # 다른 화분은 계속 보고 있다가 따로 알린다
        self.check(3)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("왼쪽 화분(바질 1)", self.sent[1][1])

    def test_each_pot_can_have_its_own_values(self):
        _, envs = gateway.pot_watchers((self.dir / "c", self.dir / "c" / "pot2"), ROIS, "script", {"X": "1", "Y": "0"},
                                       "{}", "위쪽 웹캠", "webcam", pot_env=({"Y": "left"}, {"Y": "right"}))
        self.assertEqual([(env()["X"], env()["Y"]) for env in envs], [("1", "left"), ("1", "right")])

    def test_watch_gets_spots_per_pot(self):
        self.check()
        found = result(green=True)
        found["blobs"][0].update(box=[30, 40, 36, 48], at=[0.2, 0.4, 0.3, 0.6])
        self.next[self.keys[1]] = found
        self.check(3)
        pots = gateway.sprout_marks(self.watchers)
        self.assertEqual([pot["marks"] for pot in pots], [[], [[0.25, 0.5]]])
        self.assertIsNone(pots[0]["detected_at"])
        self.assertTrue(pots[1]["detected_at"])

    def test_alert_photo_has_the_spot_circled(self):
        self.check()
        found = result(green=True)
        found["blobs"][0]["box"] = [30, 40, 36, 48]
        self.next[self.keys[1]] = found
        self.check(3)
        self.assertEqual(self.marked, [(self.watchers[1].found, [[30, 40, 36, 48]])])
        self.assertEqual(self.sent[-1][2], self.watchers[1].directory / "sprout_marked.jpg")

    def test_first_seen_and_list(self):
        self.check()
        self.assertIsNone(gateway.first_seen(self.watchers)["detected_at"])
        self.next[self.keys[1]] = result(green=True)
        self.check(3)
        self.assertTrue(gateway.first_seen(self.watchers)["detected_at"])
        self.assertEqual([p["name"] for p in gateway.pot_list(self.watchers)], list(gateway.POT_NAMES))

    def test_moved_camera_alerts_once_for_both_pots(self):
        self.check()
        self.next = {key: result(moved=True) for key in self.keys}
        self.check(3)
        self.assertEqual([w.status()["needs_roi"] for w in self.watchers], [True, True])
        self.assertEqual([kind for kind, _, _ in self.sent], ["camera"])


class CameraAlertTest(unittest.TestCase):
    def test_quiet_time(self):
        sent, now = [], [0]
        with mock.patch.object(gateway, "notify", lambda kind, message, photo=None: sent.append(message)):
            tell = gateway.camera_alert(quiet=600, clock=lambda: now[0])
            for at, message in ((0, "a"), (60, "b"), (601, "c")):
                now[0] = at
                tell(message)
        self.assertEqual(sent, ["a", "c"])


@unittest.skipIf(Image is None, "Pillow 없음")
class OtherPotTest(unittest.TestCase):
    """다른 화분에 물을 줘서 흙색이 크게 바뀌어도 카메라가 옮겨졌다고 보지 않는다."""

    @staticmethod
    def scene(right):
        image = Image.new("RGB", (600, 450), (70, 72, 76))
        draw = ImageDraw.Draw(image)
        for n in range(8):
            draw.line((n * 85, 0, n * 85 + 20, 450), fill=(105, 106, 110), width=5)
        draw.ellipse((40, 220, 260, 420), fill=(60, 48, 38))
        draw.ellipse((320, 200, 580, 440), fill=right)
        return image

    def test_wet_soil_in_the_other_pot_is_not_a_move(self):
        left, right = (0.25, 0.711, 0.17, 0.2), (0.75, 0.711, 0.22, 0.27)
        dry, wet = self.scene((170, 140, 110)), self.scene((35, 26, 20))
        self.assertTrue(sprout_check.analyse(wet, dry, left)["moved"])                  # 빼지 않으면 오판한다
        self.assertFalse(sprout_check.analyse(wet, dry, left, other=right)["moved"])


class GuideTest(unittest.TestCase):
    """대시보드 위치 안내선의 영점: 화분 2개를 따로 저장하고, 기준 사진이 바뀐 뒤의 사진만 새 자리로 자른다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "pot_zero.json"
        self.zero = pot_zero.PotZero(self.path, now=lambda: pot_zero.parse_when("2026-12-13 14:00"))
        self.zero.set(16, 48, effective_from="2026-12-07 22:03")            # 화분 1개 때의 기록
        self.pots = [{"dx": 0, "dy": 0}, {"dx": 24, "dy": -4}]

    def test_each_pot_is_saved(self):
        self.zero.set(12, -2, ref=pot_zero.PAIR_REF, pots=self.pots)
        status = pot_zero.PotZero(self.path, now=lambda: pot_zero.parse_when("2026-12-13 14:01")).status()
        self.assertEqual((status["pots"], status["ref"]), (self.pots, pot_zero.PAIR_REF))
        self.assertEqual(status["box"]["w"], pot_zero.BOXES[pot_zero.PAIR_REF][2])
        self.assertNotIn("pots", status["history"][0])
        self.zero.now = lambda: pot_zero.parse_when("2026-12-13 14:05")      # 조금 뒤 같은 자리를 또 누른다
        self.assertFalse(self.zero.set(12, -2, ref=pot_zero.PAIR_REF, pots=self.pots)["changed"])
        self.assertTrue(self.zero.set(12, -2, ref=pot_zero.PAIR_REF, pots=self.pots[::-1])["changed"])

    def test_bad_pots_are_rejected(self):
        for bad in ([], {"dx": 0}, [1, 2], [{"dx": 0}], [{"dx": 0, "dy": 999}], "x"):
            with self.assertRaises(ValueError):
                self.zero.set(0, 0, ref=pot_zero.PAIR_REF, pots=bad)
        self.assertEqual(len(self.zero.status()["history"]), 1)

    def test_old_frames_keep_the_old_place(self):
        self.zero.set(16, 48, effective_from="2026-12-13 13:00", ref=pot_zero.PAIR_REF, pots=self.pots)
        boxes = []

        def crop(src, dst, box):
            boxes.append(box)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.name.encode())
            return True
        aligned = pot_zero.AlignedFrames(self.zero, Path(self.tmp.name) / "aligned", crop)
        for name in ("20261213-124500.jpg", "20261213-130000.jpg"):
            self.assertEqual(aligned.frame(Path(self.tmp.name) / name), name.encode())
        self.assertEqual(boxes, [pot_zero.crop_box(16, 48), pot_zero.crop_box(16, 48, ref=pot_zero.PAIR_REF)])
        self.assertNotEqual(boxes[0], boxes[1])
        # 같은 사진, 같은 숫자라도 기준이 다르면 저장해 둔 사진을 섞어 쓰지 않는다
        self.assertNotEqual(aligned.cache_path("a.jpg", 0, 0), aligned.cache_path("a.jpg", 0, 0, pot_zero.PAIR_REF))

    def test_page_uses_the_same_reference(self):
        page = (HERE.parent / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn("const GUIDE_REF = '{}';".format(pot_zero.PAIR_REF), page)


if __name__ == "__main__":
    unittest.main()
