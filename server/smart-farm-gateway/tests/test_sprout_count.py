"""싹 카운터 시험: 가까운 덩어리는 한 자리, 떨어진 새 덩어리가 연속으로 보이면 새 자리, 순간적인 것·어두운 사진은 세지 않는다.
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
import sprout_count  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

ROIS = "0.0,0.0,0.5,1.0;0.5,0.0,0.5,1.0"     # 400x300 사진의 왼쪽·오른쪽 화분
GREEN = (40, 200, 40)
FUTURE = 9999999999.0
PAST = 0.0


def photo(path, left=(), right=(), bright=1.0):
    """흙색 바탕에 초록 사각형 (x, y, 변) 목록을 그린다. 화분 안 좌표 (0~199, 0~299)."""
    base = tuple(int(c * bright) for c in (120, 90, 60))
    im = Image.new("RGB", (400, 300), base)
    d = ImageDraw.Draw(im)
    for x, y, n in left:
        d.rectangle((x, y, x + n, y + n), fill=GREEN)
    for x, y, n in right:
        d.rectangle((200 + x, y, 200 + x + n, y + n), fill=GREEN)
    im.save(path, quality=95)


@unittest.skipIf(Image is None, "Pillow 없음")
class SproutCountTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.photos = self.dir / "p"
        self.photos.mkdir()
        self.state = self.dir / "state.json"
        self.out = self.dir / "out"
        self.out.mkdir()
        self.tick = 0

    def tearDown(self):
        shutil.rmtree(self.dir)

    def add(self, **kw):
        self.tick += 1
        name = "20261220-%02d%02d00.jpg" % (9 + self.tick // 4, (self.tick % 4) * 15)
        photo(self.photos / name, **kw)
        return name

    def run_count(self, live_after=PAST):
        return sprout_count.run(self.photos, self.state, ROIS, "20261213", live_after, self.out)

    def feed(self, frames, live_after=PAST):
        result = None
        for kw in frames:
            self.add(**kw)
            result = self.run_count(live_after)
        return result

    def test_a_pair_of_leaves_close_together_is_one_place(self):
        pair = dict(left=[(60, 100, 12), (76, 106, 12)])
        result = self.feed([pair] * 4)
        self.assertEqual(result["pots"][0]["count"], 1)
        self.assertEqual(result["pots"][1]["count"], 0)

    def test_the_place_is_counted_only_after_it_is_seen_in_a_row(self):
        pair = dict(left=[(60, 100, 12)])
        self.add(**pair)
        self.assertEqual(self.run_count()["pots"][0]["count"], 0)
        self.add(**pair)
        self.assertEqual(self.run_count()["pots"][0]["count"], 0)
        self.add(**pair)
        result = self.run_count()
        self.assertEqual(result["pots"][0]["count"], 1)
        self.assertEqual([e["pot"] for e in result["events"]], [1])

    def test_a_new_sprout_far_away_is_a_new_place_and_growth_is_not(self):
        first = dict(left=[(60, 100, 12)])
        grown = dict(left=[(60, 100, 20), (78, 112, 14)])           # 같은 싹의 잎이 자라 번졌다
        second = dict(left=[(60, 100, 20), (150, 220, 12)])          # 멀리 떨어진 새 싹
        self.feed([first] * 3 + [grown] * 3)
        self.assertEqual(json.loads(self.state.read_text())["pots"][0]["sites"].__len__(), 1)
        result = self.feed([second] * 3)
        self.assertEqual(result["pots"][0]["count"], 2)
        self.assertEqual(result["events"][-1]["count"], 2)

    def test_two_sprouts_that_appear_together_far_apart_are_two_places(self):
        result = self.feed([dict(left=[(40, 40, 12), (150, 230, 12)])] * 3)
        self.assertEqual(result["pots"][0]["count"], 2)

    def test_a_shadow_that_shows_for_two_photos_is_not_a_sprout(self):
        self.feed([dict(left=[(60, 100, 12)])] * 3)
        result = self.feed([dict(left=[(60, 100, 12), (150, 220, 12)])] * 2 + [dict(left=[(60, 100, 12)])] * 3)
        self.assertEqual(result["pots"][0]["count"], 1)

    def test_dark_photos_are_skipped_without_breaking_the_streak(self):
        pair = dict(left=[(60, 100, 12)])
        result = self.feed([pair, pair, dict(left=[(60, 100, 12)], bright=0.1), pair])
        self.assertEqual(result["pots"][0]["count"], 1)

    def test_a_hand_in_the_picture_is_skipped(self):
        noise = dict(left=[(x, y, 6) for x in range(5, 190, 30) for y in range(10, 280, 40)])   # 덩어리가 아주 많다
        result = self.feed([noise] * 4)
        self.assertEqual(result["pots"][0]["count"], 0)

    def test_old_photos_build_the_count_silently(self):
        result = self.feed([dict(left=[(60, 100, 12)])] * 3, live_after=FUTURE)
        self.assertEqual(result["pots"][0]["count"], 1)
        self.assertFalse(result["events"][0]["live"])
        self.assertFalse((self.out / "sprout_count_pot1.jpg").exists())

    def test_live_event_saves_a_marked_picture(self):
        result = self.feed([dict(left=[(60, 100, 12)])] * 3)
        self.assertTrue(result["events"][0]["live"])
        self.assertTrue((self.out / "sprout_count_pot1.jpg").is_file())

    def test_photos_are_not_counted_twice(self):
        self.feed([dict(left=[(60, 100, 12)])] * 3)
        again = self.run_count()
        self.assertEqual(again["events"], [])
        self.assertEqual(again["pots"][0]["count"], 1)

    def test_changed_area_starts_over(self):
        self.feed([dict(left=[(60, 100, 12)])] * 3)
        other = sprout_count.run(self.photos, self.state, "0.0,0.0,0.4,1.0;0.5,0.0,0.5,1.0", "20261213", PAST, self.out)
        self.assertEqual(other["pots"][0]["count"], 1)       # 처음부터 다시 훑어 같은 숫자를 만든다
        self.assertEqual(other["processed"], sorted(p.name for p in self.photos.iterdir())[-1])


class AnnounceTest(unittest.TestCase):
    def test_one_message_per_pot_with_the_new_count(self):
        sent = []
        result = {"events": [
            {"pot": 2, "site": 3, "count": 3, "name": "20261222-081500.jpg", "live": True},
            {"pot": 1, "site": 2, "count": 2, "name": "20261222-081500.jpg", "live": True},
            {"pot": 1, "site": 1, "count": 1, "name": "20261216-190000.jpg", "live": False}]}
        gateway.announce_new_sprouts(result, send=lambda kind, msg, photo=None: sent.append((kind, msg, photo)))
        self.assertEqual([k for k, _, _ in sent], ["sprout_new", "sprout_new"])
        self.assertIn("왼쪽 화분", sent[0][1])
        self.assertIn("2곳", sent[0][1])
        self.assertIn("3곳", sent[1][1])
        self.assertIn("08:15", sent[0][1])
        self.assertTrue(str(sent[0][2]).endswith("sprout_count_pot1.jpg"))

    def test_nothing_is_sent_for_silent_events(self):
        sent = []
        gateway.announce_new_sprouts({"events": [{"pot": 1, "site": 1, "count": 1, "name": "20261216-190000.jpg", "live": False}]},
                                     send=lambda *a, **k: sent.append(a))
        self.assertEqual(sent, [])

    def test_run_gives_the_live_window_to_the_script(self):
        seen = []
        gateway.sprout_count_run(now=100000.0, run=lambda live_after: seen.append(live_after) or json.dumps({"events": []}))
        self.assertEqual(seen, [100000.0 - gateway.SPROUT_COUNT_LIVE_HOURS * 3600])

    def test_a_script_failure_is_an_error_result(self):
        self.assertIn("error", gateway.sprout_count_run(now=1.0, run=lambda live_after: (_ for _ in ()).throw(RuntimeError("x"))))


if __name__ == "__main__":
    unittest.main()
