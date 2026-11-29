"""마른 흙 알림 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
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
        self.assertIn("직접 물을 주세요", message)

    def test_recovers_only_above_margin(self):
        self.feed(30, 30)
        self.feed(36, 39, 38, 39)          # 기준 35, 여유 5: 40 아래는 아직 마름
        self.assertEqual(len(self.sent), 1)
        self.feed(60, 60)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("다시 촉촉", self.sent[1][1])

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


if __name__ == "__main__":
    unittest.main()
