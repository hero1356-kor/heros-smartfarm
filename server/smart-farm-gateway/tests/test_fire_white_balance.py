"""카메라가 화면 전체의 색(화이트밸런스)이나 밝기를 바꾼 것을 불꽃으로 잘못 보지 않는지 시험.
2026-12-23 23:15 식물등이 꺼지고 주황 실내등만 켠 밤에, 빨강 LED가 비친 바닥과 철망을 아이폰 사진에서 불꽃으로 잘못 봤다 (조명 잠금까지 걸림).
fixtures/fire/의 iphone_1223_*는 그 전 평소 사진(22:45)과 1초 간격으로 받은 사진 3장 두 묶음(23:20, 23:24)을 분석 크기로 줄인 것이다.
불꽃은 진짜로 시험할 수 없어서 합성 불꽃을 그 사진 위에 그린다.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import fire_check  # noqa: E402
from test_fire import flame  # noqa: E402

try:
    from PIL import Image, ImageChops
except ImportError:
    Image = None

FIXTURES = HERE / "fixtures" / "fire"


def wobble(image, red, green, blue):
    """화면 전체의 채널마다 배율을 곱한다 (화이트밸런스나 노출이 바뀐 사진)."""
    return image.point([min(255, round(value * gain)) for gain in (red, green, blue) for value in range(256)])


@unittest.skipIf(Image is None, "Pillow 없음")
class WhiteBalanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = fire_check.load(FIXTURES / "iphone_1223_2245_base.jpg")
        cls.bursts = [[fire_check.load(FIXTURES / "iphone_1223_{}_lamp_{}.jpg".format(at, i)) for i in (1, 2, 3)] for at in ("2320", "2324")]
        cls.lit = fire_check.load(FIXTURES / "iphone_2108_lit.jpg")

    def burn(self, frames, cx, cy, height):
        return [flame(frame, cx, cy, height, seed) for seed, frame in enumerate(frames, 1)]

    def test_that_night_is_not_a_flame(self):
        for frames in self.bursts:
            result = fire_check.analyse(frames, self.base)
            self.assertFalse(result["flame"], result)
            self.assertEqual(result["flicker_px"], 0)
            self.assertGreater(result["new_px"], 500)       # 기준 사진과 색이 달라 바닥이 "새로 생긴 불꽃색"으로 보이는 것은 그대로다

    def test_without_the_color_difference_check_it_is_the_same_false_alarm(self):
        with mock.patch.multiple(fire_check, FLICKER_RG=0, FLICKER_B=0, UNSTEADY=2):      # UNSTEADY는 뒤에 더한 조건이라 함께 끈다
            for frames in self.bursts:
                self.assertTrue(fire_check.analyse(frames, self.base)["flame"])     # 실제 오탐을 그대로 재현한다

    def test_a_flame_on_that_same_night_is_still_found_where_it_is(self):
        for frames in self.bursts:
            for cx, cy in ((48, 100), (120, 180), (190, 110), (84, 250)):
                result = fire_check.analyse(self.burn(frames, cx, cy, 40), self.base)
                self.assertTrue(result["flame"], (cx, cy))
                spots = [blob["at"] for blob in result["blobs"]]
                self.assertTrue(any(x0 < cx / 240 < x1 and y0 < (cy - 15) / 320 < y1 for x0, y0, x1, y1 in spots), (cx, cy, spots))

    def test_a_small_flame_on_that_night_is_found(self):
        for frames in self.bursts:
            self.assertTrue(fire_check.analyse(self.burn(frames, 120, 180, 18), self.base)["flame"])

    def test_a_stronger_wobble_is_quiet_but_a_flame_in_it_is_not(self):
        """본 것보다 크게(파랑 ±30%) 흔들려도 조용하고, 그 속에 불꽃이 있으면 잡는다."""
        rnd = random.Random(23)
        for frames in self.bursts:
            for _ in range(4):
                shaken = [wobble(f, rnd.uniform(0.93, 1.07), rnd.uniform(0.9, 1.1), rnd.uniform(0.7, 1.3)) for f in frames]
                self.assertFalse(fire_check.analyse(shaken, self.base)["flame"])
                self.assertTrue(fire_check.analyse(self.burn(shaken, 120, 180, 40), self.base)["flame"])

    def test_an_exposure_step_is_not_a_flame(self):
        """자동 노출이 한 장에서만 어둡게 잡아도 화면 전체가 함께 변한 것이다."""
        for frames in self.bursts:
            steps = [frames[0], wobble(frames[1], 0.7, 0.7, 0.7), frames[2]]
            self.assertFalse(fire_check.analyse(steps, self.base)["flame"])

    def test_a_flame_that_lights_up_the_room_is_found(self):
        """불빛이 둘레를 따뜻하게 밝히며 흔들려도, 화면 전체 변화를 맞추느라 불꽃을 지우지 않는다."""
        dark = self.bursts[0][0].point(lambda value: value // 8)
        for scene in (dark, self.lit):
            size = scene.size
            glowing = [ImageChops.add(scene, Image.new("RGB", size, (int(60 * k), int(30 * k), int(8 * k)))) for k in (0.5, 1.5, 0.9)]
            frames = self.burn(glowing, size[0] // 2, size[1] // 2, 45)
            self.assertTrue(fire_check.analyse(frames, scene)["flame"])

    def test_the_picture_is_matched_only_when_enough_of_it_is_calm(self):
        frame = self.bursts[0][0]
        half = wobble(frame, 1, 1, 0.5)
        everywhere = Image.new("L", frame.size, 255)
        nowhere = Image.new("L", frame.size, 0)
        self.assertLess(max(ImageChops.difference(fire_check.match(frame, half, everywhere), half).convert("L").getdata()), 20)
        self.assertIs(fire_check.match(frame, half, nowhere), frame)


if __name__ == "__main__":
    unittest.main()
