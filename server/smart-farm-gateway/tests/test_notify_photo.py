"""텔레그램 알림에 사진 붙이기 시험. 실제로 보내지 않는다 (urlopen을 바꿔 끼운다).
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gateway  # noqa: E402

JPEG = b"\xff\xd8" + b"\x00" * 2000 + b"\xff\xd9"


class FakeTelegram:
    """urlopen 대신 요청을 모아 두고, 정해 둔 대로 답한다."""

    def __init__(self, photo_ok=True, photo_raises=False):
        self.requests = []
        self.photo_ok = photo_ok
        self.photo_raises = photo_raises

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if request.full_url.endswith("/sendPhoto"):
            if self.photo_raises:
                raise OSError("network down")
            return io.BytesIO(json.dumps({"ok": self.photo_ok}).encode())
        return io.BytesIO(b'{"ok": true}')

    def methods(self):
        return [r.full_url.rsplit("/", 1)[1] for r in self.requests]


class NotifyPhotoTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.tmp = Path(tempfile.mkdtemp())
        self.photo = self.tmp / "found.jpg"
        self.photo.write_bytes(JPEG)
        patches = [mock.patch.object(gateway, "TG_TOKEN", "TOKEN"),
                   mock.patch.object(gateway, "TG_CHAT", "CHAT"),
                   mock.patch.object(gateway, "store_event", lambda ts, kind, msg: self.events.append((kind, msg)))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def send(self, fake, *args, **kwargs):
        with mock.patch.object(gateway.urllib.request, "urlopen", fake):
            gateway.notify(*args, **kwargs)

    def test_photo_is_sent_with_caption(self):
        fake = FakeTelegram()
        self.send(fake, "sprout", "싹이 난 것 같아요", photo=self.photo)
        self.assertEqual(fake.methods(), ["sendPhoto"])
        request = fake.requests[0]
        self.assertTrue(request.get_header("Content-type").startswith("multipart/form-data; boundary="))
        body = request.data
        self.assertIn(JPEG, body)
        self.assertIn("[Hero's SmartFarm] 싹이 난 것 같아요".encode(), body)
        self.assertIn(b'name="chat_id"\r\n\r\nCHAT\r\n', body)
        self.assertEqual(self.events, [("sprout", "싹이 난 것 같아요")])

    def test_long_caption_is_cut(self):
        fake = FakeTelegram()
        self.send(fake, "sprout", "가" * 3000, photo=self.photo)
        body = fake.requests[0].data.decode("utf-8", "ignore")
        caption = body.split('name="caption"\r\n\r\n', 1)[1].split("\r\n", 1)[0]
        self.assertEqual(len(caption), gateway.TG_CAPTION_MAX)

    def test_falls_back_to_text(self):
        cases = {
            "missing": (self.tmp / "none.jpg", FakeTelegram()),
            "not jpeg": (self.tmp / "bad.jpg", FakeTelegram()),
            "upload error": (self.photo, FakeTelegram(photo_raises=True)),
            "telegram says no": (self.photo, FakeTelegram(photo_ok=False)),
        }
        (self.tmp / "bad.jpg").write_bytes(b"not a picture" * 200)
        for name, (photo, fake) in cases.items():
            with self.subTest(name):
                self.send(fake, "camera", "카메라가 움직였어요", photo=photo)
                self.assertEqual(fake.methods()[-1], "sendMessage")
                self.assertEqual(fake.methods().count("sendMessage"), 1)
                self.assertIn("text=", fake.requests[-1].data.decode())

    def test_no_photo_sends_text_only(self):
        fake = FakeTelegram()
        self.send(fake, "soil", "흙이 말랐어요")
        self.assertEqual(fake.methods(), ["sendMessage"])

    def test_no_token_sends_nothing_but_records(self):
        fake = FakeTelegram()
        with mock.patch.object(gateway, "TG_TOKEN", ""):
            self.send(fake, "sprout", "싹", photo=self.photo)
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.events, [("sprout", "싹")])

    def test_telegram_off_sends_nothing(self):
        fake = FakeTelegram()
        self.send(fake, "sprout", "싹", telegram=False, photo=self.photo)
        self.assertEqual(fake.requests, [])


class AlertWiringTest(unittest.TestCase):
    """감시기가 알릴 때의 사진 경로를 그 순간에 읽는지 본다."""

    def setUp(self):
        self.calls = []
        p = mock.patch.object(gateway, "notify",
                              lambda kind, message, telegram=True, photo=None: self.calls.append((kind, message, photo)))
        p.start()
        self.addCleanup(p.stop)

    def test_photo_alert_reads_path_at_alert_time(self):
        where = {"path": "old.jpg"}
        send = gateway.photo_alert(lambda: where["path"])
        where["path"] = "new.jpg"
        send("sprout", "싹")
        self.assertEqual(self.calls, [("sprout", "싹", "new.jpg")])

    def test_camera_alert_attaches_last_photo(self):
        gateway.camera_alert(lambda: "last.jpg")("카메라 위치가 바뀌었어요")
        self.assertEqual(self.calls, [("camera", "카메라 위치가 바뀌었어요", "last.jpg")])

    def test_camera_alert_without_photo(self):
        gateway.camera_alert()("카메라 위치가 바뀌었어요")
        self.assertEqual(self.calls, [("camera", "카메라 위치가 바뀌었어요", None)])


if __name__ == "__main__":
    unittest.main()
