"""화재 의심 때의 조명 차단·잠금, 알림 재전송, 감시 중단 알림, 시험·해제 API 시험.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import fire  # noqa: E402
import gateway  # noqa: E402
import light  # noqa: E402
from test_light import Fake  # noqa: E402


class LockFake(Fake):
    def __init__(self, directory, **kwargs):
        super().__init__(**kwargs)
        self.directory = Path(directory)

    def controller(self, directory=None, configured=True):
        return light.LightController(self.directory / "light.json", self.runner, self.notify, configured,
                                     now=lambda: self.dt, clock=lambda: self.mono, lock_path=self.directory / "fire_lock.json")


def enabled_schedule():
    return {"enabled": True, "rules": [{"days": light.ALL_DAYS, "on": "06:00", "off": "22:00"}]}


class LightLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = LockFake(self.tmp.name, hhmm="12:00", plug_on=True)

    def test_lock_turns_the_plug_off_and_tells_once(self):
        c = self.fake.controller()
        self.assertTrue(c.lock_out("카메라에 불꽃이 보임"))
        self.assertFalse(self.fake.on)
        self.assertEqual([a[0] for a in self.fake.alerts], ["fire_cutoff"])
        self.assertTrue(self.fake.alerts[0][2])                     # 텔레그램으로
        self.assertIn("카메라에 불꽃이 보임", self.fake.alerts[0][1])
        self.assertEqual(c.snapshot()["locked"]["reason"], "카메라에 불꽃이 보임")
        c.tick()
        c.tick()
        self.assertEqual(len(self.fake.alerts), 1)
        self.assertFalse(c.lock_out("또"))                          # 이미 잠겼으면 그대로

    def test_schedule_cannot_turn_it_on_while_locked(self):
        c = self.fake.controller()
        c.set_schedule(enabled_schedule())
        self.assertTrue(self.fake.on)                               # 낮이라 예약대로 켜짐
        c.lock_out("x")
        self.assertFalse(self.fake.on)
        self.fake.calls.clear()
        self.fake.set_time("23:00")
        c.tick()
        self.fake.set_time("06:00", day=30)                         # 다음 날 아침 켜는 시각
        for _ in range(5):
            self.fake.mono += 400
            c.tick()
        self.assertNotIn("on", self.fake.calls)
        self.assertFalse(self.fake.on)

    def test_manual_on_is_refused_but_off_is_allowed(self):
        c = self.fake.controller()
        c.lock_out("x")
        with self.assertRaisesRegex(ValueError, "화재"):
            c.switch(True)
        self.assertFalse(self.fake.on)
        c.switch(False)

    def test_someone_turning_it_on_is_undone_within_five_minutes(self):
        c = self.fake.controller()
        c.lock_out("x")
        self.fake.on = True                                         # Tapo 앱으로 켬
        self.fake.mono += 100
        c.tick()
        self.assertTrue(self.fake.on)                               # 5분 전이라 아직
        self.fake.mono += 250
        c.tick()
        self.assertFalse(self.fake.on)

    def test_failure_retries_every_ten_seconds_then_asks_to_unplug_then_reports_the_cut_once_it_works(self):
        c = self.fake.controller()
        self.fake.broken = True
        c.lock_out("x")
        attempts = len(self.fake.calls)
        self.fake.mono += 5
        c.tick()
        self.assertEqual(len(self.fake.calls), attempts)            # 10초 전엔 다시 안 보낸다
        for _ in range(8):
            self.fake.mono += 10
            c.tick()
        self.assertGreater(len(self.fake.calls), attempts + 4)
        self.assertEqual([a[0] for a in self.fake.alerts if a[0].startswith("fire_cutoff")], ["fire_cutoff_fail"])
        self.assertIn("직접 플러그를 뽑아", self.fake.alerts[-1][1])
        self.fake.broken = False
        self.fake.mono += 10
        c.tick()
        self.assertFalse(self.fake.on)
        self.assertEqual([a[0] for a in self.fake.alerts if a[0].startswith("fire_cutoff")], ["fire_cutoff_fail", "fire_cutoff"])

    def test_lock_survives_a_restart_without_telling_again(self):
        c = self.fake.controller()
        c.lock_out("불꽃")
        again = self.fake.controller()
        self.assertEqual(again.snapshot()["locked"]["reason"], "불꽃")
        self.fake.mono += 1000
        again.tick()
        self.assertEqual([a[0] for a in self.fake.alerts], ["fire_cutoff"])

    def test_unlock_resumes_the_schedule(self):
        c = self.fake.controller()
        c.set_schedule(enabled_schedule())
        c.lock_out("x")
        self.assertFalse(self.fake.on)
        self.assertTrue(c.unlock())
        self.assertIsNone(c.snapshot()["locked"])
        self.assertTrue(self.fake.on)                               # 낮이라 예약대로 다시 켜진다
        self.assertIn("fire_unlock", [a[0] for a in self.fake.alerts])
        self.assertFalse((Path(self.tmp.name) / "fire_lock.json").exists())
        self.assertFalse(c.unlock())

    def test_not_configured_stays_locked_without_commands(self):
        c = self.fake.controller(configured=False)
        c.lock_out("x")
        self.assertEqual(self.fake.calls, [])
        self.assertIsNotNone(c.snapshot()["locked"])


class GuardGatewayTest(unittest.TestCase):
    def setUp(self):
        self.calls = []

        class Light:
            def __init__(inner):
                inner.reasons = []

            def lock_out(inner, reason):
                self.calls.append(("lock", reason))
                inner.reasons.append(reason)
                return True

            def snapshot(inner):
                return {"locked": {"reason": "x", "at": "2026-12-15 16:00:00"} if inner.reasons else None}

        self.light = Light()
        patches = [mock.patch.object(gateway, "LIGHT", self.light), mock.patch.object(gateway, "FIRE_CUTOFF", True),
                   mock.patch.object(gateway, "notify", lambda kind, message, telegram=True, photo=None: self.calls.append(("notify", kind)))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_fire_smoke_and_heat_alerts_alert_first_then_cut_the_light(self):
        for kind in ("fire", "smoke", "fire_heat"):
            self.calls.clear()
            gateway.fire_notify(kind, "m")
            self.assertEqual([c[0] for c in self.calls], ["notify", "lock"], kind)
            self.assertEqual(self.calls[0][1], kind)

    def test_other_fire_messages_do_not_cut_the_light(self):
        for kind in ("fire_clear", "smoke_clear", "fire_heat_clear", "fire_blind", "fire_blind_clear", "fire_test"):
            gateway.fire_notify(kind, "m")
        self.assertEqual([c for c in self.calls if c[0] == "lock"], [])

    def test_cutoff_can_be_switched_off(self):
        with mock.patch.object(gateway, "FIRE_CUTOFF", False):
            gateway.fire_notify("fire", "m")
        self.assertEqual([c[0] for c in self.calls], ["notify"])

    def test_a_failing_plug_does_not_stop_the_alert(self):
        self.light.lock_out = mock.Mock(side_effect=RuntimeError("x"))
        gateway.fire_notify("fire", "m")
        self.assertEqual(self.calls, [("notify", "fire")])

    def test_status_shows_the_lock_and_cutoff_setting(self):
        self.light.lock_out("불꽃")
        with mock.patch.object(gateway, "HEAT", None), mock.patch.object(gateway, "FIRES", []):
            status = gateway.fire_status()
        self.assertEqual(status["lock"]["reason"], "x")
        self.assertTrue(status["cutoff_enabled"])

    def test_unlock_and_test_endpoints(self):
        handler = gateway.Handler
        self.light.unlock = lambda: True
        with mock.patch.object(gateway, "HEAT", None), mock.patch.object(gateway, "FIRES", []):
            with self.assertRaises(ValueError):
                handler.post_fire_unlock(None, {})
            self.assertTrue(handler.post_fire_unlock(None, {"confirm": True})["unlocked"])
            with mock.patch.object(gateway, "FIRE_TEST_AT", None):
                with self.assertRaises(ValueError):
                    handler.post_fire_test(None, {"confirm": False})
                self.assertTrue(handler.post_fire_test(None, {"confirm": True})["ok"])
                with self.assertRaisesRegex(ValueError, "30초"):
                    handler.post_fire_test(None, {"confirm": True})
        notified = [c[1] for c in self.calls if c[0] == "notify"]
        self.assertEqual(notified, ["fire_test"])                  # 시험은 조명을 건드리지 않는다
        self.assertEqual([c for c in self.calls if c[0] == "lock"], [])


class NotifyRetryTest(unittest.TestCase):
    def setUp(self):
        patches = [mock.patch.object(gateway, "TG_TOKEN", "t"), mock.patch.object(gateway, "TG_CHAT", "c"),
                   mock.patch.object(gateway, "store_event"), mock.patch.object(gateway.stop_event, "wait", lambda seconds=None: False)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_fire_alerts_are_retried_until_they_get_through(self):
        with mock.patch.object(gateway, "telegram_text", side_effect=[False, False, True]) as text:
            gateway.notify("fire", "불")
        self.assertEqual(text.call_count, 3)

    def test_the_photo_is_retried_too_and_text_is_the_fallback(self):
        with mock.patch.object(gateway, "telegram_photo", side_effect=[False, True]) as photo, \
                mock.patch.object(gateway, "telegram_text", return_value=False) as text:
            gateway.notify("smoke", "연기", photo=Path("x.jpg"))
        self.assertEqual((photo.call_count, text.call_count), (2, 1))

    def test_gives_up_after_four_tries(self):
        with mock.patch.object(gateway, "telegram_text", return_value=False) as text:
            gateway.notify("fire_heat", "열")
        self.assertEqual(text.call_count, gateway.URGENT_TRIES)

    def test_ordinary_alerts_are_sent_once(self):
        with mock.patch.object(gateway, "telegram_text", return_value=False) as text:
            gateway.notify("water", "물")
        self.assertEqual(text.call_count, 1)


class BlindWatchTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.now = 1_000_000.0
        self.sent = []
        self.result = {"ok": True, "flame": False, "smoke": False, "light_changed": False, "luma": 50, "haze": {"evaluated": False}, "blobs": []}
        self.watch = fire.FireWatch(self.dir, lambda f, b: self.result, lambda *a: True,
                                    lambda kind, message, photo=None: self.sent.append((kind, message)), "아이폰 카메라",
                                    clock=lambda: self.now)
        self.frame = self.dir / "f.jpg"
        self.frame.write_bytes(b"\xff\xd8x")

    def test_long_outage_is_reported_once_and_recovery_too(self):
        self.watch.missed("카메라 사진을 받지 못해요")
        self.now += fire.BLIND_SECONDS - 10
        self.watch.missed("카메라 사진을 받지 못해요")
        self.assertEqual(self.sent, [])
        self.now += 20
        self.watch.missed("카메라 사진을 받지 못해요")
        self.watch.missed("카메라 사진을 받지 못해요")
        self.assertEqual([s[0] for s in self.sent], ["fire_blind"])
        self.assertIn("불꽃도 연기도 못 보니", self.sent[0][1])
        self.assertTrue(self.watch.status()["blind"])
        self.now += 20
        self.watch.check([self.frame, self.frame])
        self.assertEqual([s[0] for s in self.sent], ["fire_blind", "fire_blind_clear"])
        self.assertFalse(self.watch.status()["blind"])

    def test_a_good_check_resets_the_clock(self):
        self.now += fire.BLIND_SECONDS - 100
        self.watch.check([self.frame, self.frame])
        self.now += fire.BLIND_SECONDS - 100
        self.watch.missed("x")
        self.assertEqual(self.sent, [])

    def test_analysis_that_keeps_failing_counts_as_blind(self):
        self.result = {"ok": False, "error": "사진 분석 시간이 지났어요"}
        for _ in range(70):
            self.now += 20
            self.watch.check([self.frame, self.frame])
        self.assertEqual([s[0] for s in self.sent], ["fire_blind"])
        self.assertIn("사진 분석 시간이 지났어요", self.sent[0][1])


if __name__ == "__main__":
    unittest.main()
