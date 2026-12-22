"""성장 그래프 측정 시험: 초록 면적이 늘면 값이 늘고, 어두운 사진·정각이 아닌 사진은 건너뛰는지, 캐시가 쓰이는지.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gateway  # noqa: E402
import growth_check  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

ROIS = "0.0,0.5,0.5,0.5;0.5,0.5,0.5,0.5"


def frame(path, leaf_left=0, leaf_right=0, bright=90):
    """흙색 바탕에 왼쪽·오른쪽 화분 자리에 초록 사각형(변 길이 leaf_*)을 그린다."""
    im = Image.new("RGB", (200, 200), (bright, int(bright * 0.8), int(bright * 0.6)))
    d = ImageDraw.Draw(im)
    if leaf_left:
        d.rectangle((20, 120, 20 + leaf_left, 120 + leaf_left), fill=(40, 200, 40))
    if leaf_right:
        d.rectangle((120, 120, 120 + leaf_right, 120 + leaf_right), fill=(40, 200, 40))
    im.save(path, quality=95)


@unittest.skipIf(Image is None, "Pillow 없음")
class GrowthCheckTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.cache = self.dir / "cache.json"
        self.photos = self.dir / "p"
        self.photos.mkdir()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def run_check(self):
        return growth_check.run(self.photos, self.cache, ROIS)

    def test_green_area_grows_with_the_leaves(self):
        frame(self.photos / "20261215-140000.jpg", 5, 0)
        frame(self.photos / "20261217-140000.jpg", 20, 10)
        frame(self.photos / "20261219-140000.jpg", 40, 10)
        points = self.run_check()["points"]
        left = [p["pots"][0] for p in points]
        self.assertEqual([p["day"] for p in points], ["20261215", "20261217", "20261219"])
        self.assertLess(left[0], left[1])
        self.assertLess(left[1], left[2])
        self.assertEqual(points[0]["pots"][1], 0)
        self.assertGreater(points[1]["pots"][1], 0)

    def test_dark_and_off_hour_photos_are_skipped(self):
        frame(self.photos / "20261219-140000.jpg", 20, 20)
        frame(self.photos / "20261219-020000.jpg", 20, 20)            # 한밤: 대상 시각이 아님
        frame(self.photos / "20261219-141500.jpg", 20, 20)            # 정각이 아님
        frame(self.photos / "20261219-160000.jpg", 20, 20, bright=3)  # 조명 꺼짐
        self.assertEqual([p["name"] for p in self.run_check()["points"]], ["20261219-140000.jpg"])

    def test_measured_photos_are_not_measured_again(self):
        frame(self.photos / "20261219-140000.jpg", 20, 20)
        self.run_check()
        calls = []
        real = growth_check.measure
        growth_check.measure = lambda *a: calls.append(a) or real(*a)
        try:
            frame(self.photos / "20261219-160000.jpg", 25, 20)
            self.assertEqual(len(self.run_check()["points"]), 2)
        finally:
            growth_check.measure = real
        self.assertEqual(len(calls), 1)

    def test_changed_area_remeasures_everything(self):
        frame(self.photos / "20261219-140000.jpg", 20, 20)
        self.run_check()
        other = growth_check.run(self.photos, self.cache, "0.0,0.0,0.5,0.5;0.5,0.0,0.5,0.5")
        self.assertEqual(other["points"][0]["pots"], [0, 0])

    def shares(self, leaf, soil, side=20):
        im = Image.new("RGB", (200, 200), soil)
        ImageDraw.Draw(im).rectangle((20, 120, 20 + side - 1, 120 + side - 1), fill=leaf)
        return growth_check.green_share(im, (0.0, 0.5, 0.5, 0.5))[0]

    def test_the_same_leaf_counts_the_same_in_dim_and_bright_light(self):
        """12/21 어두운 조명의 짙은 잎(58,82,56)과 12/22 밝은 조명의 잎(97,119,56)은 예전 기준(+25)에서 다 빠졌다."""
        dim = self.shares((58, 82, 56), (44, 40, 47))
        bright = self.shares((97, 119, 56), (82, 66, 54))
        self.assertAlmostEqual(dim, 4.0, delta=0.5)
        self.assertAlmostEqual(bright, dim, delta=0.2)

    def test_a_bluish_picture_does_not_lose_the_leaf(self):
        self.assertAlmostEqual(self.shares((56, 86, 77), (40, 38, 54)), 4.0, delta=0.5)      # 12/20 18시처럼 푸른 화면

    def test_soil_is_not_counted_even_in_a_very_blue_picture(self):
        for soil in ((44, 40, 47), (82, 66, 54), (40, 38, 54), (30, 45, 80)):
            self.assertEqual(self.shares(soil, soil), 0.0, soil)

    def test_values_measured_with_the_old_method_are_measured_again(self):
        frame(self.photos / "20261219-140000.jpg", 20, 20)
        old_key = "0.0000,0.5000,0.5000,0.5000;0.5000,0.5000,0.5000,0.5000|12,14,16,18"
        growth_check.save_cache(self.cache, old_key, {"20261219-140000.jpg": [0.001, 0.001]})
        self.assertGreater(self.run_check()["points"][0]["pots"][0], 1)

    def test_bad_roi_text_is_refused(self):
        with self.assertRaises(ValueError):
            growth_check.parse_rois("1.5,0,1,1")


class GrowthPayloadTest(unittest.TestCase):
    def setUp(self):
        gateway.GROWTH_MEMO.update(at=0.0, body=None)

    def test_adds_a_kst_timestamp_and_reuses_the_result_for_two_minutes(self):
        calls = []

        def run():
            calls.append(1)
            return json.dumps({"rois": [], "points": [{"name": "n", "day": "20261219", "time": "14:00", "pots": [1.0, 2.0]}]})
        first = gateway.growth_payload(now=1000.0, run=run)
        self.assertEqual(first["points"][0]["ts"], 1797656400)   # 2026-12-19 14:00 KST
        gateway.growth_payload(now=1060.0, run=run)
        self.assertEqual(len(calls), 1)
        gateway.growth_payload(now=1200.0, run=run)
        self.assertEqual(len(calls), 2)

    def test_photos_before_the_start_day_are_left_out(self):
        points = [{"name": "a", "day": "20261201", "time": "14:00", "pots": [0, 0]},
                  {"name": "b", "day": "20261213", "time": "14:00", "pots": [0, 0]}]
        result = gateway.growth_payload(now=5.0, run=lambda: json.dumps({"rois": [], "points": points}))
        self.assertEqual([p["name"] for p in result["points"]], ["b"])

    def test_a_failure_is_not_remembered(self):
        result = gateway.growth_payload(now=1.0, run=lambda: json.dumps({"error": "x"}))
        self.assertIn("error", result)
        self.assertIsNone(gateway.GROWTH_MEMO["body"])
        self.assertIn("error", gateway.growth_payload(now=2.0, run=lambda: (_ for _ in ()).throw(RuntimeError("x"))))


if __name__ == "__main__":
    unittest.main()
