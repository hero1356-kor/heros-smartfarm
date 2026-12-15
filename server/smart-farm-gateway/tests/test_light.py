"""조명 예약 시험. 실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import light  # noqa: E402


class Fake:
    """가짜 플러그, 시계, 알림."""

    def __init__(self, hhmm="12:00", plug_on=False):
        self.set_time(hhmm)
        self.mono = 1000.0
        self.on = plug_on
        self.broken = False
        self.calls = []
        self.alerts = []

    def set_time(self, hhmm, day=29):
        """2026년 11월. 29일은 일요일, 30일은 월요일. day=31처럼 넘으면 12월로 넘어간다."""
        h, m = map(int, hhmm.split(":"))
        self.dt = datetime(2026, 11, 1, h, m, tzinfo=light.KST) + timedelta(days=day - 1)

    def runner(self, action):
        self.calls.append(action)
        if self.broken:
            return {"ok": False, "error": "연결 안 됨"}
        if action != "status":
            self.on = action == "on"
        return {"ok": True, "on": self.on}

    def notify(self, kind, message, telegram=True):
        self.alerts.append((kind, message, telegram))

    def controller(self, directory, configured=True):
        return light.LightController(Path(directory) / "light.json", self.runner, self.notify, configured,
                                     now=lambda: self.dt, clock=lambda: self.mono)


class ScheduleTest(unittest.TestCase):
    def test_day_and_overnight(self):
        day = {"on": "07:30", "off": "19:30", "days": light.ALL_DAYS}
        self.assertFalse(light.is_on(day, 0, 7 * 60 + 29))
        self.assertTrue(light.is_on(day, 0, 7 * 60 + 30))
        self.assertTrue(light.is_on(day, 0, 19 * 60 + 29))
        self.assertFalse(light.is_on(day, 0, 19 * 60 + 30))
        night = {"on": "20:00", "off": "08:00", "days": light.ALL_DAYS}
        self.assertTrue(light.is_on(night, 0, 23 * 60))
        self.assertTrue(light.is_on(night, 0, 0))
        self.assertFalse(light.is_on(night, 0, 12 * 60))
        self.assertEqual(light.duration_hours(day), 12)
        self.assertEqual(light.duration_hours(night), 12)

    def test_selected_days(self):
        weekdays = {"on": "07:30", "off": "19:30", "days": [1, 2, 3, 4, 5]}
        self.assertFalse(light.is_on(weekdays, 0, 12 * 60))    # 일요일
        self.assertTrue(light.is_on(weekdays, 1, 12 * 60))     # 월요일
        friday_night = {"on": "20:00", "off": "08:00", "days": [5]}
        self.assertTrue(light.is_on(friday_night, 5, 21 * 60))
        self.assertTrue(light.is_on(friday_night, 6, 2 * 60))   # 토요일 새벽은 금요일 예약
        self.assertFalse(light.is_on(friday_night, 6, 21 * 60))
        self.assertFalse(light.is_on(friday_night, 5, 2 * 60))  # 금요일 새벽은 목요일 몫

    def test_next_change(self):
        weekdays = {"on": "07:30", "off": "19:30", "days": [1, 2, 3, 4, 5]}
        f = Fake()
        f.set_time("20:00", day=27)                             # 금요일 저녁
        self.assertEqual(light.next_change(weekdays, f.dt), {"at": "07:30", "on": True, "day": 1, "in_days": 3})
        f.set_time("12:00", day=30)                             # 월요일 낮
        self.assertEqual(light.next_change(weekdays, f.dt), {"at": "19:30", "on": False, "day": 1, "in_days": 0})
        sunday_only = {"on": "07:30", "off": "19:30", "days": [0]}
        f.set_time("20:00", day=29)
        self.assertEqual(light.next_change(sunday_only, f.dt), {"at": "07:30", "on": True, "day": 0, "in_days": 7})
        overnight = {"on": "20:00", "off": "08:00", "days": [0]}
        f.set_time("23:00", day=29)
        self.assertEqual(light.next_change(overnight, f.dt), {"at": "08:00", "on": False, "day": 1, "in_days": 1})

    def test_days_validation_and_old_saved_schedule(self):
        base = {"enabled": True, "on": "08:00", "off": "20:00"}
        self.assertEqual(light.validate_schedule(base)["days"], light.ALL_DAYS)
        self.assertEqual(light.validate_schedule(dict(base, days=[5, 1, 5]))["days"], [1, 5])
        for bad in [[], [7], [-1], ["1"], [True], "1,2", 3]:
            with self.assertRaises(ValueError, msg=repr(bad)):
                light.validate_schedule(dict(base, days=bad))

    def test_validation(self):
        for bad in [{"enabled": True, "on": "7:30", "off": "19:30"}, {"enabled": True, "on": "24:00", "off": "01:00"},
                    {"enabled": True, "on": "08:00", "off": "08:00"}, {"enabled": "yes", "on": "08:00", "off": "20:00"},
                    None]:
            with self.assertRaises(ValueError):
                light.validate_schedule(bad)


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_disabled_by_default_only_reads_status(self):
        f = Fake()
        c = f.controller(self.tmp.name)
        c.tick()
        self.assertEqual(f.calls, ["status"])
        self.assertIsNone(c.snapshot()["desired"])

    def test_not_configured_never_calls_plug(self):
        f = Fake()
        c = f.controller(self.tmp.name, configured=False)
        c.set_schedule({"enabled": True, "on": "07:30", "off": "19:30"})
        c.tick()
        self.assertEqual(f.calls, [])
        with self.assertRaises(ValueError):
            c.switch(True)

    def test_applies_on_save_then_at_each_edge_only(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule({"enabled": True, "on": "07:30", "off": "19:30"})
        self.assertEqual(f.calls, ["on"])
        for _ in range(5):
            f.mono += 15
            c.tick()
        self.assertEqual(f.calls, ["on"])          # 같은 구간에서는 다시 보내지 않는다
        f.set_time("19:30")
        f.mono += 15
        c.tick()
        self.assertEqual(f.calls[-1], "off")
        self.assertFalse(f.on)
        self.assertEqual(c.snapshot()["next"], {"at": "07:30", "on": True, "day": 1, "in_days": 1})
        self.assertIn(("light_switch", "조명을 껐어요 (예약 19:30)", False), f.alerts)

    def test_manual_switch_lasts_until_next_edge(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule({"enabled": True, "on": "07:30", "off": "19:30"})
        snap = c.switch(False)
        self.assertTrue(snap["manual"])
        self.assertFalse(f.on)
        f.mono += 600
        c.tick()                                    # 상태만 읽고 덮어쓰지 않는다
        self.assertEqual(f.calls[-1], "status")
        self.assertFalse(f.on)
        f.set_time("19:30")
        c.tick()
        self.assertFalse(c.snapshot()["manual"])
        f.set_time("07:30")
        c.tick()
        self.assertTrue(f.on)

    def test_manual_right_after_edge_is_not_overwritten(self):
        f = Fake("19:29")
        c = f.controller(self.tmp.name)
        c.set_schedule({"enabled": True, "on": "07:30", "off": "19:30"})
        f.set_time("19:30")                         # tick 전에 사람이 먼저 누른 경우
        c.switch(True)
        f.mono += 15
        c.tick()
        self.assertTrue(f.on)

    def test_unselected_day_stays_off_then_turns_on_next_day(self):
        f = Fake("12:00", plug_on=True)              # 일요일, 켜져 있음
        c = f.controller(self.tmp.name)
        c.set_schedule({"enabled": True, "on": "07:30", "off": "19:30", "days": [1]})
        self.assertEqual(f.calls, ["off"])           # 고르지 않은 요일이라 끈다
        f.set_time("07:30", day=30)                  # 월요일
        f.mono += 15
        c.tick()
        self.assertTrue(f.on)

    def test_failed_schedule_command_retries_and_alerts_once(self):
        f = Fake("12:00")
        f.broken = True
        c = f.controller(self.tmp.name)
        c.set_schedule({"enabled": True, "on": "07:30", "off": "19:30"})
        for _ in range(30):                          # 15초씩 7분 30초
            f.mono += 15
            c.tick()
        sends = f.calls.count("on")
        self.assertTrue(5 <= sends <= 7, sends)      # 처음 5분은 1분마다, 그 뒤는 5분마다
        telegram = [a for a in f.alerts if a[2]]
        self.assertEqual(len(telegram), 1)
        f.broken = False
        f.mono += 300
        c.tick()
        self.assertTrue(f.on)
        self.assertEqual([a[1] for a in f.alerts if a[2]][-1], "조명 플러그가 다시 응답해요.")

    def test_failing_status_is_checked_every_five_minutes(self):
        f = Fake()
        f.broken = True
        c = f.controller(self.tmp.name)
        for _ in range(40):                          # 15초씩 10분
            c.tick()
            f.mono += 15
        self.assertEqual(f.calls.count("status"), 2)
        self.assertEqual(len([a for a in f.alerts if a[2]]), 1)

    def test_failed_manual_command_is_not_repeated(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule({"enabled": False, "on": "07:30", "off": "19:30"})
        f.broken = True
        snap = c.switch(True)
        self.assertFalse(snap["plug"]["ok"])
        f.broken = False
        for _ in range(20):
            f.mono += 60
            c.tick()
        self.assertEqual(f.calls.count("on"), 1)

    ON = {"enabled": True, "on": "07:30", "off": "19:30"}
    OFF = {"enabled": False, "on": "07:30", "off": "19:30"}

    def run_minutes(self, f, c, minutes):
        for _ in range(minutes * 4):                 # 15초씩
            f.mono += 15
            c.tick()

    def test_disabling_schedule_turns_the_light_off_once(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule(self.ON)
        self.assertTrue(f.on)
        f.calls.clear()
        c.set_schedule(self.OFF)
        self.assertEqual((f.calls, f.on), (["off"], False))
        self.assertEqual(f.alerts[-1], ("light_switch", "조명을 껐어요 (예약 끔)", False))
        self.run_minutes(f, c, 20)
        self.assertEqual(f.calls.count("off"), 1)

    def test_saving_a_disabled_schedule_leaves_a_manual_light_alone(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule(self.OFF)                     # 처음부터 꺼 둔 예약
        c.switch(True)
        c.set_schedule(self.OFF)
        self.run_minutes(f, c, 10)
        self.assertNotIn("off", f.calls)
        self.assertTrue(f.on)

    def test_restart_with_disabled_schedule_sends_nothing(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule(self.ON)
        c.set_schedule(self.OFF)
        f.on = True                                  # 그 뒤 앱에서 직접 켰다
        f.calls.clear()
        f.controller(self.tmp.name).tick()
        self.assertEqual(f.calls, ["status"])
        self.assertTrue(f.on)

    def test_failed_off_after_disabling_is_retried_until_it_works(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule(self.ON)
        f.broken = True
        c.set_schedule(self.OFF)
        self.run_minutes(f, c, 10)
        self.assertGreaterEqual(f.calls.count("off"), 5)
        self.assertEqual(len([a for a in f.alerts if a[2]]), 1)   # 5분 넘게 안 되면 한 번 알린다
        self.assertTrue(f.on)
        f.broken = False
        self.run_minutes(f, c, 6)
        self.assertFalse(f.on)
        sent = f.calls.count("off")
        self.run_minutes(f, c, 20)
        self.assertEqual(f.calls.count("off"), sent)

    def test_enabling_again_cancels_the_pending_off(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule(self.ON)
        f.broken = True
        c.set_schedule(self.OFF)
        f.broken = False
        f.calls.clear()
        c.set_schedule(self.ON)
        self.run_minutes(f, c, 10)
        self.assertNotIn("off", f.calls)
        self.assertTrue(f.on)

    def test_manual_on_cancels_the_pending_off(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule(self.ON)
        f.broken = True
        c.set_schedule(self.OFF)
        f.broken = False
        f.mono += 120                                # 다시 보낼 때가 지난 뒤에 직접 켠다
        f.calls.clear()
        c.switch(True)
        self.run_minutes(f, c, 10)
        self.assertNotIn("off", f.calls)
        self.assertTrue(f.on)

    def test_failed_manual_off_keeps_the_pending_off(self):
        f = Fake("12:00")
        c = f.controller(self.tmp.name)
        c.set_schedule(self.ON)
        f.broken = True
        c.set_schedule(self.OFF)
        c.switch(False)
        f.broken = False
        self.run_minutes(f, c, 6)
        self.assertFalse(f.on)

    def test_schedule_survives_restart(self):
        f = Fake("12:00")
        f.controller(self.tmp.name).set_schedule({"enabled": True, "on": "06:00", "off": "18:00"})
        again = f.controller(self.tmp.name)
        self.assertEqual(again.snapshot()["schedule"],
                         {"enabled": True, "on": "06:00", "off": "18:00", "days": light.ALL_DAYS,
                          "rules": [{"on": "06:00", "off": "18:00", "days": light.ALL_DAYS}]})
        f.calls.clear()
        again.tick()                                 # 다시 켜지면 예약대로 맞춘다
        self.assertEqual(f.calls, ["on"])


WEEK = {"enabled": True, "rules": [{"days": [1, 2, 3, 4, 5], "on": "06:00", "off": "22:00"},
                                   {"days": [0, 6], "on": "08:00", "off": "22:00"}]}


class WeekRuleTest(unittest.TestCase):
    """평일 06시, 주말 08시처럼 요일마다 다른 시간."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_each_day_follows_its_own_rule(self):
        s = light.validate_schedule(WEEK)
        self.assertEqual(s["days"], light.ALL_DAYS)
        for day in range(7):
            weekend = day in (0, 6)
            self.assertEqual(light.is_on(s, day, 7 * 60), not weekend, day)   # 07시: 평일만 켜짐
            self.assertTrue(light.is_on(s, day, 8 * 60), day)
            self.assertFalse(light.is_on(s, day, 22 * 60), day)
            self.assertEqual(light.duration_hours(s, day), 14 if weekend else 16)

    def test_next_change_crosses_into_the_weekend(self):
        s = light.validate_schedule(WEEK)
        f = Fake()
        f.set_time("23:00", day=27)                                           # 금요일 밤
        self.assertEqual(light.next_change(s, f.dt), {"at": "08:00", "on": True, "day": 6, "in_days": 1})
        f.set_time("23:00", day=29)                                           # 일요일 밤
        self.assertEqual(light.next_change(s, f.dt), {"at": "06:00", "on": True, "day": 1, "in_days": 1})

    def test_controller_switches_at_weekend_and_weekday_times(self):
        f = Fake("05:00", plug_on=False)
        c = f.controller(self.tmp.name)
        f.set_time("05:00", day=28)                                           # 토요일 새벽
        c.set_schedule(WEEK)
        self.assertFalse(f.on)
        for hhmm, day, expected in [("06:00", 28, False), ("07:59", 28, False), ("08:00", 28, True),
                                    ("22:00", 28, False), ("06:00", 30, True), ("22:00", 30, False)]:
            f.set_time(hhmm, day=day)
            f.mono += 15
            c.tick()
            self.assertEqual(f.on, expected, (hhmm, day))
        messages = [a[1] for a in f.alerts]
        self.assertIn("조명을 켰어요 (예약 08:00)", messages)
        self.assertIn("조명을 켰어요 (예약 06:00)", messages)

    def test_day_without_a_rule_stays_off(self):
        s = light.validate_schedule({"enabled": True, "rules": [{"days": [1], "on": "06:00", "off": "22:00"}]})
        self.assertFalse(light.is_on(s, 0, 12 * 60))
        self.assertEqual(light.duration_hours(s, 0), 0)

    def test_overnight_rule_next_to_another(self):
        s = light.validate_schedule({"enabled": True, "rules": [{"days": [5], "on": "20:00", "off": "07:00"},
                                                                {"days": [6], "on": "08:00", "off": "12:00"}]})
        self.assertTrue(light.is_on(s, 6, 6 * 60))                            # 금요일 몫이 토요일 새벽까지
        self.assertFalse(light.is_on(s, 6, 7 * 60 + 30))
        self.assertTrue(light.is_on(s, 6, 9 * 60))

    def test_bad_rules_are_rejected(self):
        ok = {"days": [1], "on": "06:00", "off": "22:00"}
        for rules in [[], [ok, dict(ok)], [dict(ok, days=[])], [{"on": "06:00", "off": "22:00"}],
                      [dict(ok, off="06:00")], "x", [ok] * 8]:
            with self.assertRaises(ValueError, msg=repr(rules)):
                light.validate_schedule({"enabled": True, "rules": rules})

    def test_week_rules_survive_restart(self):
        f = Fake("12:00")
        f.controller(self.tmp.name).set_schedule(WEEK)
        again = f.controller(self.tmp.name).snapshot()["schedule"]
        self.assertEqual([r["on"] for r in again["rules"]], ["06:00", "08:00"])


class WakeHoldTest(unittest.TestCase):
    """음성으로 정한 기상 시각. 그 날의 켜는 시각만 바꾸고 끄는 시각은 그대로다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.schedule = light.validate_schedule(WEEK)

    def at(self, hhmm, day):
        fake = Fake()
        fake.set_time(hhmm, day=day)
        return fake.dt

    def test_six_follows_the_spoken_time_and_earlier_times_move_back(self):
        monday = "2026-11-30"  # 월요일, 평일 06:00
        self.assertEqual(light.shift_on_time("06:00", "08:00"), "08:00")
        self.assertEqual(light.shift_on_time("06:00", "05:00"), "05:00")
        self.assertEqual(light.shift_on_time("07:00", "08:00"), "08:00")
        self.assertEqual(light.shift_on_time("09:00", "08:00"), "09:00")
        self.assertEqual(light.shift_on_time("07:00", "05:00"), "07:00")
        hold = {"date": monday, "on": "08:00"}
        self.assertFalse(light.is_on_when(self.schedule, self.at("07:59", 30), hold))
        self.assertTrue(light.is_on_when(self.schedule, self.at("08:00", 30), hold))
        self.assertTrue(light.is_on_when(self.schedule, self.at("06:00", 31), hold))  # 화요일은 그대로 06:00
        early = {"date": monday, "on": "05:00"}
        self.assertTrue(light.is_on_when(self.schedule, self.at("05:00", 30), early))
        self.assertFalse(light.is_on_when(self.schedule, self.at("04:59", 30), early))

    def test_later_weekend_on_time_stays_when_wake_is_earlier(self):
        saturday = "2026-11-28"
        earlier = {"date": saturday, "on": "07:00"}
        self.assertFalse(light.is_on_when(self.schedule, self.at("07:30", 28), earlier))
        self.assertTrue(light.is_on_when(self.schedule, self.at("08:00", 28), earlier))
        later = {"date": saturday, "on": "09:00"}
        self.assertFalse(light.is_on_when(self.schedule, self.at("08:30", 28), later))
        self.assertTrue(light.is_on_when(self.schedule, self.at("09:00", 28), later))

    def test_next_change_uses_the_held_morning(self):
        fake = Fake()
        fake.set_time("23:00", day=29)  # 일요일 밤
        self.assertEqual(
            light.next_change(self.schedule, fake.dt, {"date": "2026-11-30", "on": "08:00"}),
            {"at": "08:00", "on": True, "day": 1, "in_days": 1},
        )

    def test_setting_tomorrow_does_not_switch_the_plug_tonight(self):
        fake = Fake("23:00", plug_on=False)
        fake.set_time("23:00", day=29)
        ctrl = fake.controller(self.tmp.name, )
        ctrl.hold_path = Path(self.tmp.name) / "light-wake.json"
        ctrl.set_schedule(WEEK)
        fake.calls.clear()
        result = ctrl.set_wake_hold({"date": "2026-11-30", "on": "08:00"})
        self.assertEqual(fake.calls, [])
        self.assertEqual(result["light_on"], "08:00")
        self.assertEqual(result["wake_hold"], {"date": "2026-11-30", "on": "08:00"})
        fake.set_time("06:00", day=30)
        fake.mono += 15
        ctrl.tick()
        self.assertFalse(fake.on)
        fake.set_time("08:00", day=30)
        fake.mono += 15
        ctrl.tick()
        self.assertTrue(fake.on)
        self.assertIn("조명을 켰어요 (예약 08:00)", [item[1] for item in fake.alerts])

    def test_clear_before_morning_restores_the_weekday_time(self):
        fake = Fake("23:00", plug_on=False)
        fake.set_time("23:00", day=29)
        ctrl = fake.controller(self.tmp.name)
        ctrl.set_schedule(WEEK)
        ctrl.set_wake_hold({"date": "2026-11-30", "on": "08:00"})
        ctrl.set_wake_hold({"clear": True})
        self.assertIsNone(ctrl.hold)
        self.assertTrue(light.is_on_when(ctrl.schedule, self.at("06:00", 30), ctrl.hold))

    def test_hold_survives_a_new_controller(self):
        fake = Fake("23:00")
        fake.set_time("23:00", day=29)
        first = light.LightController(
            Path(self.tmp.name) / "light.json", fake.runner, fake.notify, True,
            now=lambda: fake.dt, clock=lambda: fake.mono, hold_path=Path(self.tmp.name) / "light-wake.json",
        )
        first.set_schedule(WEEK)
        first.set_wake_hold({"date": "2026-11-30", "on": "08:00"})
        again = light.LightController(
            Path(self.tmp.name) / "light.json", fake.runner, fake.notify, True,
            now=lambda: fake.dt, clock=lambda: fake.mono, hold_path=Path(self.tmp.name) / "light-wake.json",
        )
        self.assertEqual(again.hold, {"date": "2026-11-30", "on": "08:00"})


class PlugProgramTest(unittest.TestCase):
    def run_plug(self, env, *args):
        done = subprocess.run([sys.executable, str(HERE.parent / "tapo_plug.py"), *args], capture_output=True,
                              text=True, env=env, timeout=30)
        return done.returncode, json.loads(done.stdout.strip().splitlines()[-1]), done.stdout + done.stderr

    def test_missing_settings(self):
        code, result, _ = self.run_plug({"FARM_TAPO_HOST": "127.0.0.1"}, "status")
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])

    def test_empty_model_means_default(self):
        code, result, _ = self.run_plug({"FARM_TAPO_HOST": "127.0.0.1", "FARM_TAPO_MODEL": ""}, "status")
        self.assertIn("FARM_TAPO_ENV", result["error"])

    def test_credentials_never_printed(self):
        with tempfile.TemporaryDirectory() as d:
            env_file = Path(d) / ".env"
            env_file.write_text('TAPO_EMAIL=someone@example.com\nTAPO_PASSWORD="not-a-real-password"\n', encoding="utf-8")
            env = {"FARM_TAPO_HOST": "127.0.0.1", "FARM_TAPO_ENV": str(env_file)}
            code, result, output = self.run_plug(env, "status")
        self.assertEqual(code, 1)
        self.assertNotIn("not-a-real-password", output)
        self.assertNotIn("someone@example.com", output)


if __name__ == "__main__":
    unittest.main()
