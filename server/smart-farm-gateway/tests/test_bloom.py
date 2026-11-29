"""꽃 예상일 알림 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bloom  # noqa: E402


class BloomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "bloom.json"
        self.sent = []
        self.today = date(2026, 11, 29)
        self.alarm = self.make_alarm()

    def make_alarm(self):
        return bloom.BloomAlarm(self.path, lambda kind, msg, telegram=True: self.sent.append((kind, msg)),
                                today=lambda: self.today)

    @staticmethod
    def plant(preset="balsam", started="2026-11-29"):
        return {"preset": preset, "name": "봉선화", "started_on": started, "note": ""}

    def test_expected_date_is_start_plus_55_for_balsam(self):
        self.assertEqual(bloom.expected_date("2026-11-29", "balsam"), date(2027, 1, 23))
        self.assertIsNone(bloom.expected_date("2026-11-29", "basil"))
        self.assertIsNone(bloom.expected_date(None, "balsam"))

    def test_silent_before_the_week(self):
        self.today = date(2027, 1, 15)
        self.alarm.check(self.plant())
        self.assertEqual(self.sent, [])

    def test_soon_alert_once_a_week_before(self):
        self.today = date(2027, 1, 16)
        self.alarm.check(self.plant())
        self.alarm.check(self.plant())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "bloom")
        self.assertIn("2027-01-23", self.sent[0][1])
        self.assertIn("일주일 안", self.sent[0][1])

    def test_day_alert_after_soon(self):
        self.today = date(2027, 1, 16)
        self.alarm.check(self.plant())
        self.today = date(2027, 1, 23)
        self.alarm.check(self.plant())
        self.alarm.check(self.plant())
        self.assertEqual(len(self.sent), 2)
        self.assertIn("오늘이 봉선화 꽃 예상일", self.sent[1][1])

    def test_first_check_after_expected_sends_only_day(self):
        self.today = date(2027, 2, 1)
        self.alarm.check(self.plant())
        self.alarm.check(self.plant())
        self.assertEqual(len(self.sent), 1)
        self.assertIn("오늘이 봉선화 꽃 예상일", self.sent[0][1])

    def test_remembers_after_restart(self):
        self.today = date(2027, 1, 16)
        self.alarm.check(self.plant())
        restarted = self.make_alarm()
        self.today = date(2027, 1, 17)
        restarted.check(self.plant())
        self.assertEqual(len(self.sent), 1)

    def test_new_start_date_starts_over(self):
        self.today = date(2027, 1, 16)
        self.alarm.check(self.plant())
        self.alarm.check(self.plant(started="2026-12-10"))   # 새 예상일은 2027-02-03
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.alarm.state["sent"], [])
        self.today = date(2027, 1, 27)
        self.alarm.check(self.plant(started="2026-12-10"))
        self.assertEqual(len(self.sent), 2)
        self.assertIn("2027-02-03", self.sent[1][1])

    def test_other_plants_are_silent(self):
        self.today = date(2027, 1, 23)
        self.alarm.check(self.plant(preset="basil"))
        self.alarm.check(self.plant(started=None))
        self.assertEqual(self.sent, [])

    def test_status(self):
        self.today = date(2027, 1, 16)
        self.alarm.check(self.plant())
        status = self.alarm.status(self.plant())
        self.assertEqual(status, {"expected": "2027-01-23", "days_left": 7, "lead_days": 7, "sent": ["soon"]})


if __name__ == "__main__":
    unittest.main()
