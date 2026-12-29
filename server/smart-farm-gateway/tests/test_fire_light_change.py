"""조명이 바뀔 때 연기로 잘못 보지 않는지 시험.
2026-12-15 22:00 조명(흰 LED)이 꺼지고 실내등(주황)과 보드의 빨간 불만 남은 아이폰 화면을 연기로 잘못 봤다 (흐림 0.30, 조명 잠금까지 걸림).
fixtures/fire/의 두 사진은 그때 기준 사진(21:08, 조명 켬)과 알림 때 사진(22:04)을 줄인 것이다.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import shutil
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
import gateway  # noqa: E402
from test_fire_guard import LockFake  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

FIXTURES = HERE / "fixtures" / "fire"


def veil(image, alpha, color=(150, 150, 155)):
    """뿌연 빛을 alpha만큼 덮는다 (연기 합성)."""
    return Image.blend(image, Image.new("RGB", image.size, color), alpha)


@unittest.skipIf(Image is None, "Pillow 없음")
class ColorChangeCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lit = fire_check.load(FIXTURES / "iphone_2108_lit.jpg")
        cls.night = fire_check.load(FIXTURES / "iphone_2204_room_lamp.jpg")

    def look(self, now, base):
        return fire_check.analyse([now, now], base)

    def test_tonight_light_off_with_the_room_lamp_is_not_smoke(self):
        result = self.look(self.night, self.lit)
        self.assertFalse(result["smoke"])
        self.assertTrue(result["light_changed"] and result["color_changed"])
        self.assertEqual(result["haze"]["skip"], "color")
        self.assertGreater(result["tint"], 2)                      # 빨강/파랑 비율이 2.6배

    def test_without_the_color_check_it_is_the_same_false_alarm(self):
        with mock.patch.object(fire_check, "TINT_RATIO", 100), mock.patch.object(fire_check, "relit", return_value=False):
            result = self.look(self.night, self.lit)
        self.assertTrue(result["smoke"], result["haze"])           # 실제 오탐을 그대로 재현한다
        self.assertFalse(result["light_changed"])                  # 밝기는 0.84배라 밝기만으로는 몰랐다

    def test_turning_the_light_back_on_is_not_smoke(self):
        self.assertFalse(self.look(self.lit, self.night)["smoke"])

    def test_the_same_scene_is_calm(self):
        for base in (self.lit, self.night):
            result = self.look(base, base)
            self.assertFalse(result["smoke"] or result["light_changed"], result)

    def test_smoke_is_still_seen_by_day_and_at_night_with_the_room_lamp(self):
        """연기는 그 자리의 빛을 흩뜨릴 뿐이라 빛 색을 크게 바꾸지 않는다. 회색·갈색·주황빛 연기 모두 색 변화로 넘기지 않는다."""
        cases = ((self.lit, (150, 150, 155)), (self.lit, (175, 160, 145)), (self.night, (150, 150, 155)),
                 (self.night, (220, 220, 225)), (self.night, (120, 95, 70)))
        for base, color in cases:
            for alpha in (0.2, 0.4, 0.6):
                result = self.look(veil(base, alpha, color), base)
                self.assertFalse(result["color_changed"], (color, alpha, result["tint"]))
                self.assertTrue(result["smoke"], (color, alpha, result["haze"]))

    def test_a_strong_warm_tint_counts_as_a_light_change(self):
        red, green, blue = self.lit.split()
        warm = Image.merge("RGB", (red.point(lambda v: min(255, int(v * 1.5))), green, blue.point(lambda v: int(v * 0.6))))
        result = self.look(warm, self.lit)
        self.assertTrue(result["color_changed"])
        self.assertFalse(result["smoke"])


@unittest.skipIf(Image is None, "Pillow 없음")
class RedLedOnlyTest(unittest.TestCase):
    """2026-12-19 06:02 조명이 꺼진 새벽, 빨강 LED 빛만 남은 아주 어두운 화면(밝기 14, R 33 G 6 B 8)을 연기로 잘못 봤다 (흐림 0.308).
    fixtures/fire/iphone_1219_red_led_*.jpg는 그때 알림 사진의 기준(왼쪽)과 지금(오른쪽)이다."""

    @classmethod
    def setUpClass(cls):
        cls.base = fire_check.load(FIXTURES / "iphone_1219_red_led_base.jpg")
        cls.now = fire_check.load(FIXTURES / "iphone_1219_red_led_now.jpg")

    def test_a_dark_scene_lit_only_by_a_red_led_is_not_judged(self):
        with mock.patch.object(fire_check, "HAZE_DARK", 12):
            result = fire_check.analyse([self.now, self.now], self.base)
            self.assertFalse(result["smoke"])
            self.assertFalse(result["haze"]["evaluated"])
            self.assertEqual(result["haze"]["skip"], "dark")
            self.assertGreater(result["luma"], fire_check.HAZE_DARK)          # 밝기만 보면 어둡지 않다고 봤던 화면
            self.assertLess(fire_check.other_light(self.now), fire_check.HAZE_DARK_OTHER)

    def test_without_the_check_it_is_the_same_false_alarm(self):
        with mock.patch.object(fire_check, "HAZE_DARK", 12), mock.patch.object(fire_check, "HAZE_DARK_OTHER", 0):
            result = fire_check.analyse([self.now, self.now], self.base)
        self.assertTrue(result["smoke"], result["haze"])                  # 실제 오탐을 그대로 재현한다

    def test_lit_scenes_are_still_judged(self):
        lit = fire_check.load(FIXTURES / "iphone_2108_lit.jpg")
        self.assertGreater(fire_check.other_light(lit), 3 * fire_check.HAZE_DARK_OTHER)
        result = fire_check.analyse([veil(lit, 0.3), veil(lit, 0.3)], lit)
        self.assertTrue(result["smoke"], result["haze"])                  # 조명 켠 화면의 연기는 여전히 잡는다

    def test_white_dim_scenes_are_still_judged(self):
        """어두워도 흰빛이면 (초록·파랑이 충분하면) 본다. 웹캠처럼 어두운 화면이 연기를 놓치지 않게."""
        lit = fire_check.load(FIXTURES / "iphone_2108_lit.jpg")
        dim = Image.eval(lit, lambda v: int(v * 0.4))
        self.assertGreater(fire_check.other_light(dim), fire_check.HAZE_DARK_OTHER)
        result = fire_check.analyse([veil(dim, 0.3, (60, 60, 62))] * 2, dim)
        self.assertTrue(result["haze"]["evaluated"])


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class LightSwitchWatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.clock = Clock()
        self.sent = []
        self.results = []
        self.watch = fire.FireWatch(self.dir, lambda frames, baseline: self.results.pop(0), lambda *a: True,
                                    lambda kind, message, photo=None: self.sent.append(kind), "아이폰 카메라", clock=self.clock)
        self.frame = self.dir / "frame.jpg"
        self.frame.write_bytes(b"day")

    def see(self, smoke=True, evaluated=True, skip=None, advance=20):
        haze = {"evaluated": evaluated, "score": (0.8 if smoke else 0.0) if evaluated else 0.0}
        if skip:
            haze["skip"] = skip
        self.results.append({"ok": True, "flame": False, "smoke": smoke and evaluated, "light_changed": not evaluated,
                             "luma": 50, "haze": haze, "blobs": []})
        self.clock.advance(advance)
        return self.watch.check([self.frame, self.frame])

    def baseline(self):
        return self.watch.baseline_path.read_bytes()

    def alarm(self):
        self.see(False)                                            # 첫 확인에서 기준 사진을 찍는다
        for _ in range(fire.SMOKE_CONFIRM):
            self.see()
        self.assertEqual(self.sent, ["smoke"])

    def test_after_a_light_switch_smoke_is_not_counted_until_a_new_baseline_is_taken(self):
        self.see(False)
        self.assertEqual(self.baseline(), b"day")
        self.assertTrue(self.watch.light_switched(False))
        self.frame.write_bytes(b"night")
        self.see()                                                 # 지난 기준 사진과 비교하면 뿌옇게 보인다
        self.assertTrue(self.watch.status()["settling"])
        self.assertEqual(self.watch.status()["haze_skip"], "settling")
        self.see()
        self.assertEqual(self.baseline(), b"day")                  # 카메라가 맞추는 동안은 아직 안 찍는다
        self.see()                                                 # 60초가 지나 새로 찍는다
        self.assertEqual(self.baseline(), b"night")
        self.assertFalse(self.watch.status()["settling"])
        self.assertEqual(self.watch.smoke.streak, 0)
        self.assertEqual(self.sent, [])
        for _ in range(fire.SMOKE_CONFIRM):                       # 그 뒤 진짜로 뿌예지면 평소처럼 알린다
            self.see()
        self.assertEqual(self.sent, ["smoke"])

    def test_a_light_switch_during_an_alarm_keeps_the_baseline(self):
        self.alarm()
        self.assertFalse(self.watch.light_switched(False))         # 화재 잠금으로 끈 때 등: 지금 모습을 평소로 삼지 않는다
        self.frame.write_bytes(b"night")
        for _ in range(10):
            self.see(advance=60)
        self.assertEqual(self.baseline(), b"day")

    def test_an_alarm_is_not_cleared_while_the_camera_cannot_judge(self):
        self.alarm()
        for _ in range(40):                                        # 40분 동안 빛 색이 바뀌어 연기를 판단 못 함
            self.see(evaluated=False, skip="color", advance=60)
        self.assertTrue(self.watch.status()["smoke_alerting"])
        self.assertNotIn("smoke_clear", self.sent)
        self.see(False, advance=60)                                # 다시 보이자마자 풀지 않고
        self.assertNotIn("smoke_clear", self.sent)
        for _ in range(10):                                        # 10분 맑아야 푼다
            self.see(False, advance=60)
        self.assertEqual(self.sent[-1], "smoke_clear")

    def test_unlocking_resets_the_alarm_and_takes_a_new_baseline(self):
        self.alarm()
        self.watch.acknowledge()
        status = self.watch.status()
        self.assertFalse(status["smoke_alerting"] or status["alerting"])
        self.assertTrue(status["settling"])
        self.frame.write_bytes(b"after")
        for _ in range(3):
            self.see()
        self.assertEqual(self.baseline(), b"after")
        for _ in range(10):
            self.see(False, advance=60)
        self.assertEqual(self.sent, ["smoke"])                     # 다시 알림도, 해제 알림도 없다


class FakeWatch:
    def __init__(self, accept=True):
        self.switched = []
        self.acknowledged = 0
        self.accept = accept

    def light_switched(self, on):
        self.switched.append(on)
        return self.accept

    def acknowledge(self):
        self.acknowledged += 1

    def status(self):
        return {"alerting": False, "smoke_alerting": False, "blind": False}


class GatewayLightChangeTest(unittest.TestCase):
    def setUp(self):
        self.state = (True, False)
        self.watches = [FakeWatch(), FakeWatch(accept=False)]
        light_stub = mock.Mock()
        light_stub.light_state = lambda: self.state
        light_stub.unlock = lambda: True
        light_stub.snapshot = lambda: {"locked": None}
        for patch in (mock.patch.object(gateway, "LIGHT", light_stub),
                      mock.patch.object(gateway, "FIRES", [("iphone", None, self.watches[0]), ("webcam", None, self.watches[1])]),
                      mock.patch.object(gateway, "HEAT", None)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_cameras_hear_about_a_light_switch(self):
        self.assertTrue(gateway.watch_light(None))                 # 처음 본 상태는 바뀐 것이 아니다
        self.assertEqual(self.watches[0].switched, [])
        self.state = (False, False)
        self.assertFalse(gateway.watch_light(True))
        self.assertEqual([w.switched for w in self.watches], [[False], [False]])
        self.assertFalse(gateway.watch_light(False))
        self.assertEqual(self.watches[0].switched, [False])

    def test_a_fire_lock_cut_is_not_a_light_switch(self):
        self.state = (False, True)
        self.assertFalse(gateway.watch_light(True))
        self.assertEqual(self.watches[0].switched, [])

    def test_unknown_plug_state_keeps_the_last_one(self):
        self.state = (None, False)
        self.assertTrue(gateway.watch_light(True))
        self.assertEqual(self.watches[0].switched, [])
        with mock.patch.object(gateway, "LIGHT", None):
            self.assertIsNone(gateway.watch_light(None))

    def test_unlock_resets_the_camera_alarms(self):
        result = gateway.Handler.post_fire_unlock(None, {"confirm": True})
        self.assertTrue(result["unlocked"])
        self.assertEqual([w.acknowledged for w in self.watches], [1, 1])

    def test_repeats_alert_again_but_do_not_lock_again(self):
        calls = []
        self_light = mock.Mock()
        with mock.patch.object(gateway, "LIGHT", self_light), mock.patch.object(gateway, "FIRE_CUTOFF", True), \
                mock.patch.object(gateway, "notify", lambda kind, message, photo=None: calls.append(kind)):
            for kind in ("fire_repeat", "smoke_repeat", "fire_heat_repeat"):
                gateway.fire_notify(kind, "m")
        self.assertEqual(calls, ["fire_repeat", "smoke_repeat", "fire_heat_repeat"])
        self_light.lock_out.assert_not_called()
        self.assertTrue({"fire_repeat", "smoke_repeat", "fire_heat_repeat"} <= gateway.URGENT_KINDS)


class LightStateTest(unittest.TestCase):
    def test_light_state_reports_the_plug_and_the_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = LockFake(directory, hhmm="12:00", plug_on=True)
            controller = fake.controller()
            self.assertEqual(controller.light_state(), (None, False))   # 아직 플러그를 읽지 않았다
            controller.switch(True)
            self.assertEqual(controller.light_state(), (True, False))
            controller.lock_out("x")
            self.assertEqual(controller.light_state(), (False, True))


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(Image is None, "Pillow 없음")
class CameraShiftTest(unittest.TestCase):
    """2026-12-19 21:45 웹캠이 평소 사진보다 320점 사진에서 1~2점 어긋난 채 흐림 점수 0.31로 연기 경보(조명 차단)를 냈다.
    fixtures/fire/webcam_1219_*: 그날 21:00 기준 사진과 21:45 사진을 320점으로 줄인 것."""

    @classmethod
    def setUpClass(cls):
        cls.base = fire_check.load(FIXTURES / "webcam_1219_2100_base.jpg")
        cls.now = fire_check.load(FIXTURES / "webcam_1219_2145_shifted.jpg")

    def test_the_small_shift_alone_is_the_false_alarm_without_alignment(self):
        with mock.patch.object(fire_check, "ALIGN_REACH", 0):
            result = fire_check.analyse([self.now] * 3, self.base)
        self.assertGreaterEqual(result["haze"]["score"], 0.30)
        self.assertTrue(result["smoke"])

    def test_aligned_it_is_calm(self):
        result = fire_check.analyse([self.now] * 3, self.base)
        self.assertFalse(result["smoke"])
        self.assertLess(result["haze"]["score"], 0.1)
        self.assertNotEqual(result["haze"]["shift"], [0, 0])

    def test_real_smoke_is_still_seen_even_when_the_picture_is_shifted(self):
        smoky = veil(self.now, 0.4)
        result = fire_check.analyse([smoky] * 3, self.base)
        self.assertTrue(result["smoke"])

    def test_same_picture_is_not_moved(self):
        shifted, moved = fire_check.align(self.base, self.base)
        self.assertEqual(moved, (0, 0))
        self.assertIs(shifted, self.base)

    def test_a_shift_beyond_the_reach_is_left_alone(self):
        from PIL import ImageChops
        far = ImageChops.offset(self.base, 12, 0)
        _, moved = fire_check.align(far, self.base)
        self.assertEqual(moved, (0, 0))
