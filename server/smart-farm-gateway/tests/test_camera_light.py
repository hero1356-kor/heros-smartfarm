"""조명이 바뀐 것을 카메라가 옮겨진 것으로 알리지 않는지 (12/21~23 아이폰, 점등·소등 때마다 온 '위치가 크게 바뀌었어요').
사진은 실제 타임랩스를 480px로 줄인 것이다."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sprout  # noqa: E402
import sprout_check  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

LEFT, RIGHT = (0.275, 0.784, 0.17, 0.052), (0.715, 0.781, 0.17, 0.052)


@unittest.skipIf(Image is None, "Pillow 없음")
class CameraLightTest(unittest.TestCase):
    def photo(self, name):
        with Image.open(HERE / "fixtures" / "camera" / ("iphone_" + name + ".jpg")) as im:
            return im.convert("RGB")

    def outline(self, now, before):
        return sprout_check.outline_match(now, before, [LEFT, RIGHT])

    def test_light_changes_are_not_a_move(self):
        for before, now in (("1221_2100_lit", "1221_2215_lights_out"), ("1221_2215_lights_out", "1222_0615_lit"),
                            ("1222_0615_lit", "1222_0645_bright")):
            result = sprout_check.analyse(self.photo(now), self.photo(before), LEFT, other=RIGHT)
            self.assertFalse(sprout.SproutWatch._big_move(result), (before, now, result["match"], result["outline"]))

    def test_a_real_move_is_still_seen_in_any_light(self):
        before = self.photo("1222_0615_lit")
        for name in ("1222_0615_lit", "1222_0645_bright"):
            now = self.photo(name)
            w, h = now.size
            for label, moved in (("옆으로 3%", now.crop((14, 0, w + 14, h))), ("옆으로 7%", now.crop((33, 0, w + 33, h))),
                                 ("아래로 5%", now.crop((0, 24, w, h + 24))), ("3도 기울임", now.rotate(3))):
                self.assertLess(self.outline(moved, before), sprout.OUTLINE_SAME, (name, label))

    def test_a_moved_camera_is_reported_as_a_big_move(self):
        before = self.photo("1222_0615_lit")
        w, h = before.size
        moved = before.crop((33, 0, w + 33, h))
        self.assertTrue(sprout.SproutWatch._big_move(sprout_check.analyse(moved, before, LEFT, other=RIGHT)))


class BigMoveTest(unittest.TestCase):
    def test_the_outline_decides_only_when_it_was_measured(self):
        jump = {"match": 0.2, "shift": [135, 135], "size": [1440, 1920]}
        self.assertTrue(sprout.SproutWatch._big_move(jump))
        self.assertTrue(sprout.SproutWatch._big_move(dict(jump, outline=0.3)))
        self.assertTrue(sprout.SproutWatch._big_move(dict(jump, outline=None)))
        self.assertFalse(sprout.SproutWatch._big_move(dict(jump, outline=0.61)))


if __name__ == "__main__":
    unittest.main()
