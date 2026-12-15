"""화재 의심 시험 (불꽃 사진 분석, 카메라 감시 흐름, 온도). 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests
불꽃 사진 분석 시험은 Pillow가 있을 때만 돈다. 진짜 불로는 시험하지 못해서 합성 불꽃을 쓴다.
"""
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import fire  # noqa: E402
import fire_check  # noqa: E402
from test_sprout import pot_photo  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

RED_WIRE = (225, 40, 40)
YELLOW_STRIP = (235, 200, 70)
ORANGE_WIRE = (240, 140, 30)


def scene(light=1.0, extra=()):
    """흙 화분 사진에 평소 있는 빨간 전선, 주황 전선, 노란 조명 띠, 센 불꽃색 물체를 더한 것."""
    image = pot_photo(light=light)
    draw = ImageDraw.Draw(image)
    for box, color in (((100, 200, 120, 800), RED_WIRE), ((300, 300, 320, 900), ORANGE_WIRE), ((0, 60, 700, 140), YELLOW_STRIP)) + tuple(extra):
        draw.rectangle(box, fill=tuple(int(c * light) for c in color))
    return image


def flame(image, cx, cy, height, seed):
    """불꽃 하나. 모양과 높이가 사진마다 흔들린다 (seed가 다르면 다른 모양)."""
    rnd = random.Random(seed)
    out = image.copy()
    draw = ImageDraw.Draw(out)
    for scale, color in ((1.0, (255, 120, 20)), (0.7, (255, 190, 50)), (0.4, (255, 235, 140))):
        h = height * scale * rnd.uniform(0.85, 1.2)
        w = height * 0.3 * scale
        draw.polygon([(cx - w, cy), (cx - w * rnd.uniform(0.5, 1), cy - h * 0.5), (cx + rnd.uniform(-w, w) * 0.5, cy - h),
                      (cx + w * rnd.uniform(0.5, 1), cy - h * 0.5), (cx + w, cy)], fill=color)
    return out


def small(image):
    """게이트웨이가 쓰는 것처럼 줄여서 분석하는 사진."""
    path = Path(tempfile.mkdtemp()) / "x.jpg"
    image.save(path, "JPEG", quality=85)
    return fire_check.load(path)


@unittest.skipIf(Image is None, "Pillow 없음")
class FlameCheckTest(unittest.TestCase):
    base = None

    @classmethod
    def setUpClass(cls):
        cls.base = small(scene())

    def burst(self, image=None, flames=(), light=1.0, seeds=(1, 2, 3)):
        frames = []
        for seed in seeds:
            frame = image if image is not None else scene(light)
            for cx, cy, h in flames:
                frame = flame(frame, cx, cy, h, seed)
            frames.append(small(frame))
        return frames

    def test_flickering_flame_is_found_where_it_is(self):
        result = fire_check.analyse(self.burst(flames=[(500, 1300, 260)]), self.base)
        self.assertTrue(result["flame"])
        x0, y0, x1, y1 = result["blobs"][0]["at"]
        self.assertTrue(x0 < 500 / 1080 < x1 and y0 < 1200 / 1920 < y1, result["blobs"][0])

    def test_small_flame_is_found_with_baseline(self):
        self.assertTrue(fire_check.analyse(self.burst(flames=[(500, 1300, 90)]), self.base)["flame"])

    def test_big_flame_is_found_without_baseline_small_is_not(self):
        self.assertTrue(fire_check.analyse(self.burst(flames=[(500, 1300, 260)]))["flame"])
        self.assertFalse(fire_check.analyse(self.burst(flames=[(500, 1300, 50)]))["flame"])

    def test_usual_scene_is_quiet(self):
        for baseline in (self.base, None):
            result = fire_check.analyse(self.burst(), baseline)
            self.assertEqual((result["flame"], result["new_px"], result["flicker_px"]), (False, 0, 0))

    def test_new_fire_coloured_object_that_does_not_move_is_quiet(self):
        """빨간 상자나 주황 옷을 새로 놓아도 깜빡이지 않으면 울리지 않는다."""
        frames = self.burst(scene(extra=[((600, 500, 800, 700), (230, 110, 20))]))
        result = fire_check.analyse(frames, self.base)
        self.assertGreater(result["new_px"], 100)            # 새로 생긴 것으로는 본다
        self.assertFalse(result["flame"])                    # 그래도 깜빡임이 없다

    def test_flame_coloured_things_already_in_the_scene_do_not_count(self):
        for _ in range(3):
            result = fire_check.analyse(self.burst(), small(scene()))
            self.assertFalse(result["flame"])

    def test_low_saturation_moving_object_is_quiet(self):
        """피부색(채도 낮음)이 흔들려도 불꽃으로 보지 않는다."""
        frames = []
        for step in range(3):
            image = scene()
            ImageDraw.Draw(image).ellipse((500 + step * 30, 900, 700 + step * 30, 1150), fill=(235, 185, 150))
            frames.append(small(image))
        self.assertFalse(fire_check.analyse(frames, self.base)["flame"])

    def test_noise_around_the_threshold_is_quiet(self):
        """센 기준에 아슬아슬한 물체가 노이즈로 깜빡여도 느슨한 기준 안에 있으면 센다고 하지 않는다."""
        rnd = random.Random(7)
        frames = []
        for _ in range(3):
            r = 200 + rnd.randint(-6, 6)
            frames.append(small(scene(extra=[((600, 500, 800, 700), (r, 120, 40))])))
        self.assertFalse(fire_check.analyse(frames, self.base)["flame"])

    def test_lights_switching_does_not_count_as_new(self):
        """조명이 꺼진 기준 사진 대비 켜진 사진은 전체 밝기가 달라 새로 생김 판단을 쓰지 않는다."""
        dark = small(scene(light=0.12))
        result = fire_check.analyse(self.burst(), dark)
        self.assertTrue(result["light_changed"])
        self.assertEqual((result["flame"], result["new_px"]), (False, 0))

    def test_flame_is_found_even_when_the_light_just_changed(self):
        dark = small(scene(light=0.12))
        result = fire_check.analyse(self.burst(flames=[(500, 1300, 260)]), dark)
        self.assertTrue(result["light_changed"])
        self.assertTrue(result["flame"])                      # 깜빡임만으로도 큰 불꽃은 잡는다

    def test_mark_draws_a_circle_around_the_flame(self):
        photo = Path(tempfile.mkdtemp()) / "a.jpg"
        out = photo.parent / "b.jpg"
        scene().save(photo, "JPEG", quality=90)
        fire_check.mark(photo, out, [(0.4, 0.5, 0.5, 0.6)])
        marked = Image.open(out).convert("RGB")
        cyan = [(x, y) for x in range(0, marked.width, 6) for y in range(0, marked.height, 6)
                if marked.getpixel((x, y))[2] > 200 and marked.getpixel((x, y))[0] < 60]
        self.assertTrue(cyan)
        self.assertTrue(all(0.3 * marked.width < x < 0.6 * marked.width for x, _ in cyan))

    def test_command_line_prints_one_json_line(self):
        directory = Path(tempfile.mkdtemp())
        paths = []
        for index, seed in enumerate((1, 2, 3)):
            path = directory / "f{}.jpg".format(index)
            flame(scene(), 500, 1300, 260, seed).save(path, "JPEG", quality=85)
            paths.append(str(path))
        base = directory / "base.jpg"
        scene().save(base, "JPEG", quality=85)
        done = subprocess.run([sys.executable, str(HERE.parent / "fire_check.py"), "--baseline", str(base)] + paths,
                              capture_output=True, text=True, timeout=60)
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(result["ok"] and result["flame"], result)
        done = subprocess.run([sys.executable, str(HERE.parent / "fire_check.py"), paths[0]], capture_output=True, text=True, timeout=60)
        self.assertFalse(json.loads(done.stdout)["ok"])          # 사진 1장으로는 깜빡임을 못 본다


def grid_scene(light=1.0):
    """철망(흰 선)이 있는 장면. 연기는 철망과 검은 천의 대비가 줄어드는 것으로 본다."""
    image = scene(light)
    draw = ImageDraw.Draw(image)
    color = tuple(int(235 * light) for _ in range(3))
    for x in range(40, 1080, 130):
        draw.rectangle((x, 0, x + 8, 1920), fill=color)
    for y in range(60, 1920, 150):
        draw.rectangle((0, y, 1080, y + 8), fill=color)
    return image


def veil(image, alpha, color=(150, 150, 155), mask=None):
    """뿌연 빛을 alpha만큼 덮는다 (연기 합성). mask(L 사진)가 있으면 그 부분에만."""
    over = Image.blend(image, Image.new("RGB", image.size, color), alpha)
    return over if mask is None else Image.composite(over, image, mask)


def plume(size, cx, cy, rx, ry):
    from PIL import ImageFilter
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=255)
    return mask.filter(ImageFilter.GaussianBlur(60))


@unittest.skipIf(Image is None, "Pillow 없음")
class SmokeCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = grid_scene()
        cls.base = small(cls.image)

    def look(self, image, baseline=None):
        result = fire_check.analyse([small(image)], baseline or self.base)
        return result["smoke"], result["haze"], result

    def test_clear_scene_is_not_smoke(self):
        smoke, haze, _ = self.look(self.image)
        self.assertFalse(smoke)
        self.assertTrue(haze["evaluated"])
        self.assertEqual(haze["hazed"], 0)
        self.assertGreaterEqual(haze["structured"], fire_check.HAZE_MIN_BLOCKS)

    def test_uniform_haze_is_smoke(self):
        for alpha in (0.25, 0.35, 0.5):
            smoke, haze, _ = self.look(veil(self.image, alpha))
            self.assertTrue(smoke, (alpha, haze))
            self.assertGreater(haze["score"], 0.8)

    def test_warm_grey_haze_is_smoke(self):
        self.assertTrue(self.look(veil(self.image, 0.3, (175, 160, 145)))[0])

    def test_very_thin_haze_is_not_smoke(self):
        self.assertFalse(self.look(veil(self.image, 0.05))[0])

    def test_a_large_plume_is_smoke_a_tiny_one_is_not(self):
        big = veil(self.image, 0.55, mask=plume(self.image.size, 540, 800, 500, 650))
        self.assertTrue(self.look(big)[0])
        tiny = veil(self.image, 0.6, mask=plume(self.image.size, 540, 500, 150, 150))
        self.assertFalse(self.look(tiny)[0])

    def test_haze_that_makes_a_dim_scene_much_brighter_is_still_found(self):
        """어두운 웹캠 화면은 연기가 끼면 전체 밝기가 1.4배를 넘게 오른다. 그래도 조명이 바뀐 것으로 넘기지 않는다."""
        dim = grid_scene(0.55)
        smoke, haze, result = self.look(veil(dim, 0.3, (110, 110, 115)), small(dim))
        self.assertTrue(result["light_changed"])
        self.assertTrue(smoke, haze)

    def test_exposure_changes_are_not_smoke(self):
        from PIL import ImageEnhance
        for gain in (0.75, 1.3):
            self.assertFalse(self.look(ImageEnhance.Brightness(self.image).enhance(gain))[0], gain)
        for gamma in (0.8, 1.2):
            self.assertFalse(self.look(Image.eval(self.image, lambda v: int(255 * (v / 255) ** gamma)))[0], gamma)

    def test_dark_pictures_are_not_judged(self):
        from PIL import ImageEnhance
        night = ImageEnhance.Brightness(self.image).enhance(0.1)
        _, haze, _ = self.look(night)
        self.assertFalse(haze["evaluated"])
        _, haze, _ = self.look(self.image, small(night))      # 기준이 어두울 때도
        self.assertFalse(haze["evaluated"])

    def test_no_baseline_means_no_judgement(self):
        result = fire_check.analyse([small(veil(self.image, 0.4))])
        self.assertFalse(result["haze"]["evaluated"])
        self.assertFalse(result["smoke"])

    def test_moved_camera_or_covered_lens_is_not_smoke(self):
        from PIL import ImageChops
        self.assertFalse(self.look(ImageChops.offset(self.image, 70, 40))[0])
        covered = self.image.copy()
        ImageDraw.Draw(covered).rectangle((0, 0, 520, 1920), fill=(215, 195, 175))
        self.assertFalse(self.look(covered)[0])

    def test_sensor_noise_is_not_smoke(self):
        rnd = random.Random(3)
        noisy = self.image.copy()
        pixels = noisy.load()
        for _ in range(60000):
            x, y = rnd.randrange(noisy.width), rnd.randrange(noisy.height)
            r, g, b = pixels[x, y]
            d = rnd.randint(-12, 12)
            pixels[x, y] = (max(0, min(255, r + d)), max(0, min(255, g + d)), max(0, min(255, b + d)))
        self.assertFalse(self.look(noisy)[0])

    def test_compare_puts_before_and_after_side_by_side(self):
        directory = Path(tempfile.mkdtemp())
        a, b, out = directory / "a.jpg", directory / "b.jpg", directory / "out.jpg"
        self.image.save(a, "JPEG")
        veil(self.image, 0.4).save(b, "JPEG")
        self.assertTrue(fire_check.compare(a, b, out)["ok"])
        side = Image.open(out)
        self.assertGreater(side.width, side.height * 0.9)       # 세로 사진 둘이 나란히
        left = side.crop((0, 0, side.width // 2 - 10, side.height))
        right = side.crop((side.width // 2 + 10, 0, side.width, side.height))
        self.assertLess(sum(left.convert("L").getdata()), sum(right.convert("L").getdata()))   # 오른쪽(연기)이 더 밝다

    def test_command_line_reports_smoke(self):
        directory = Path(tempfile.mkdtemp())
        base, now = directory / "base.jpg", directory / "now.jpg"
        self.image.save(base, "JPEG", quality=85)
        veil(self.image, 0.35).save(now, "JPEG", quality=85)
        done = subprocess.run([sys.executable, str(HERE.parent / "fire_check.py"), "--baseline", str(base), str(now), str(now)],
                              capture_output=True, text=True, timeout=60)
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(result["ok"] and result["smoke"] and not result["flame"], result)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FireWatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.sent = []
        self.results = []
        self.runs = []
        self.marked = []

        def runner(frames, baseline):
            self.runs.append(baseline)
            return self.results.pop(0)

        def marker(photo, out, boxes):
            self.marked.append(list(boxes))
            out.write_bytes(b"x")
            return True

        def notify(kind, message, photo=None):
            self.sent.append((kind, message, photo))

        self.watch = fire.FireWatch(self.dir, runner, marker, notify, "아이폰 카메라", clock=self.clock)
        self.frame = self.dir / "f.jpg"
        self.frame.write_bytes(b"\xff\xd8frame")

    def see(self, flame=True, light_changed=False, ok=True, advance=20):
        self.results.append({"ok": ok, "flame": flame, "light_changed": light_changed, "luma": 50,
                             "blobs": [{"at": [0.1, 0.2, 0.3, 0.4], "flicker": 30}] if flame else []}
                            if ok else {"ok": False, "error": "x"})
        self.clock.advance(advance)
        return self.watch.check([self.frame, self.frame])

    def test_alerts_after_three_sightings_with_a_marked_photo(self):
        self.see()
        self.see()
        self.assertEqual(self.sent, [])
        self.see()
        self.assertEqual(len(self.sent), 1)
        kind, message, photo = self.sent[0]
        self.assertEqual(kind, "fire")
        self.assertIn("화재 의심", message)
        self.assertIn("119", message)
        self.assertEqual(self.marked, [[[0.1, 0.2, 0.3, 0.4]]])
        self.assertEqual(photo, self.dir / "alert.jpg")

    def test_a_single_sighting_is_ignored_and_misses_wear_the_count_down(self):
        for flame in (True, False, True, False, True, False, True):
            self.see(flame)
        self.assertEqual(self.sent, [])

    def test_one_miss_does_not_hide_a_real_fire(self):
        for flame in (True, True, False, True, True):
            self.see(flame)
        self.assertEqual([s[0] for s in self.sent], ["fire"])

    def test_repeats_every_two_minutes_up_to_five_times_then_stops(self):
        for _ in range(3):
            self.see()
        for _ in range(60):
            self.see(advance=60)
        self.assertEqual([s[0] for s in self.sent], ["fire"] + ["fire_repeat"] * fire.MAX_REPEATS)   # 다시 알림은 조명을 다시 잠그지 않는 종류
        self.assertIn("계속돼요", self.sent[1][1])

    def test_clears_after_ten_minutes_without_flame(self):
        for _ in range(3):
            self.see()
        self.see(False, advance=300)
        self.assertEqual(len(self.sent), 1)
        self.see(False, advance=300)
        self.assertEqual([s[0] for s in self.sent], ["fire", "fire_clear"])
        self.see(False)
        self.assertEqual(len(self.sent), 2)
        for _ in range(3):
            self.see()
        self.assertEqual([s[0] for s in self.sent], ["fire", "fire_clear", "fire"])   # 해제 뒤에는 새로 알린다

    def test_baseline_is_taken_first_then_hourly_and_when_the_light_changes_but_not_during_a_flame(self):
        self.see(False)
        self.assertTrue((self.dir / "baseline.jpg").exists())
        self.assertEqual(self.runs, [None])                  # 처음엔 기준 없이 본다
        first = self.watch.baseline_at
        self.see(False)
        self.assertEqual(self.watch.baseline_at, first)      # 그 뒤로는 그대로
        self.see(False, light_changed=True)
        self.assertGreater(self.watch.baseline_at, first)    # 조명이 바뀌면 새로
        taken = self.watch.baseline_at
        self.see(True, light_changed=True)
        self.assertEqual(self.watch.baseline_at, taken)      # 불꽃이 보이는 동안은 새로 찍지 않는다
        self.see(False, advance=3600)
        self.assertGreater(self.watch.baseline_at, taken)    # 한 시간 지나면 새로

    def test_baseline_survives_a_restart(self):
        self.see(False)
        again = fire.FireWatch(self.dir, lambda f, b: {"ok": True}, None, None, "x", clock=self.clock)
        self.assertIsNotNone(again.baseline_at)

    def test_analysis_errors_do_not_change_the_count(self):
        self.see()
        self.see()
        self.see(ok=False)
        self.assertEqual(self.watch.errors, 1)
        self.see()
        self.assertEqual(len(self.sent), 1)

    def test_status_shows_the_alert_boxes(self):
        for _ in range(3):
            self.see()
        status = self.watch.status()
        self.assertTrue(status["alerting"])
        self.assertEqual(status["boxes"], [[0.1, 0.2, 0.3, 0.4]])


class SmokeWatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.sent = []
        self.results = []
        self.compared = []

        def runner(frames, baseline):
            return self.results.pop(0)

        def comparer(base, now, out):
            self.compared.append((base.name, now.name))
            out.write_bytes(b"x")
            return True

        self.watch = fire.FireWatch(self.dir, runner, lambda *a: True, lambda kind, message, photo=None: self.sent.append((kind, message, photo)),
                                    "위쪽 웹캠", clock=self.clock, comparer=comparer)
        self.frame = self.dir / "f.jpg"
        self.frame.write_bytes(b"\xff\xd8frame")

    def see(self, smoke=True, score=None, light_changed=False, flame=False, advance=20):
        score = (0.8 if smoke else 0.0) if score is None else score
        self.results.append({"ok": True, "flame": flame, "smoke": smoke, "light_changed": light_changed, "luma": 50,
                             "haze": {"evaluated": True, "score": score}, "blobs": []})
        self.clock.advance(advance)
        return self.watch.check([self.frame, self.frame])

    def test_alerts_after_five_sightings_with_a_side_by_side_photo(self):
        self.see(False)                                      # 첫 확인에서 기준 사진을 찍는다
        for _ in range(4):
            self.see()
        self.assertEqual(self.sent, [])
        self.see()
        self.assertEqual([s[0] for s in self.sent], ["smoke"])
        self.assertIn("연기 의심", self.sent[0][1])
        self.assertIn("119", self.sent[0][1])
        self.assertEqual(self.sent[0][2], self.dir / "alert_smoke.jpg")
        self.assertEqual(self.compared, [("baseline.jpg", "last.jpg")])

    def test_a_few_hazy_looks_do_not_alert(self):
        for smoke in (True, True, False, True, True, False, True):
            self.see(smoke)
        self.assertEqual(self.sent, [])

    def test_repeats_then_clears(self):
        for _ in range(5):
            self.see()
        for _ in range(40):
            self.see(advance=60)
        self.assertEqual([s[0] for s in self.sent], ["smoke"] + ["smoke_repeat"] * fire.MAX_REPEATS)
        self.assertIn("계속돼요", self.sent[1][1])
        self.see(False, advance=300)
        self.assertEqual(len(self.sent), 1 + fire.MAX_REPEATS)
        self.see(False, advance=300)
        self.assertEqual(self.sent[-1][0], "smoke_clear")
        self.assertTrue(self.watch.status()["smoke_alerting"] is False)

    def test_baseline_is_not_replaced_while_the_picture_is_getting_hazy(self):
        self.see(False)
        first = self.watch.baseline_at
        self.see(False, score=0.2, advance=3600)             # 한 시간이 지났어도 뿌예지는 중이면 그대로
        self.assertEqual(self.watch.baseline_at, first)
        self.see(False, light_changed=True, score=0.2)       # 밝기가 바뀐 것처럼 보여도 뿌예지는 중이면 그대로
        self.assertEqual(self.watch.baseline_at, first)
        self.see(False, score=0.0, advance=3600)             # 맑아지면 새로
        self.assertGreater(self.watch.baseline_at, first)

    def test_baseline_is_replaced_after_twelve_hours_even_if_hazy(self):
        self.see(False)
        first = self.watch.baseline_at
        self.see(False, score=0.2, advance=12 * 3600 + 1)
        self.assertGreater(self.watch.baseline_at, first)

    def test_baseline_is_not_taken_during_smoke(self):
        self.see(False)
        first = self.watch.baseline_at
        for _ in range(8):
            self.see(advance=3600)
        self.assertEqual(self.watch.baseline_at, first)

    def test_flame_and_smoke_alert_separately(self):
        self.see(False)
        for _ in range(5):
            self.see(smoke=True, flame=True)
        self.assertEqual(sorted(s[0] for s in self.sent), ["fire", "smoke"])
        status = self.watch.status()
        self.assertTrue(status["alerting"] and status["smoke_alerting"])


class HeatWatchTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sent = []
        self.heat = fire.HeatWatch(lambda kind, message: self.sent.append((kind, message)), clock=self.clock)

    def feed(self, *temps, step=60):
        for temp in temps:
            self.clock.advance(step)
            self.heat.update(temp)

    def test_normal_days_are_quiet(self):
        """하루 동안 14.8~25.7°C를 천천히 오르내리는 기록 (1분마다 읽음)."""
        import math
        self.feed(*[20.25 + 5.45 * math.sin(i / 1440 * 2 * math.pi) for i in range(2880)])
        self.assertEqual(self.sent, [])

    def test_recorded_biggest_jump_is_quiet(self):
        """기록상 5분 최대 상승 3.9°C (12/13 12:07)."""
        self.feed(21.8, 22.5, 23.4, 24.6, 25.7)
        self.assertEqual(self.sent, [])

    def test_alerts_when_hot_for_two_readings(self):
        self.feed(23, 46)
        self.assertEqual(self.sent, [])
        self.feed(47)
        self.assertEqual([s[0] for s in self.sent], ["fire_heat"])
        self.assertIn("열 이상", self.sent[0][1])
        self.assertIn("47.0", self.sent[0][1])

    def test_one_spike_is_ignored(self):
        self.feed(23, 60, 23, 60, 23)
        self.assertEqual(self.sent, [])

    def test_alerts_on_a_fast_rise_even_below_the_absolute_limit(self):
        self.feed(22, 23, 25, 28, 30, 32)         # 4분 사이 10°C
        self.assertEqual([s[0] for s in self.sent], ["fire_heat"])
        self.assertIn("올라", self.sent[0][1])

    def test_slow_warming_is_quiet(self):
        self.feed(*[20 + i * 0.5 for i in range(30)])    # 30분에 14.5°C (5분에 약 2.5°C)
        self.assertEqual(self.sent, [])

    def test_repeats_every_five_minutes_and_clears_when_cool(self):
        self.feed(50, 50, 50, 50, 50, 50, 50)           # 7분
        self.assertEqual([s[0] for s in self.sent], ["fire_heat", "fire_heat_repeat"])
        self.feed(38, 30)
        self.assertEqual([s[0] for s in self.sent][-1], "fire_heat_clear")
        self.feed(30, 30, 30)
        self.assertEqual(len(self.sent), 3)

    def test_missing_temperature_is_ignored(self):
        self.feed(None, None, "x", True)
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.heat.temp)


class GatewayFireTest(unittest.TestCase):
    def test_monitor_feeds_the_temperature_to_the_heat_watch(self):
        import gateway
        seen = []

        class Heat:
            def update(self, temp):
                seen.append(temp)

        monitor = gateway.Monitor()
        with mock.patch.object(gateway, "HEAT", Heat()), mock.patch.object(gateway, "store_reading"), \
                mock.patch.object(gateway, "notify"), \
                mock.patch.object(gateway.urllib.request, "urlopen") as opened:
            opened.return_value.__enter__.return_value.read.return_value = json.dumps({"temp_c": 51.5}).encode()
            monitor.poll_once()
        self.assertEqual(seen, [51.5])

    def test_status_reports_alerting(self):
        import gateway
        heat = fire.HeatWatch(lambda *a, **k: None)
        with mock.patch.object(gateway, "HEAT", heat), mock.patch.object(gateway, "FIRES", []):
            self.assertFalse(gateway.fire_status()["alerting"])
            heat.alerting = True
            status = gateway.fire_status()
        self.assertTrue(status["alerting"])
        self.assertTrue(status["heat_watching"])


if __name__ == "__main__":
    unittest.main()
