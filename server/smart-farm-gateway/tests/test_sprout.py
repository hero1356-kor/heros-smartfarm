"""싹 감지 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests
사진 분석(sprout_check) 시험은 Pillow가 있을 때만 돈다.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sprout  # noqa: E402
import sprout_check  # noqa: E402

try:
    from PIL import Image, ImageChops, ImageDraw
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
        self.assertEqual((result["hit_px"], result["new_px"], result["blobs"]), (0, 0, []))
        self.assertGreater(result["bright"], 40)

    def test_blob_box_covers_the_sprout(self):
        result = sprout_check.analyse(pot_photo([(505, 1356, 14, LEAF)]), pot_photo(), self.roi)
        blob = result["blobs"][0]
        x0, y0, x1, y1 = blob["box"]
        for got, want in ((x0, 491), (y0, 1342), (x1, 519), (y1, 1370)):
            self.assertLessEqual(abs(got - want), 6, blob)
        self.assertEqual(blob["at"], [round(x0 / SIZE[0], 4), round(y0 / SIZE[1], 4),
                                      round(x1 / SIZE[0], 4), round(y1 / SIZE[1], 4)])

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

    def test_small_shift_counts_as_camera_moved(self):
        """화분이 사진 가로의 1% 넘게 움직이면 카메라를 옮긴 것으로 본다. 고정된 사진은 움직임이 없다."""
        before = pot_photo()
        self.assertFalse(sprout_check.analyse(pot_photo(), before, self.roi)["moved"])
        shifted = Image.new("RGB", SIZE, (30, 30, 40))
        shifted.paste(pot_photo(), (18, 0))
        self.assertTrue(sprout_check.analyse(shifted, before, self.roi)["moved"])

    def test_pale_sprout_needs_the_pale_rule(self):
        """연노랑 새싹(G가 R보다 작다)은 옅은 새싹 기준에서만 잡고, 갈색 섬유·흰 알갱이·어두운 점은 잡지 않는다."""
        for color in ((213, 210, 196), (135, 150, 123)):
            frame = pot_photo([(505, 1355, 9, color)])
            found = sprout_check.analyse(frame, pot_photo(), self.roi, "pale")
            self.assertEqual([b["zone"] for b in found["blobs"]], ["중앙"], color)
            self.assertEqual(found["mode"], "pale")
        self.assertEqual(sprout_check.analyse(pot_photo([(505, 1355, 9, (213, 210, 196))]), pot_photo(), self.roi)["blobs"], [])
        for color in ((141, 120, 99), (230, 230, 240), (40, 55, 30)):
            frame = pot_photo([(505, 1355, 9, color)])
            self.assertEqual(sprout_check.analyse(frame, pot_photo(), self.roi, "pale")["blobs"], [], color)
        same = pot_photo([(505, 1355, 9, (213, 210, 196))])
        self.assertEqual(sprout_check.analyse(same, same, self.roi, "pale")["blobs"], [])

    def test_pale_values_can_be_set_per_pot(self):
        with tempfile.TemporaryDirectory() as d:
            frame, base = Path(d) / "f.jpg", Path(d) / "b.jpg"
            pot_photo([(505, 1355, 9, (213, 210, 196))]).save(frame, quality=95)
            pot_photo().save(base, quality=95)
            found = {}
            for name, value in (("FARM_PALE_BLOB_MIN", "2"), ("FARM_PALE_BLOB_MIN", "500"), ("FARM_PALE_BRIGHT", "240")):
                done = subprocess.run([sys.executable, str(HERE.parent / "sprout_check.py"), str(frame), str(base)],
                                      capture_output=True, text=True, timeout=60,
                                      env=dict(os.environ, FARM_SPROUT_PALE="1", **{name: value}))
                found[(name, value)] = len(json.loads(done.stdout.strip().splitlines()[-1])["blobs"])
        self.assertEqual(list(found.values()), [1, 0, 0], found)

    def test_mark_circles_each_spot(self):
        with tempfile.TemporaryDirectory() as d:
            photo, out = Path(d) / "f.jpg", Path(d) / "m.jpg"
            pot_photo().save(photo, quality=95)
            self.assertTrue(sprout.mark_runner(sys.executable, str(HERE.parent / "sprout_check.py"))(photo, out, [[500, 1350, 510, 1360]]))
            marked = Image.open(out).convert("RGB")
            radius = round(max(SIZE) * sprout_check.MARK_RADIUS)
            ring, center = marked.getpixel((505 + radius - 2, 1355)), marked.getpixel((505, 1355))
        self.assertTrue(ring[0] > 200 and ring[2] < 140, ring)
        self.assertLess(center[0], 100, center)

    def test_tiny_speck_is_noise(self):
        result = sprout_check.analyse(pot_photo([(505, 1355, 2, LEAF)]), pot_photo(), self.roi)
        self.assertEqual(result["blobs"], [])

    def test_green_already_in_baseline_is_not_new(self):
        before = pot_photo([(505, 1355, 9, LEAF)])
        result = sprout_check.analyse(pot_photo([(505, 1355, 9, LEAF)]), before, self.roi)
        self.assertGreater(result["hit_px"], 0)
        self.assertEqual(result["blobs"], [])

    def test_green_outside_pot_is_ignored(self):
        result = sprout_check.analyse(pot_photo([(150, 500, 30, LEAF)]), pot_photo(), self.roi)
        self.assertEqual(result["hit_px"], 0)

    def test_edge_without_baseline_counterpart_is_not_new(self):
        """화분이 사진 가장자리에 걸치고 조금 움직여도, 기준 사진에 없던 가장자리 띠는 싹이 아니다."""
        roi = (0.468, 0.03, 0.278, 0.06)                       # 타원이 사진 위로 벗어난다
        scene = Image.new("RGB", SIZE, (60, 45, 35))
        draw = ImageDraw.Draw(scene)
        for n in range(60):                                     # 위치를 맞출 무늬
            x, y = 250 + (n * 97) % 560, 20 + (n * 53) % 260
            draw.ellipse((x, y, x + 18, y + 12), fill=(200, 195, 190))
        moved = Image.new("RGB", SIZE, (60, 45, 35))
        moved.paste(scene, (0, 12))
        ImageDraw.Draw(moved).rectangle((420, 0, 620, 11), fill=(40, 120, 40))   # 새로 보이게 된 가장자리 띠
        result = sprout_check.analyse(moved, scene, roi)
        self.assertEqual(result["blobs"], [], result)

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
        self.assertEqual(result["mode"], "green")

    def test_program_uses_pale_rule_when_asked(self):
        with tempfile.TemporaryDirectory() as d:
            frame, base = Path(d) / "f.jpg", Path(d) / "b.jpg"
            pot_photo([(505, 1355, 9, (213, 210, 196))]).save(frame, quality=95)
            pot_photo().save(base, quality=95)
            done = subprocess.run([sys.executable, str(HERE.parent / "sprout_check.py"), str(frame), str(base)],
                                  capture_output=True, text=True, timeout=60, env=dict(os.environ, FARM_SPROUT_PALE="1"))
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual((result["mode"], len(result["blobs"])), ("pale", 1), result)

    def test_bad_roi_is_reported(self):
        done = subprocess.run([sys.executable, str(HERE.parent / "sprout_check.py"), "/nonexistent.jpg"],
                              capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, FARM_SPROUT_ROI="1,2,3"))
        self.assertFalse(json.loads(done.stdout.strip().splitlines()[-1])["ok"])


def noisy(image, sigma=9):
    """웹캠처럼 점마다 흔들리는 어두운 사진."""
    channels = [ImageChops.add(c.point(lambda v: int(v * 0.45)), Image.effect_noise(image.size, sigma), offset=-128)
                for c in image.split()]
    return Image.merge("RGB", channels)


@unittest.skipIf(Image is None, "Pillow 없음")
class StackTest(unittest.TestCase):
    roi = sprout_check.DEFAULT_ROI

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def save(self, images, name):
        paths = []
        for index, image in enumerate(images):
            path = self.dir / "{}{}.jpg".format(name, index)
            image.save(path, quality=95)
            paths.append(path)
        return paths

    def test_average_brightens_and_balances_dim_photos(self):
        flat = [Image.new("RGB", SIZE, (30, 32, 28)) for _ in range(8)]
        info = sprout_check.stack(self.save(flat, "f"), self.dir / "out.jpg", self.roi)
        self.assertEqual((info["frames"], info["raw_bright"]), (8, 30))
        r, g, b = Image.open(self.dir / "out.jpg").convert("RGB").getpixel((500, 1300))
        for got in (r, g, b):                                  # 화분 영역 평균이 회색, 밝기 70쯤
            self.assertLessEqual(abs(got - 70), 4, (r, g, b))

    def test_lamp_off_photos_are_not_brightened(self):
        dark = [Image.new("RGB", SIZE, (3, 3, 3)) for _ in range(6)]
        info = sprout_check.stack(self.save(dark, "d"), self.dir / "out.jpg", self.roi)
        self.assertEqual(info["gain"], 1.0)
        self.assertLess(sum(Image.open(self.dir / "out.jpg").convert("RGB").getpixel((500, 1300))), 30)

    def test_stacking_removes_noise_and_keeps_the_sprout(self):
        bare, grown = pot_photo(), pot_photo([(505, 1356, 14, (70, 170, 60))])
        sprout_check.stack(self.save([noisy(bare) for _ in range(8)], "a"), self.dir / "base.jpg", self.roi)
        sprout_check.stack(self.save([noisy(bare) for _ in range(8)], "b"), self.dir / "same.jpg", self.roi)
        sprout_check.stack(self.save([noisy(grown) for _ in range(8)], "c"), self.dir / "new.jpg", self.roi)
        base = Image.open(self.dir / "base.jpg").convert("RGB")
        same = sprout_check.analyse(Image.open(self.dir / "same.jpg").convert("RGB"), base, self.roi)
        new = sprout_check.analyse(Image.open(self.dir / "new.jpg").convert("RGB"), base, self.roi)
        self.assertEqual(same["blobs"], [])
        self.assertTrue(new["blobs"], new)

    def test_color_cast_change_is_not_a_sprout(self):
        """자동 색 보정이 흔들려 초록빛이 돌아도 싹이 아니고, 그 속의 진짜 싹은 잡는다 (11/30 웹캠)."""
        def cast(image):
            r, g, b = image.split()
            return Image.merge("RGB", (r, g.point(lambda v: int(v * 1.2)), b.point(lambda v: int(v * 0.85))))
        bare, grown = pot_photo(), pot_photo([(505, 1356, 14, (70, 170, 60))])
        sprout_check.stack(self.save([noisy(bare) for _ in range(8)], "a"), self.dir / "base.jpg", self.roi)
        sprout_check.stack(self.save([cast(noisy(bare)) for _ in range(8)], "b"), self.dir / "tint.jpg", self.roi)
        sprout_check.stack(self.save([cast(noisy(grown)) for _ in range(8)], "c"), self.dir / "new.jpg", self.roi)
        base = Image.open(self.dir / "base.jpg").convert("RGB")
        tint = sprout_check.analyse(Image.open(self.dir / "tint.jpg").convert("RGB"), base, self.roi)
        new = sprout_check.analyse(Image.open(self.dir / "new.jpg").convert("RGB"), base, self.roi)
        self.assertEqual(tint["blobs"], [])
        self.assertTrue(new["blobs"], new)

    def test_program_stack_flag_and_blob_setting(self):
        frames = self.save([pot_photo() for _ in range(6)], "p")
        stack = sprout.stack_runner(sys.executable, str(HERE.parent / "sprout_check.py"), {})
        result = stack(frames, self.dir / "out.jpg")
        self.assertTrue(result["ok"], result)
        grown = self.dir / "grown.jpg"
        pot_photo([(505, 1356, 14, (70, 170, 60))]).save(grown, quality=95)
        script = str(HERE.parent / "sprout_check.py")
        found = sprout.check_runner(sys.executable, script, {})(grown, self.dir / "out.jpg")
        strict = sprout.check_runner(sys.executable, script, {"FARM_GREEN_BLOB_MIN": "5000"})(grown, self.dir / "out.jpg")
        self.assertTrue(found["blobs"])
        self.assertEqual(strict["blobs"], [])


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "frames"
        self.waits = []

    def collect(self, bodies):
        left = list(bodies)
        return sprout.collect_frames(lambda: left.pop(0), self.dir, wait=self.waits.append)

    def test_distinct_frames_are_saved(self):
        paths = self.collect([b"a", b"b", None, b"c", b"d", b"e", b"f", b"g"])
        self.assertEqual([p.read_bytes() for p in paths], [b"a", b"b", b"c", b"d", b"e", b"f", b"g"])
        self.assertEqual(len(self.waits), 7)

    def test_frozen_or_missing_camera_gives_nothing(self):
        self.assertEqual(self.collect([b"same"] * 8), [])
        self.assertEqual(self.collect([None] * 8), [])
        self.assertEqual(self.collect([b"a", b"b", b"c", b"d", b"e", None, None, None]), [])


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
        return {"ok": True, "bright": bright, "hit_px": 10 * len(zones), "new_px": 10 * len(zones),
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
        self.results.append(self.seen())
        w.check(self.frame, "2026-11-29")                        # 알린 뒤에도 카메라 위치는 본다 (싹은 다시 세지 않는다)
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(len(self.sent), 1)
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

    def test_camera_move_is_reported_after_the_sprout_alert(self):
        notes = []
        w = sprout.SproutWatch(self.dir, self.runner, lambda kind, msg: self.sent.append((kind, msg)),
                               now=lambda: datetime(2026, 12, 5, 9, 0), camera="아이폰 카메라",
                               camera_notify=notes.append)
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen("중앙")]
        for _ in range(4):
            w.check(self.frame, "2026-11-29")
        self.assertTrue(w.detected())
        moved = {"ok": True, "bright": 70, "match": 0.71, "moved": True}
        self.results = [dict(moved), dict(moved), dict(moved)]
        w.check(self.frame, "2026-11-29")
        self.assertEqual(notes, [])                               # 한 번 움직인 것은 알리지 않는다
        w.check(self.frame, "2026-11-29")
        w.check(self.frame, "2026-11-29")
        self.assertEqual(len(notes), 1)                           # 두 번 연속이면 한 번만 알린다
        self.assertIn("아이폰 카메라 위치가 크게 바뀌었어요", notes[0])
        self.assertEqual(len(self.sent), 1)                       # 싹 알림은 그대로 한 번
        self.assertTrue(w.detected())                             # 확인 결과는 되돌리지 않는다
        self.assertEqual(w.status()["moved"], 1)                  # 알린 뒤 세 번째 사진부터 다시 센다 (같은 알림이 바로 되풀이되지 않는다)

    def detected_watch(self, notes, clock):
        w = sprout.SproutWatch(self.dir, self.runner, lambda kind, msg: self.sent.append((kind, msg)),
                               now=lambda: clock[0], camera="위쪽 웹캠", camera_notify=notes.append)
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen("중앙")]
        for _ in range(4):
            w.check(self.frame, "2026-11-29")
        self.assertTrue(w.detected())
        return w

    def test_slow_drift_after_the_sprout_alert_is_not_reported(self):
        """12/21 웹캠: 일치도가 날마다 조금씩 떨어져 0.90 아래가 돼도(작은 어긋남) 알리지 않고 기준 사진만 새로 바꾼다."""
        notes, clock = [], [datetime(2026, 12, 5, 9, 0)]
        w = self.detected_watch(notes, clock)
        drift = {"ok": True, "bright": 70, "match": 0.86, "moved": True, "shift": [5, 8], "size": [1600, 1200]}
        for _ in range(6):
            self.results = [dict(drift)]
            w.check(self.frame, "2026-11-29")
        self.assertEqual(notes, [])
        self.assertEqual(w.status()["moved"], 0)
        self.assertFalse(w.status()["needs_roi"])
        before = w.status()["baseline_at"]
        clock[0] += timedelta(hours=25)
        self.results = [dict(drift)]
        w.check(self.frame, "2026-11-29")
        self.assertNotEqual(w.status()["baseline_at"], before)    # 하루가 지나면 기준 사진을 새로 바꿔 어긋남을 따라간다
        self.assertEqual(w.status()["last"].get("refreshed"), "기준 사진을 새로 바꿈")
        self.assertEqual(notes, [])

    def test_a_bad_exposure_does_not_become_the_new_baseline(self):
        """소등 뒤 빨간 LED만 비친 사진(밝기 25)이나 하얗게 날아간 사진은 하루가 지나도 기준으로 삼지 않는다."""
        notes, clock = [], [datetime(2026, 12, 5, 9, 0)]
        w = self.detected_watch(notes, clock)
        before = w.status()["baseline_at"]
        clock[0] += timedelta(hours=25)
        for bright in (26, 230):
            self.results = [{"ok": True, "bright": bright, "match": 0.95, "moved": False, "shift": [0, 0], "size": [1600, 1200]}]
            w.check(self.frame, "2026-11-29")
            self.assertEqual(w.status()["baseline_at"], before)

    def test_a_big_shift_alone_is_reported_once(self):
        notes, clock = [], [datetime(2026, 12, 5, 9, 0)]
        w = self.detected_watch(notes, clock)
        jump = {"ok": True, "bright": 70, "match": 0.95, "moved": True, "shift": [60, 0], "size": [1600, 1200]}   # 3.75%
        self.results = [dict(jump), dict(jump), dict(jump)]
        for _ in range(3):
            w.check(self.frame, "2026-11-29")
        self.assertEqual(len(notes), 1)

    def test_one_big_reading_is_not_reported(self):
        notes, clock = [], [datetime(2026, 12, 5, 9, 0)]
        w = self.detected_watch(notes, clock)
        big = {"ok": True, "bright": 70, "match": 0.5, "moved": True, "shift": [0, 0], "size": [1600, 1200]}
        calm = {"ok": True, "bright": 70, "match": 0.99, "moved": False, "shift": [0, 0], "size": [1600, 1200]}
        self.results = [dict(big), dict(calm), dict(big), dict(calm)]
        for _ in range(4):
            w.check(self.frame, "2026-11-29")
        self.assertEqual(notes, [])                               # 손이 잠깐 가린 것 같은 한 번짜리는 알리지 않는다

    def test_re_aim_after_detection_takes_a_new_baseline(self):
        w = self.watch()
        self.results = [self.seen(), self.seen("중앙"), self.seen("중앙"), self.seen("중앙")]
        for _ in range(4):
            w.check(self.frame, "2026-11-29")
        w.set_roi([0.47, 0.73, 0.24, 0.06], "manual")
        self.results = [self.seen()]
        w.check(self.frame, "2026-11-29")
        self.assertIsNone(self.calls[-1])                         # 새로 맞춘 뒤 첫 밝은 사진이 기준 사진이 된다
        self.assertTrue(w.status()["has_baseline"])
        self.assertTrue(w.detected())


class SameSpotTest(unittest.TestCase):
    """같은 자리에서 이어질 때만 연속으로 센다. 후보가 있는 사진은 수집 함수에 넘긴다."""
    A = (0.400, 0.700, 0.420, 0.710)
    A2 = (0.406, 0.702, 0.428, 0.713)          # 조금 움직이고 자란 같은 자리
    B = (0.600, 0.740, 0.620, 0.750)
    C = (0.300, 0.660, 0.320, 0.670)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.frame = self.dir / "frame.jpg"
        self.frame.write_bytes(b"\xff\xd8 fake")
        self.sent, self.results = [], []

    def watch(self, **options):
        return sprout.SproutWatch(self.dir / "w", lambda frame, base: self.results.pop(0),
                                  lambda kind, msg: self.sent.append(msg), now=lambda: datetime(2026, 12, 6, 9, 0),
                                  **options)

    @staticmethod
    def at(*spots):
        blobs = []
        for spot in spots:
            place, zone = spot if len(spot) == 2 else (spot, "중앙")
            blobs.append({"px": 10, "zone": zone, "box": [0, 0, 1, 1], "at": list(place)})
        return {"ok": True, "bright": 70, "hit_px": 10 * len(blobs), "new_px": 10 * len(blobs), "blobs": blobs}

    def feed(self, watch, *results):
        self.results = [self.at()] + list(results)              # 첫 사진은 기준 사진
        for _ in range(len(results) + 1):
            watch.check(self.frame, "2026-11-29")
        return watch.status()

    def test_same_place_three_times_alerts(self):
        state = self.feed(self.watch(), self.at(self.A), self.at(self.A2), self.at(self.A))
        self.assertTrue(state["detected_at"])
        self.assertEqual(len(self.sent), 1)

    def test_jumping_places_do_not_alert(self):
        state = self.feed(self.watch(), self.at(self.A), self.at(self.B), self.at(self.C), self.at(self.A))
        self.assertIsNone(state["detected_at"])
        self.assertEqual((state["streak"], self.sent), (1, []))

    def test_persistent_spot_among_noise_alerts_with_its_zone_only(self):
        state = self.feed(self.watch(),
                          self.at((self.A, "중앙"), (self.B, "오른쪽 아래")),
                          self.at((self.A2, "중앙"), (self.C, "왼쪽 위")),
                          self.at((self.A, "중앙")))
        self.assertEqual(state["zones"], ["중앙"])

    def test_empty_check_restarts_the_count(self):
        state = self.feed(self.watch(), self.at(self.A), self.at(self.A), self.at(), self.at(self.A))
        self.assertIsNone(state["detected_at"])
        self.assertEqual(state["streak"], 1)

    def test_collect_gets_only_photos_with_candidates(self):
        got = []
        self.feed(self.watch(collect=lambda frame, result, streak: got.append((len(result["blobs"]), streak))),
                  self.at(), self.at(self.A), self.at(self.B))
        self.assertEqual(got, [(1, 1), (1, 1)])

    def test_broken_collector_never_stops_detection(self):
        def broken(*_):
            raise OSError("disk full")
        state = self.feed(self.watch(collect=broken), self.at(self.A), self.at(self.A), self.at(self.A))
        self.assertTrue(state["detected_at"])
        self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()
