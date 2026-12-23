"""조명이 바뀐 것을 카메라가 옮겨진 것으로 알리지 않는지 (12/21~23 아이폰, 점등·소등 때마다 온 '위치가 크게 바뀌었어요').
2026-12-23 23:50에는 불을 모두 끈 화면(작은 LED 불빛만 남음)을 낮 사진과 비교해 또 잘못 알렸다 (iphone_1223_*).
사진은 실제로 받은 사진을 480px로 줄인 것이다."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


@unittest.skipIf(Image is None, "Pillow 없음")
class DarkPhotoTest(unittest.TestCase):
    """불을 모두 끈 어두운 사진은 카메라가 제자리여도 윤곽이 달라 보여서 위치를 비교하지 않는다."""
    LIT, LAMP, DARK = "1223_0633_lit", "1223_2330_room_lamp", "1223_2350_dark"

    def path(self, name):
        return HERE / "fixtures" / "camera" / ("iphone_" + name + ".jpg")

    def look(self, frame, baseline):
        photos = [Image.open(path).convert("RGB") if path else None for path in (frame, baseline)]
        return sprout_check.analyse(photos[0], photos[1], LEFT, "pale", other=RIGHT)

    def test_a_dark_photo_is_skipped_as_dark(self):
        result = self.look(self.path(self.DARK), self.path(self.LIT))
        self.assertLess(result["bright"], sprout.BRIGHT_MIN)            # 게이트웨이가 "어두워서 건너뜀"으로 넘긴다
        self.assertEqual((result["match"], result["outline"], result["shift"], result["moved"]), (None, None, [0, 0], False))

    def test_without_the_dark_check_it_is_the_same_false_alarm(self):
        with mock.patch.object(sprout_check, "DARK_LUMA", 0):
            result = self.look(self.path(self.DARK), self.path(self.LIT))
        self.assertGreaterEqual(result["bright"], sprout.BRIGHT_MIN)    # 빗나간 자리(반짝이는 화분 벽)를 재서 밝다고 봤다
        self.assertTrue(sprout.SproutWatch._big_move(result), result)

    def test_a_dark_baseline_does_not_call_the_morning_a_move(self):
        """어두운 사진이 기준으로 남아 있어도 아침에 조명이 켜진 것을 이동으로 보지 않는다."""
        result = self.look(self.path(self.LIT), self.path(self.DARK))
        self.assertGreaterEqual(result["bright"], sprout.BRIGHT_MIN)
        self.assertFalse(result["moved"] or sprout.SproutWatch._big_move(result), result)

    def test_the_room_lamp_is_still_compared(self):
        """실내등만 켠 밤은 어두운 사진이 아니다: 제자리면 조용하고, 옮기면 잡는다."""
        self.assertFalse(sprout.SproutWatch._big_move(self.look(self.path(self.LAMP), self.path(self.LIT))))
        with Image.open(self.path(self.LAMP)) as lamp, Image.open(self.path(self.LIT)) as lit:
            lamp, lit = lamp.convert("RGB"), lit.convert("RGB")
            w, h = lamp.size
            for moved in (lamp.crop((18, 0, w + 18, h)), lamp.crop((0, 24, w, h + 24)), lamp.rotate(4)):
                self.assertTrue(sprout.SproutWatch._big_move(sprout_check.analyse(moved, lit, LEFT, "pale", other=RIGHT)))

    def test_two_dim_photos_are_still_compared(self):
        """웹캠은 조명을 켜도 전체 밝기가 32쯤이다. 둘 다 어두우면(비슷한 밝기) 비교한다."""
        with Image.open(self.path(self.LIT)) as lit:
            dim = lit.convert("RGB").point(lambda value: value * 2 // 5)
        self.assertLess(sprout_check.luma(dim), sprout_check.DARK_LUMA)
        self.assertTrue(sprout_check.comparable(dim, dim))
        self.assertTrue(sprout_check.comparable(dim, dim.point(lambda value: value * 4 // 5)))
        self.assertFalse(sprout_check.comparable(dim, dim.point(lambda value: value // 3)))

    def test_nights_are_quiet_and_a_move_found_in_the_morning_is_told_once(self):
        """밤 사진에는 알리지도, 기준 사진을 바꾸지도 않는다. 밤사이 옮겨진 것은 아침에 두 번 연속 보이면 한 번 알린다."""
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory)
        sent = []
        watch = sprout.SproutWatch(directory / "w", self.look, lambda *a: None, camera="아이폰 카메라", camera_notify=sent.append)
        watch.check(self.path(self.LIT), "2026-12-10")                  # 첫 밝은 사진이 기준이 된다
        watch.state["detected_at"], watch.state["alerted"] = "2026-12-14 20:39", True
        baseline = watch.baseline.read_bytes()
        for _ in range(4):
            watch.check(self.path(self.DARK), "2026-12-10")
            self.assertEqual(watch.state["last"]["skipped"], "어두워서 건너뜀")
        self.assertEqual((sent, watch.baseline.read_bytes()), ([], baseline))
        watch.check(self.path(self.LIT), "2026-12-10")
        self.assertEqual((sent, watch.state["moved"]), ([], 0))         # 제자리면 아침에도 조용하다
        moved = directory / "moved.jpg"
        with Image.open(self.path(self.LIT)) as lit:
            lit.crop((36, 0, lit.width + 36, lit.height)).save(moved, "JPEG", quality=90)
        for _ in range(3):
            watch.check(moved, "2026-12-10")
        self.assertEqual(len(sent), 1)
        self.assertIn("위치가 크게 바뀌었어요", sent[0])


class BigMoveTest(unittest.TestCase):
    def test_the_outline_decides_only_when_it_was_measured(self):
        jump = {"match": 0.2, "shift": [135, 135], "size": [1440, 1920]}
        self.assertTrue(sprout.SproutWatch._big_move(jump))
        self.assertTrue(sprout.SproutWatch._big_move(dict(jump, outline=0.3)))
        self.assertTrue(sprout.SproutWatch._big_move(dict(jump, outline=None)))
        self.assertFalse(sprout.SproutWatch._big_move(dict(jump, outline=0.61)))


if __name__ == "__main__":
    unittest.main()
