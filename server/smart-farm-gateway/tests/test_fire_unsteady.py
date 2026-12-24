"""사진 3장을 찍는 사이 카메라의 초점·노출이나 방 불빛이 바뀐 것을 불꽃으로 잘못 보지 않는지 시험.
2026-12-24 22:39 식물등이 꺼진 어두운 방에서 아이폰이 초점과 노출을 다시 맞추는 사이, 붉은 빛이 비친 철망과 화분을 불꽃으로 잘못 봤다 (조명 잠금까지 걸림).
fixtures/fire/의 iphone_1224_*는 그 전 평소 사진(22:25)과 1초 간격으로 받은 사진 3장 세 묶음을 분석 크기로 줄인 것이다.
  2236_focus: 세 번째 장에서 초점이 바뀌어 화면이 2% 작아지고 흐려졌다. 2239_exposure: 세 번째 장이 1.3배 밝아졌다.
  2242_drift: 세 장에 걸쳐 밝기와 초점이 조금씩 바뀌었다.
불꽃은 진짜로 시험할 수 없어서 합성 불꽃을 그 사진 위에 그린다.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import random
import sys
import unittest
from itertools import permutations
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


def burst(name):
    return [fire_check.load(FIXTURES / "{}_{}.jpg".format(name, i)) for i in (1, 2, 3)]


def found_at(result, frame, cx, cy, height):
    """불꽃을 그린 그 자리에서 찾았는지."""
    x, y = cx / frame.width, (cy - height * 0.4) / frame.height
    return any(x0 - 0.03 <= x <= x1 + 0.03 and y0 - 0.03 <= y <= y1 + 0.03 for x0, y0, x1, y1 in (blob["at"] for blob in result["blobs"]))


@unittest.skipIf(Image is None, "Pillow 없음")
class UnsteadyPictureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = fire_check.load(FIXTURES / "iphone_1224_2225_base.jpg")
        cls.bursts = {name: burst("iphone_1224_" + name) for name in ("2236_focus", "2239_exposure", "2242_drift")}
        cls.steady = burst("iphone_1223_2320_lamp")

    def test_that_night_is_not_a_flame(self):
        for name, frames in self.bursts.items():
            result = fire_check.analyse(frames, self.base)
            self.assertFalse(result["flame"], (name, result))
            self.assertGreater(result["unsteady"], fire_check.UNSTEADY * 2, name)
            self.assertGreater(result["flicker_px"], fire_check.FLICKER_ALONE, name)       # 깜빡인 점 자체는 그대로 많다

    def test_without_the_check_it_is_the_same_false_alarm(self):
        with mock.patch.object(fire_check, "UNSTEADY", 2):
            for name, frames in self.bursts.items():
                self.assertTrue(fire_check.analyse(frames, self.base)["flame"], name)       # 실제 오탐을 그대로 재현한다

    def test_it_does_not_matter_when_the_change_happens(self):
        """초점이 첫 장 뒤에 바뀌어도, 가운데 한 장에서만 바뀌었다 돌아와도, 세 장이 어떤 순서로 달라져도 조용하다."""
        for name, frames in self.bursts.items():
            for order in permutations(range(3)):
                result = fire_check.analyse([frames[i] for i in order], self.base)
                self.assertFalse(result["flame"], (name, order, result["blobs"]))
            for middle in (frames[1], frames[2]):
                self.assertFalse(fire_check.analyse([frames[0], middle, frames[0]], self.base)["flame"], name)

    def test_a_flame_at_that_moment_is_still_found(self):
        """화면이 흔들리는 순간에도 합성 불꽃은 열에 아홉 번 넘게 그 자리에서 잡는다 (20초마다 다시 보므로 한 번 놓쳐도 알림이 간다)."""
        rnd, tries, hits = random.Random(24), 0, 0
        for frames in self.bursts.values():
            for height in (14, 20, 30, 45):
                for _ in range(4):
                    cx, cy = rnd.randint(30, 210), rnd.randint(height + 20, 300)
                    burning = [flame(frame, cx, cy, height, rnd.randint(1, 10 ** 6)) for frame in frames]
                    tries += 1
                    hits += found_at(fire_check.analyse(burning, self.base), frames[0], cx, cy, height)
        self.assertGreaterEqual(hits, tries * 0.9, (hits, tries))

    def test_a_big_fire_that_lights_up_the_shaking_picture_is_found(self):
        """큰 불은 방을 밝히며 흔들려서 화면 전체를 흔든다. 그래도 거르지 않는다."""
        for name, frames in self.bursts.items():
            for seed in range(3):
                rnd = random.Random(seed)
                glow = [Image.new("RGB", frame.size, (int(60 * k), int(30 * k), int(8 * k))) for frame in frames for k in [rnd.uniform(0.3, 2.2)]]
                burning = [flame(ImageChops.add(frame, light), 60 + 60 * seed, 230, 100, rnd.randint(1, 10 ** 6)) for frame, light in zip(frames, glow)]
                self.assertTrue(fire_check.analyse(burning, self.base)["flame"], (name, seed))

    def test_steady_pictures_are_judged_as_before(self):
        """화면이 가만히 있으면 예전 규칙 그대로다: 한 방향으로만 커지는 불꽃(되돌아온 점이 없다)도 잡는다."""
        base = fire_check.load(FIXTURES / "iphone_1223_2245_base.jpg")
        self.assertLess(fire_check.analyse(self.steady, base)["unsteady"], fire_check.UNSTEADY / 2)
        growing = [flame(frame, 120, 180, height, 5) for frame, height in zip(self.steady, (16, 28, 44))]
        result = fire_check.analyse(growing, base)
        self.assertLess(result["unsteady"], fire_check.UNSTEADY)
        self.assertTrue(found_at(result, growing[0], 120, 180, 28), result)

    def test_one_or_two_pictures_do_not_break_it(self):
        frames = self.bursts["2239_exposure"]
        self.assertFalse(fire_check.analyse(frames[:1], self.base)["flame"])
        self.assertTrue(fire_check.analyse(frames[1:], self.base)["ok"])


if __name__ == "__main__":
    unittest.main()
