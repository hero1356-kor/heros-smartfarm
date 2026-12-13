"""바질 2(두 번째 화분) 토양 시험: DB 열 추가, 예전 펌웨어 호환, 알림, 첫 화분 판단과 분리.
실행: python3 -m unittest discover -s server/smart-farm-gateway/tests"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gateway  # noqa: E402

AUTO = {"mode": "dry_run", "dry_below_pct": 35}
OLD_SCHEMA = ("CREATE TABLE readings (ts INTEGER PRIMARY KEY, device_time TEXT, uptime_s INTEGER,"
              " rssi INTEGER, light_raw INTEGER, water_raw INTEGER, water_low INTEGER, soil_raw INTEGER,"
              " temp_c REAL, humidity_pct REAL, climate_ok INTEGER, pump_today_ml REAL, soil_pct INTEGER)")


class DbTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "farm.db"
        patches = [mock.patch.object(gateway, "DB_PATH", self.path)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def connect(self):
        conn = gateway.db_connect()
        self.addCleanup(conn.close)
        return conn

    def test_old_database_gets_nullable_soil2_columns_and_keeps_rows(self):
        old = sqlite3.connect(self.path)
        old.execute(OLD_SCHEMA)
        old.execute("INSERT INTO readings (ts, soil_raw, soil_pct) VALUES (100, 2000, 40)")
        old.commit()
        old.close()
        conn = self.connect()
        columns = [row[1] for row in conn.execute("PRAGMA table_info(readings)")]
        self.assertIn("soil2_raw", columns)
        self.assertIn("soil2_pct", columns)
        self.assertEqual(conn.execute("SELECT soil_raw, soil_pct, soil2_raw, soil2_pct FROM readings").fetchall(),
                         [(2000, 40, None, None)])
        self.connect()   # 두 번 열어도 오류 없음

    def test_new_database_has_all_columns(self):
        conn = self.connect()
        columns = [row[1] for row in conn.execute("PRAGMA table_info(readings)")]
        for name in ("soil_raw", "soil_pct", "soil2_raw", "soil2_pct"):
            self.assertIn(name, columns)

    def test_store_reading_with_and_without_soil2(self):
        conn = self.connect()
        with mock.patch.object(gateway, "DB", conn):
            gateway.store_reading(200, {"soil_raw": 1500, "soil_pct": 60, "soil2_raw": 1800, "soil2_pct": 45})
            gateway.store_reading(260, {"soil_raw": 1500, "soil_pct": 60})   # 예전 펌웨어: soil2 없음
            gateway.store_reading(320, {"soil_raw": 1500, "soil_pct": 60, "soil2_raw": 1800, "soil2_pct": None})
            rows = gateway.history(100000)
        by_ts = {t: {"soil2_raw": a, "soil2_pct": b}
                 for t, a, b in conn.execute("SELECT ts, soil2_raw, soil2_pct FROM readings")}
        self.assertEqual((by_ts[200]["soil2_raw"], by_ts[200]["soil2_pct"]), (1800, 45))
        self.assertEqual((by_ts[260]["soil2_raw"], by_ts[260]["soil2_pct"]), (None, None))
        self.assertEqual(by_ts[320]["soil2_pct"], None)
        self.assertIsInstance(rows, list)

    def test_history_exposes_soil2(self):
        conn = self.connect()
        now = int(gateway.time.time())
        with mock.patch.object(gateway, "DB", conn):
            gateway.store_reading(now - 60, {"soil_raw": 1500, "soil_pct": 60, "soil2_raw": 1800, "soil2_pct": 45})
            gateway.store_reading(now - 30, {"soil_raw": 1500, "soil_pct": 60})
            rows = gateway.history(1)
        self.assertEqual([(r["soil2"], r["soil2_pct"]) for r in rows], [(1800, 45), (None, None)])
        self.assertEqual(rows[0]["soil_pct"], 60)


class Soil2AlertTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        patches = [mock.patch.object(gateway, "notify", lambda kind, message, telegram=True: self.sent.append((kind, message, telegram))),
                   mock.patch.object(gateway, "SOIL_ALERT_PCT", None),
                   mock.patch.object(gateway, "DEBOUNCE", 2)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.monitor = gateway.Monitor()

    def feed(self, *values, auto=AUTO, ok=True, **extra):
        for value in values:
            data = {"soil2_pct": value, "soil2_ok": ok}
            data.update(extra)
            self.monitor.check_soil2(data, auto)

    def test_dry_basil_alerts_once_then_recovers(self):
        self.feed(30, 30, 20, 10)
        self.assertEqual(len(self.sent), 1)
        kind, message, telegram = self.sent[0]
        self.assertEqual((kind, telegram), ("soil2", True))
        self.assertIn("바질 2", message)
        self.feed(60, 60)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("바질 2 흙이 다시 촉촉", self.sent[1][1])

    def test_old_firmware_or_bad_sensor_or_pump_mode_is_silent(self):
        self.monitor.check_soil2({"soil_pct": 5, "soil_ok": True}, AUTO)    # soil2 항목 없음
        self.monitor.check_soil2({"soil_pct": 5, "soil_ok": True}, AUTO)
        self.feed(0, 0, 0, ok=False)
        self.feed(None, None, None)
        self.feed(0, 0, 0, auto={"mode": "on", "dry_below_pct": 35})
        self.assertEqual(self.sent, [])

    def test_pot1_alert_is_independent(self):
        # 바질 2가 말라도 바질 1 알림 상태는 건드리지 않는다
        self.feed(10, 10)
        self.assertNotIn("soil", self.monitor.states)
        self.assertTrue(self.monitor.states["soil2"]["bad"])

    def test_process_tolerates_missing_soil2(self):
        data = {"soil_raw": 1500, "soil_pct": 60, "soil_ok": True, "auto": AUTO}
        self.monitor.check_soil(data, AUTO)
        self.monitor.check_soil2(data, AUTO)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()

