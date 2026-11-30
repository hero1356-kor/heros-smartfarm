"""카메라를 옮겼을 때의 시험: 화분 찾기, 움직임 판단, 자동 재조정, 직접 지정.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests
"""
import random
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import aim  # noqa: E402
import pot_locate  # noqa: E402
import sprout  # noqa: E402
import sprout_check  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

SCRIPT = str(HERE.parent / "sprout_check.py")
SIZE = (800, 600)


def top_view(cx=360, cy=250, r=170, greens=(), turn=0, camera=(0, 0)):
    """위에서 본 화분: 바닥 무늬 위의 밝은 테두리, 어두운 흙, 흰 돌 몇 개."""
    rnd = random.Random(3)
    image = Image.new("RGB", (SIZE[0] * 2, SIZE[1] * 2), (46, 52, 48))
    draw = ImageDraw.Draw(image)
    ox, oy = SIZE[0] // 2, SIZE[1] // 2
    for n in range(-6, 22):                                              # 철망 (위치를 알 수 있는 무늬)
        draw.line((ox + n * 97 - 60, 0, ox + n * 97 + 140, SIZE[1] * 2), fill=(190, 192, 196), width=7)
        draw.line((0, oy + n * 131, SIZE[0] * 2, oy + n * 131 + 90), fill=(150, 150, 155), width=5)
    x, y = ox + cx, oy + cy
    draw.ellipse((x - r * 1.17, y - r * 1.17, x + r * 1.17, y + r * 1.17), fill=(205, 195, 180))
    draw.ellipse((x - r, y - r, x + r, y + r), fill=(42, 32, 26))
    for _ in range(140):                                                 # 흙 알갱이
        px, py = x + rnd.uniform(-0.8, 0.8) * r, y + rnd.uniform(-0.8, 0.8) * r
        shade = rnd.randint(25, 75)
        draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=(shade, shade - 6, shade - 10))
    for dx, dy in ((0.55, -0.35), (0.35, -0.5), (0.65, -0.1)):
        draw.ellipse((x + dx * r - 18, y + dy * r - 14, x + dx * r + 18, y + dy * r + 14), fill=(225, 222, 218))
    for gx, gy, gr in greens:                                            # 싹: 화분 가운데 기준 위치
        draw.ellipse((x + gx - gr, y + gy - gr, x + gx + gr, y + gy + gr), fill=(70, 170, 60))
    if turn:
        image = image.rotate(turn, resample=Image.BILINEAR, center=(ox + SIZE[0] / 2, oy + SIZE[1] / 2))
    return image.crop((ox - camera[0], oy - camera[1], ox - camera[0] + SIZE[0], oy - camera[1] + SIZE[1]))


def truth(cx=360, cy=250, r=170):
    return (cx / SIZE[0], cy / SIZE[1], r / SIZE[0], r / SIZE[1])


@unittest.skipIf(Image is None, "Pillow 없음")
class LocateTest(unittest.TestCase):
    def test_finds_the_pot_where_it_is(self):
        for cx, cy, r in ((360, 250, 170), (520, 360, 150), (300, 200, 210)):
            found = pot_locate.locate(top_view(cx, cy, r))
            self.assertIsNotNone(found, (cx, cy, r))
            self.assertGreater(sprout.overlap(found["roi"], truth(cx, cy, r)), 0.75, found)

    def test_reports_the_cut_side(self):
        found = pot_locate.locate(top_view(380, 120, 180))
        self.assertIsNotNone(found)
        self.assertIn("위", found["clipped"])

    def test_scene_without_pot_is_not_found(self):
        self.assertIsNone(pot_locate.locate(Image.new("RGB", SIZE, (120, 110, 100))))
        self.assertIsNone(pot_locate.locate(top_view(2000, 2000, 170)))      # 철망만 보인다


@unittest.skipIf(Image is None, "Pillow 없음")
class MovedTest(unittest.TestCase):
    roi = truth()

    def check(self, now):
        return sprout_check.analyse(now, top_view(), self.roi, "green")

    def test_still_camera_and_small_changes_are_not_moved(self):
        cases = {"그대로": top_view(), "화분만 살짝 밀림": top_view(376, 256), "카메라 조금 이동": top_view(camera=(20, 10)),
                 "싹이 남": top_view(greens=[(0, 0, 12)])}
        for name, now in cases.items():
            result = self.check(now)
            self.assertFalse(result["moved"], (name, result["match"], result["shift"]))

    def test_darker_light_is_not_moved(self):
        dim = top_view().point(lambda v: int(v * 0.7))
        self.assertFalse(self.check(dim)["moved"])

    def test_big_shift_turn_and_zoom_are_moved(self):
        zoomed = top_view().resize((1000, 750)).crop((100, 75, 900, 675))
        for name, now in (("이동", top_view(camera=(150, 80))), ("크게 밀림", top_view(520, 330)),
                          ("회전", top_view(turn=14)), ("확대", zoomed)):
            result = self.check(now)
            self.assertTrue(result["moved"], (name, result["match"], result["shift"]))

    def test_bigger_pot_needs_bigger_blob(self):
        small = sprout_check.analyse(top_view(), top_view(), self.roi, "green", blob_ratio=0.0001)
        large = sprout_check.analyse(top_view(), top_view(), self.roi, "green", blob_ratio=0.002)
        self.assertGreater(large["blob_min"], small["blob_min"])
        self.assertEqual(small["blob_min"], max(sprout_check.BLOB_MIN["green"], round(0.0001 * small["roi_px"])))

    def test_flower_area_follows_the_soil(self):
        got = sprout_check.bloom_from_soil(sprout_check.DEFAULT_ROI)
        for a, b in zip(got, sprout_check.BLOOM_ROI):
            self.assertAlmostEqual(a, b, places=2)


class WatchMoveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.frame = self.dir / "frame.jpg"
        self.frame.write_bytes(b"\xff\xd8 now")
        self.results, self.found, self.told, self.alerts = [], [], [], []

    def watch(self, auto=True, default=(0.4, 0.3, 0.2, 0.25)):
        return sprout.SproutWatch(self.dir / "w", lambda frame, base: self.results.pop(0),
                                  lambda kind, msg: self.alerts.append(msg), now=lambda: datetime(2026, 11, 30, 9, 0),
                                  default_roi=default, locate=(lambda frame: self.found.pop(0)) if auto else None,
                                  camera="위쪽 웹캠", camera_notify=self.told.append)

    @staticmethod
    def result(moved=False, blobs=0):
        return {"ok": True, "bright": 70, "hit_px": 0, "new_px": 0, "match": 0.3 if moved else 0.99, "moved": moved,
                "blobs": [{"px": 20, "zone": "중앙"}] * blobs}

    @staticmethod
    def place(cx, cy, cut=()):
        return {"roi": (cx, cy, 0.2, 0.25), "clipped": list(cut)}

    def start(self, w):
        self.results.append(self.result())
        if w.locate:
            self.found.append(None)
        w.check(self.frame, "2026-11-29")
        self.assertTrue(w.status()["has_baseline"])

    def test_one_odd_picture_changes_nothing_but_the_count(self):
        w = self.watch()
        self.start(w)
        self.results += [self.result(blobs=1), self.result(blobs=1), self.result(moved=True, blobs=1), self.result()]
        for _ in range(3):
            w.check(self.frame, "2026-11-29")
        self.assertEqual((w.status()["streak"], w.status()["moved"]), (0, 1))   # 움직인 사진의 초록은 세지 않는다
        self.assertTrue(w.unsettled())
        w.check(self.frame, "2026-11-29")                                       # 원래 자리로 돌아옴
        self.assertEqual((w.status()["moved"], w.status()["has_baseline"]), (0, True))
        self.assertEqual((self.told, self.alerts), ([], []))

    def test_auto_camera_adopts_the_new_place_when_seen_twice(self):
        w = self.watch()
        self.start(w)
        self.results += [self.result(moved=True)] * 3 + [self.result()]
        self.found += [self.place(0.6, 0.5), self.place(0.61, 0.5, ["위"]), self.place(0.61, 0.5)]
        w.check(self.frame, "2026-11-29")
        w.check(self.frame, "2026-11-29")                      # 새 자리 첫 번째
        self.assertEqual(w.roi(), (0.4, 0.3, 0.2, 0.25) if isinstance(w.roi(), tuple) else [0.4, 0.3, 0.2, 0.25])
        w.check(self.frame, "2026-11-29")                      # 같은 자리 두 번째 -> 채택
        self.assertEqual(w.roi(), [0.61, 0.5, 0.2, 0.25])
        self.assertEqual((w.status()["roi_source"], w.status()["has_baseline"]), ("auto", False))
        self.assertEqual(len(self.told), 1)
        self.assertIn("위쪽이 사진 밖", self.told[0])
        w.check(self.frame, "2026-11-29")                      # 새 영역으로 기준 사진
        self.assertTrue(w.status()["has_baseline"])
        self.assertFalse(w.unsettled())

    def test_changing_places_are_not_adopted_then_ask_once(self):
        w = self.watch()
        self.start(w)
        self.results += [self.result(moved=True)] * 6
        self.found += [self.place(0.2, 0.5), self.place(0.7, 0.5), self.place(0.2, 0.5), self.place(0.7, 0.5), None]
        for _ in range(6):
            w.check(self.frame, "2026-11-29")
        self.assertTrue(w.status()["needs_roi"])
        self.assertEqual(len(self.told), 1)
        self.assertIn("/aim", self.told[0])
        self.assertFalse(w.unsettled())                         # 사람을 기다리는 동안은 평소 간격

    def test_manual_camera_asks_after_two_and_resumes_after_save(self):
        w = self.watch(auto=False)
        self.start(w)
        self.results += [self.result(moved=True)] * 2 + [self.result()]
        w.check(self.frame, "2026-11-29")
        w.check(self.frame, "2026-11-29")
        self.assertTrue(w.status()["needs_roi"])
        self.assertEqual(len(self.told), 1)
        w.set_roi([0.5, 0.6, 0.25, 0.1])
        state = w.status()
        self.assertEqual((state["roi_source"], state["needs_roi"], state["has_baseline"]), ("manual", False, False))
        w.check(self.frame, "2026-11-29")
        self.assertTrue(w.status()["has_baseline"])
        self.assertEqual(w.roi(), [0.5, 0.6, 0.25, 0.1])

    def test_first_baseline_waits_when_found_place_differs(self):
        w = self.watch()
        self.results += [self.result(), self.result()]
        self.found += [self.place(0.7, 0.6), self.place(0.7, 0.6)]
        w.check(self.frame, "2026-11-29")
        self.assertEqual((w.status()["has_baseline"], w.roi()), (False, [0.7, 0.6, 0.2, 0.25]))
        w.check(self.frame, "2026-11-29")
        self.assertTrue(w.status()["has_baseline"])

    def test_manual_area_is_not_overwritten_and_survives_new_planting(self):
        w = self.watch()
        w.set_roi([0.5, 0.6, 0.25, 0.1])
        self.results.append(self.result())
        w.check(self.frame, "2026-12-24")                        # 시작일이 바뀌어도
        self.assertEqual((w.roi(), w.status()["roi_source"]), ([0.5, 0.6, 0.25, 0.1], "manual"))
        self.assertEqual(self.found, [])                         # 직접 지정한 곳은 스스로 찾지 않는다

    def test_bad_area_is_rejected(self):
        for bad in (None, [0.5, 0.5, 0.2], [0.5, 0.5, 0.2, "0.1"], [1.2, 0.5, 0.2, 0.1], [0.5, 0.5, 0.01, 0.1], [0.5, 0.5, 0.2, True]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                sprout.validate_roi(bad)


class AimTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.watchers = [sprout.SproutWatch(d / n, None, lambda *a: None, default_roi=[0.4, 0.3, 0.2, 0.25]) for n in "ab"]
        self.woke, self.asked = [], []
        wake = type("Wake", (), {"set": lambda _: self.woke.append(True)})()
        camera = aim.Camera("iphone", "아이폰", self.watchers, lambda path: path.write_bytes(b"jpg") > 0,
                            lambda path, find: self.asked.append(find) or {"ok": True, "found": None}, auto=False, wake=wake)
        self.aim = aim.Aim(d / "aim", [camera])

    def test_save_sets_every_watcher_and_wakes_the_loop(self):
        status = self.aim.save({"camera": "iphone", "roi": [0.5, 0.7, 0.26, 0.06]})
        self.assertEqual(status["roi"], [0.5, 0.7, 0.26, 0.06])
        self.assertEqual([w.roi() for w in self.watchers], [[0.5, 0.7, 0.26, 0.06]] * 2)
        self.assertEqual(self.woke, [True])

    def test_unknown_camera_and_bad_body_are_rejected(self):
        for body in ([], {"camera": "x", "roi": [0.5, 0.5, 0.2, 0.2]}, {"camera": "iphone"}):
            with self.assertRaises(ValueError):
                self.aim.save(body)
        self.assertEqual(self.woke, [])

    def test_picture_then_measure(self):
        self.assertFalse(self.aim.measure("iphone")["ok"])
        self.assertEqual(self.aim.frame("iphone"), b"jpg")
        self.assertTrue(self.aim.measure("iphone", True)["ok"])
        self.assertEqual(self.asked, [False])                    # 직접 지정 카메라는 화분을 찾지 않는다

    @unittest.skipIf(Image is None, "Pillow 없음")
    def test_measure_program(self):
        path = Path(self.tmp.name) / "p.jpg"
        top_view().save(path, quality=92)
        run = aim.locate_runner(sys.executable, SCRIPT)
        with_find, quick = run(path), run(path, False)
        self.assertTrue(with_find["ok"] and quick["ok"], (with_find, quick))
        self.assertIsNotNone(with_find["found"])
        self.assertIsNone(quick["found"])
        self.assertGreater(with_find["sharpness"], 0)


if __name__ == "__main__":
    unittest.main()
