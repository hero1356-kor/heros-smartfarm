"""마른 흙, 토양 센서 이상, 급수 상한 알림 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gateway  # noqa: E402

AUTO = {"mode": "dry_run", "dry_below_pct": 35}


def reading(pct, ok=True, simulated=False):
    return {"soil_pct": pct, "soil_ok": ok, "soil_simulated": simulated}


class SoilAlertTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        patches = [mock.patch.object(gateway, "notify", lambda kind, message, telegram=True: self.sent.append((kind, message, telegram))),
                   mock.patch.object(gateway, "SOIL_ALERT_PCT", None),
                   mock.patch.object(gateway, "DEBOUNCE", 2)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.monitor = gateway.Monitor()

    def feed(self, *values, auto=AUTO, **kwargs):
        for value in values:
            self.monitor.check_soil(reading(value, **kwargs), auto)

    def test_alerts_once_after_two_dry_readings(self):
        self.feed(30)
        self.assertEqual(self.sent, [])
        self.feed(30, 28, 20, 10)
        self.assertEqual(len(self.sent), 1)
        kind, message, telegram = self.sent[0]
        self.assertEqual((kind, telegram), ("soil", True))
        self.assertIn("바질 1 흙이 말랐어요", message)
        self.assertIn("직접 물을 주세요", message)

    def test_recovers_only_above_margin(self):
        self.feed(30, 30)
        self.feed(36, 39, 38, 39)          # 기준 35, 여유 5: 40 아래는 아직 마름
        self.assertEqual(len(self.sent), 1)
        self.feed(60, 60)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("바질 1 흙이 다시 촉촉", self.sent[1][1])

    def test_one_spike_is_ignored(self):
        self.feed(80, 20, 80, 20, 80)
        self.assertEqual(self.sent, [])

    def test_moist_soil_is_silent(self):
        self.feed(100, 90, 36, 35, 35)
        self.assertEqual(self.sent, [])

    def test_bad_sensor_or_pump_mode_is_silent(self):
        self.feed(0, 0, 0, ok=False)
        self.feed(0, 0, 0, simulated=True)
        self.feed(0, 0, 0, auto={"mode": "on", "dry_below_pct": 35})
        self.feed(None, None, None)
        self.feed(0, 0, auto={})
        self.assertEqual(self.sent, [])

    def test_own_threshold(self):
        with mock.patch.object(gateway, "SOIL_ALERT_PCT", 50):
            self.feed(45, 45)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("기준 50%", self.sent[0][1])


def board(code="moist", soil_ok=True, mode="on", day="2026-11-30", simulated=False):
    """보드 /api/data 한 번 분량."""
    return {"time": day + " 10:00:00", "water_low": False, "climate_ok": True,
            "soil_raw": 1800 if soil_ok else 3500, "soil_pct": 45 if soil_ok else None,
            "soil_ok": soil_ok, "soil_simulated": simulated,
            "auto": {"mode": mode, "code": code, "daily_ml": 12, "daily_cap_ml": 15, "dry_below_pct": 35,
                     "locked": False, "last_water": None}}


class BoardAlertTest(unittest.TestCase):
    """토양 센서 이상, 하루 급수 상한 알림. 보드 읽기(poll_once)부터 알림까지 본다."""

    def setUp(self):
        self.sent = []
        patches = [mock.patch.object(gateway, "notify", lambda kind, message, telegram=True: self.sent.append((kind, message, telegram))),
                   mock.patch.object(gateway, "store_reading", lambda now, data: None),
                   mock.patch.object(gateway, "SOIL_ALERT_PCT", None),
                   mock.patch.object(gateway, "DEBOUNCE", 2)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.monitor = gateway.Monitor()

    def poll(self, *readings):
        for data in readings:
            body = io.BytesIO(json.dumps(data).encode())
            with mock.patch.object(gateway.urllib.request, "urlopen", lambda *a, **k: body):
                self.monitor.poll_once()

    def of(self, kind):
        return [item for item in self.sent if item[0] == kind]

    def test_bad_sensor_alerts_once_and_recovers_once(self):
        good, bad = board(), board("soil_invalid", soil_ok=False)
        self.poll(good, bad)
        self.assertEqual(self.of("soil_sensor"), [])
        self.poll(bad, bad, bad)
        self.assertEqual(len(self.of("soil_sensor")), 1)
        _, message, telegram = self.of("soil_sensor")[0]
        self.assertTrue(telegram)
        self.assertIn("원시값 3500", message)
        self.poll(good, good, good)
        self.assertEqual(len(self.of("soil_sensor")), 2)
        self.assertIn("다시 정상", self.of("soil_sensor")[1][1])

    def test_one_bad_sensor_reading_is_ignored(self):
        good, bad = board(), board("soil_invalid", soil_ok=False)
        self.poll(good, bad, good, bad, good)
        self.assertEqual(self.of("soil_sensor"), [])

    def test_sensor_already_bad_at_start_still_alerts_in_test_mode(self):
        self.poll(*[board("soil_invalid", soil_ok=False, mode="dry_run")] * 5)
        self.assertEqual([item[2] for item in self.of("soil_sensor")], [True])

    def test_missing_flag_or_fake_value_is_silent(self):
        old = board()
        del old["soil_ok"]
        self.poll(old, old, old)
        self.poll(*[board(soil_ok=False, simulated=True)] * 3)
        self.assertEqual(self.of("soil_sensor"), [])

    def test_daily_cap_alerts_once_a_day(self):
        self.poll(board(), board("daily_cap"))
        self.assertEqual(len(self.of("daily_cap")), 1)
        _, message, telegram = self.of("daily_cap")[0]
        self.assertTrue(telegram)
        self.assertIn("12/15mL", message)
        self.poll(board("daily_cap"), board("moist"), board("daily_cap"))    # 경계에서 오가도 하루 한 번
        self.assertEqual(len(self.of("daily_cap")), 1)
        self.poll(board("moist", day="2026-12-01"), board("daily_cap", day="2026-12-01"))
        self.assertEqual(len(self.of("daily_cap")), 2)

    def test_yesterdays_verdict_just_after_midnight_is_not_a_new_alert(self):
        self.poll(board(), board("daily_cap"), board("daily_cap", day="2026-12-01"))
        self.assertEqual(len(self.of("daily_cap")), 1)

    def test_daily_cap_in_test_mode_is_only_recorded(self):
        self.poll(board(mode="dry_run"), board("daily_cap", mode="dry_run"))
        self.assertEqual([item[2] for item in self.of("daily_cap")], [False])

    def test_daily_cap_already_reached_at_start_is_silent_until_next_day(self):
        self.poll(board("daily_cap"), board("daily_cap"), board("moist"), board("daily_cap"))
        self.assertEqual(self.of("daily_cap"), [])
        self.poll(board("moist", day="2026-12-01"), board("daily_cap", day="2026-12-01"))
        self.assertEqual(len(self.of("daily_cap")), 1)


if __name__ == "__main__":
    unittest.main()
