"""화분 영점 저장과 맞춘 사진 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests
Pillow가 없는 파이썬에서는 사진을 자르는 시험만 건너뛴다 (Pillow가 있는 파이썬으로도 한 번 돌려 보세요)."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import gateway  # noqa: E402
import pot_zero  # noqa: E402
from pot_zero import KST, AlignedFrames, PotZero  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None

NOW = datetime(2026, 12, 7, 20, 30, tzinfo=KST)
CROP_SCRIPT = str(HERE.parent / "pot_crop.py")


def at(text):
    return pot_zero.parse_when(text)


class ParseTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(at("2026-12-07 20:23"), datetime(2026, 12, 7, 20, 23, tzinfo=KST))
        self.assertEqual(at("20261207-202300"), datetime(2026, 12, 7, 20, 23, tzinfo=KST))
        self.assertEqual(at("2026-12-07T20:23:10+09:00"), datetime(2026, 12, 7, 20, 23, 10, tzinfo=KST))
        self.assertEqual(at("2026-12-07T11:23:00Z"), datetime(2026, 12, 7, 20, 23, tzinfo=KST))   # 다른 시간대는 한국시간으로

    def test_rejects(self):
        for bad in ("어제", "", None, 5, True, "2026-13-40 99:00"):
            with self.assertRaises(ValueError):
                at(bad)

    def test_frame_time(self):
        self.assertEqual(pot_zero.frame_time("20261207-201500.jpg"), datetime(2026, 12, 7, 20, 15, tzinfo=KST))
        for bad in ("../20261207-201500.jpg", "20261207-201500.png", "x.jpg", "20261399-999999.jpg", None):
            self.assertIsNone(pot_zero.frame_time(bad))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "state" / "pot_zero.json"
        self.clock = [NOW]
        self.zero = PotZero(self.path, now=lambda: self.clock[0])

    def test_empty_is_reference_position(self):
        status = self.zero.status()
        self.assertEqual((status["dx"], status["dy"], status["saved"], status["history"]), (0, 0, False, []))
        self.assertEqual(self.zero.offset_for_frame("20261201-120000.jpg"), (0, 0))
        self.assertFalse(self.path.exists())

    def test_set_and_persist(self):
        result = self.zero.set(20, 44)
        self.assertTrue(result["changed"])
        self.assertEqual((result["dx"], result["dy"], result["saved"]), (20, 44, True))
        self.assertEqual(result["set_at"], "2026-12-07T20:30:00+09:00")
        self.assertEqual(result["ref"], "20261130-070000.jpg")
        again = PotZero(self.path, now=lambda: NOW)                 # 서비스를 다시 켠 것처럼
        self.assertEqual((again.status()["dx"], again.status()["dy"]), (20, 44))
        self.assertFalse(list(self.path.parent.glob("*.tmp")))
        self.assertEqual(set(json.loads(self.path.read_text(encoding="utf-8"))), {"history"})

    def test_rounds_and_validates(self):
        self.assertEqual(self.zero.set(19.6, -3.4)["dx"], 20)
        for dx, dy in ((True, 0), ("5", 0), (None, 0), (float("nan"), 0), (float("inf"), 0), (0, 301), (-301, 0), ([1], 0)):
            with self.assertRaises(ValueError, msg=(dx, dy)):
                self.zero.set(dx, dy)
        with self.assertRaises(ValueError):
            self.zero.set(0, 0, ref="../../etc/passwd")
        with self.assertRaises(ValueError):
            self.zero.set(0, 0, effective_from="2026-12-08 12:00")           # 미래
        self.assertEqual(len(self.zero.status()["history"]), 1)            # 막힌 요청은 기록을 남기지 않는다

    def test_history_picks_zero_in_effect(self):
        self.zero.set(0, 28, effective_from="2026-11-30 08:00")
        self.zero.set(20, 48, effective_from="2026-11-30 17:00")
        self.zero.set(-12, 20, effective_from="2026-12-07 20:20")           # 화분을 옮긴 뒤
        pick = self.zero.offset_for_frame
        self.assertEqual(pick("20261130-070000.jpg"), (0, 0))               # 첫 줄보다 앞 = 기준 위치
        self.assertEqual(pick("20261130-080000.jpg"), (0, 28))
        self.assertEqual(pick("20261130-163000.jpg"), (0, 28))
        self.assertEqual(pick("20261130-170000.jpg"), (20, 48))
        self.assertEqual(pick("20261207-200000.jpg"), (20, 48))
        self.assertEqual(pick("20261207-203000.jpg"), (-12, 20))
        self.assertEqual([row["effective_from"][:16] for row in self.zero.status()["history"]],
                         ["2026-11-30T08:00", "2026-11-30T17:00", "2026-12-07T20:20"])

    def test_backdated_insert_keeps_order_and_overwrites_same_time(self):
        self.zero.set(5, 5)
        self.zero.set(1, 2, effective_from="2026-12-01 00:00")
        self.zero.set(3, 4, effective_from="2026-12-01 00:00")              # 같은 시각이면 덮어쓴다
        rows = self.zero.status()["history"]
        self.assertEqual([(r["dx"], r["dy"]) for r in rows], [(3, 4), (5, 5)])
        self.assertEqual(self.zero.offset_for_frame("20261203-000000.jpg"), (3, 4))

    def test_same_value_adds_no_row(self):
        self.zero.set(20, 44)
        self.clock[0] = NOW + timedelta(hours=1)
        result = self.zero.set(20, 44)
        self.assertFalse(result["changed"])
        self.assertEqual(len(result["history"]), 1)
        self.assertEqual(result["set_at"], "2026-12-07T20:30:00+09:00")     # 처음 잡은 시각이 그대로
        self.assertTrue(self.zero.set(20, 48)["changed"])

    def test_pending_future_row_is_reported_not_applied(self):
        self.zero.set(8, 8, effective_from="2026-12-07 20:32")              # 5분 안의 미래는 시계 오차로 본다
        status = self.zero.status()
        self.assertEqual((status["dx"], status["dy"], status["saved"]), (0, 0, False))
        self.assertEqual(status["pending_from"], "2026-12-07T20:32:00+09:00")

    def test_status_at(self):
        self.zero.set(20, 44, effective_from="2026-12-01 00:00")
        self.assertEqual(self.zero.status("20261130-120000.jpg")["at"]["dx"], 0)
        self.assertEqual(self.zero.status("20261202-120000.jpg")["at"]["dx"], 20)
        with self.assertRaises(ValueError):
            self.zero.status("언젠가")

    def test_corrupt_file_and_bad_rows_are_ignored(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{ not json", encoding="utf-8")
        self.assertEqual(self.zero.status()["history"], [])
        self.path.write_text(json.dumps({"history": [
            {"dx": 1, "dy": 2, "set_at": "2026-12-01T00:00:00+09:00", "effective_from": "2026-12-01T00:00:00+09:00"},
            {"dx": "x", "dy": 2, "set_at": "?", "effective_from": "?"},
            {"dx": 9999, "dy": 0, "set_at": "2026-12-01T00:00:00+09:00", "effective_from": "2026-12-02T00:00:00+09:00"},
            "junk"]}), encoding="utf-8")
        self.assertEqual([(r["dx"], r["dy"]) for r in self.zero.status()["history"]], [(1, 2)])
        self.assertTrue(self.zero.set(7, 7)["changed"])                       # 깨진 파일 뒤에도 다시 쓸 수 있다

    def test_history_is_capped(self):
        with mock.patch.object(pot_zero, "MAX_HISTORY", 3):
            for n in range(5):
                self.zero.set(n, 0, effective_from="2026-12-01 0{}:00".format(n))
        self.assertEqual([r["dx"] for r in self.zero.status()["history"]], [2, 3, 4])


class CropBoxTest(unittest.TestCase):
    def test_box_follows_zero(self):
        self.assertEqual(pot_zero.crop_box(0, 0), (220, 1390, 880, 1810))
        self.assertEqual(pot_zero.crop_box(20, 44), (240, 1434, 900, 1854))
        self.assertEqual(pot_zero.crop_box(-80, 30), (140, 1420, 800, 1840))

    def test_box_size_is_constant_so_every_aligned_frame_matches(self):
        for dx, dy in ((0, 0), (20, 44), (-300, 300)):
            left, top, right, bottom = pot_zero.crop_box(dx, dy)
            self.assertEqual((right - left, bottom - top), (660, 420))

    def test_box_scales_with_photo_size(self):
        self.assertEqual(pot_zero.crop_box(20, 44, (540, 960)), (120, 717, 450, 927))


@unittest.skipIf(Image is None, "Pillow가 없어 사진 자르기는 건너뜀")
class CropTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def frame(self, name, dx, dy, size=(1080, 1920)):
        """화분 벽 자리(POT_BOX+영점)에 빨간 사각형이 있는 사진. 영점대로 맞추면 사각형이 늘 같은 자리에 와야 한다."""
        image = Image.new("RGB", size, (40, 60, 40))
        sx, sy = size[0] / 1080, size[1] / 1920
        x, y, w, h = pot_zero.POT_BOX
        ImageDraw.Draw(image).rectangle(((x + dx) * sx, (y + dy) * sy, (x + dx + w) * sx - 1, (y + dy + h) * sy - 1), fill=(200, 30, 30))
        path = self.dir / name
        image.save(path, "JPEG", quality=95)
        return path

    def run_crop(self, src, dx, dy):
        dst = self.dir / "out_{}_{}.jpg".format(dx, dy)
        crop = pot_zero.crop_runner(sys.executable, CROP_SCRIPT)
        self.assertTrue(crop(src, dst, pot_zero.crop_box(dx, dy)))
        return Image.open(dst).convert("RGB")

    def red_box(self, image):
        red = image.split()[0].point(lambda v: 255 if v > 150 else 0)     # 빨강 채널이 밝은 곳
        return red.getbbox()

    def test_pot_lands_in_same_place_before_and_after_a_move(self):
        before = self.run_crop(self.frame("a.jpg", 20, 44), 20, 44)
        after = self.run_crop(self.frame("b.jpg", -60, 74), -60, 74)       # 화분을 옮기고 영점도 새로 잡은 뒤
        self.assertEqual(before.size, (660, 420))
        self.assertEqual(after.size, (660, 420))
        box = self.red_box(before)
        self.assertEqual(box, self.red_box(after))
        self.assertEqual(box, (pot_zero.MARGIN, pot_zero.MARGIN, pot_zero.MARGIN + 540, pot_zero.MARGIN + 300))

    def test_stale_zero_leaves_pot_displaced(self):
        image = self.run_crop(self.frame("c.jpg", -60, 74), 20, 44)        # 옮겼는데 영점을 안 바꾸면 그대로 어긋난다
        self.assertNotEqual(self.red_box(image)[:2], (pot_zero.MARGIN, pot_zero.MARGIN))

    def test_window_outside_photo_is_black_not_shifted(self):
        image = self.run_crop(self.frame("d.jpg", 0, 0), 0, 300)           # 아래로 300px: 창이 사진 아래로 나간다
        self.assertEqual(image.size, (660, 420))
        self.assertLess(sum(image.getpixel((330, 415))), 30)                # 맨 아래는 검정

    def test_works_on_a_smaller_photo(self):
        image = self.run_crop(self.frame("e.jpg", 20, 44, (540, 960)), 20, 44)
        self.assertEqual(image.size, (330, 210))

    def test_original_untouched_and_bad_args_fail(self):
        src = self.frame("f.jpg", 0, 0)
        raw = src.read_bytes()
        self.run_crop(src, 0, 0)
        self.assertEqual(src.read_bytes(), raw)
        crop = pot_zero.crop_runner(sys.executable, CROP_SCRIPT)
        self.assertFalse(crop(self.dir / "missing.jpg", self.dir / "x.jpg", (0, 0, 10, 10)))
        self.assertFalse(crop(src, self.dir / "y.jpg", (10, 10, 10, 10)))
        self.assertFalse(list(self.dir.glob("*.tmp.jpg")))


class AlignedCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.zero = PotZero(self.dir / "pot_zero.json", now=lambda: NOW)
        self.calls = []

        def fake_crop(src, dst, box):
            self.calls.append((src.name, box))
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(b"\xff\xd8fake" + bytes(1000))
            return True

        self.aligned = AlignedFrames(self.zero, self.dir / "aligned", fake_crop)
        self.src = self.dir / "20261207-201500.jpg"
        self.src.write_bytes(b"\xff\xd8" + bytes(2000))

    def test_cached_until_the_zero_in_effect_changes(self):
        self.zero.set(20, 44, effective_from="2026-12-07 20:00")
        self.aligned.frame(self.src)
        self.aligned.frame(self.src)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1], pot_zero.crop_box(20, 44))
        self.zero.set(8, 8, effective_from="2026-12-07 20:10")             # 그 사진 시각에 적용될 영점이 바뀜
        self.aligned.frame(self.src)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[1][1], pot_zero.crop_box(8, 8))

    def test_failed_crop_returns_none_and_leaves_no_cache(self):
        aligned = AlignedFrames(self.zero, self.dir / "aligned2", lambda *args: False)
        self.assertIsNone(aligned.frame(self.src))
        self.assertFalse((self.dir / "aligned2").exists() and list((self.dir / "aligned2").iterdir()))


class HttpTest(unittest.TestCase):
    """게이트웨이 주소: GET/POST /api/pot-zero, /api/timelapse/aligned/<이름>."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "timelapse").mkdir()
        self.src = self.dir / "timelapse" / "20261207-201500.jpg"
        self.src.write_bytes(b"\xff\xd8" + bytes(2000))
        self.zero = PotZero(self.dir / "pot_zero.json", now=lambda: NOW)
        self.saver = gateway.Saver(self.dir / "timelapse", 15)
        self.crops = []

        def fake_crop(src, dst, box):
            self.crops.append(box)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(b"\xff\xd8crop" + bytes(1000))
            return True

        self.aligned = AlignedFrames(self.zero, self.dir / "aligned", fake_crop)
        for name, value in (("POTZERO", self.zero), ("ALIGNED", self.aligned), ("TIMELAPSE", self.saver)):
            patcher = mock.patch.object(gateway, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:{}".format(self.server.server_address[1])

    def call(self, path, body=None, content_type="application/json"):
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))
        request = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": content_type} if data is not None else {})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def test_get_empty_then_post_then_get(self):
        status, _, body = self.call("/api/pot-zero")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["saved"])
        status, _, body = self.call("/api/pot-zero", {"dx": 20, "dy": 44})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["changed"])
        status, _, body = self.call("/api/pot-zero?at=20261207-201500.jpg")
        data = json.loads(body)
        self.assertEqual((data["dx"], data["dy"], data["saved"], data["at"]["dx"]), (20, 44, True, 0))   # 영점이 20:30에 생겨 20:15 사진은 아직 0

    def test_post_with_backdate(self):
        self.call("/api/pot-zero", {"dx": 20, "dy": 44, "effective_from": "2026-12-07 20:00"})
        status, _, body = self.call("/api/pot-zero?at=20261207-201500.jpg")
        self.assertEqual(json.loads(body)["at"]["dx"], 20)

    def test_post_rejects_bad_input(self):
        for body in ({"dx": "a", "dy": 1}, {"dx": 1}, {"dx": 9999, "dy": 0}, {"dx": 1, "dy": 1, "effective_from": "내일"}, [1, 2]):
            status, _, answer = self.call("/api/pot-zero", body)
            self.assertEqual(status, 400, body)
            self.assertIn("error", json.loads(answer))
        self.assertEqual(self.call("/api/pot-zero", {"dx": 1, "dy": 1}, content_type="text/plain")[0], 415)
        self.assertFalse(json.loads(self.call("/api/pot-zero")[2])["saved"])

    def test_aligned_frame(self):
        self.call("/api/pot-zero", {"dx": 20, "dy": 44, "effective_from": "2026-12-01 00:00"})
        status, headers, body = self.call("/api/timelapse/aligned/20261207-201500.jpg")
        self.assertEqual((status, headers["Content-Type"]), (200, "image/jpeg"))
        self.assertEqual(body[:2], b"\xff\xd8")
        self.assertEqual(self.crops, [pot_zero.crop_box(20, 44)])

    def test_aligned_rejects_unknown_and_traversal(self):
        for name in ("20261207-999999.jpg", "..%2F..%2Fetc%2Fpasswd", "..%2Ftimelapse%2F20261207-201500.jpg", "x.jpg"):
            self.assertEqual(self.call("/api/timelapse/aligned/" + name)[0], 404, name)
        self.assertEqual(self.crops, [])

    def test_existing_timelapse_file_route_unchanged(self):
        status, headers, body = self.call("/api/timelapse/file/20261207-201500.jpg")
        self.assertEqual((status, body), (200, self.src.read_bytes()))


if __name__ == "__main__":
    unittest.main()
