#!/usr/bin/env python3
"""Hero's SmartFarm 게이트웨이 (samsung 서버용).

- 스마트팜 ESP32의 /api/data 를 1분마다 읽어 SQLite에 저장한다.
- 물 부족, 온습도 수신 끊김, 보드 무응답을 Telegram으로 알린다 (상태가 바뀔 때만).
- 기록을 보는 웹 페이지와 JSON(/api/latest, /api/history, /api/events)을 낸다.
- 지금 키우는 식물(종류, 이름, 시작일, 메모)을 /api/plant 로 읽고 바꾼다.
- 조명 예약(몇 시부터 몇 시까지)에 맞춰 Tapo 플러그를 켜고 끈다 (light.py, /api/light).
- 아이폰 카메라 원본을 15분마다 한 장 timelapse/ 에 저장한다 (timelapse.py, /api/timelapse, 보기 /timelapse).
- 위쪽 웹캠 원본도 같은 간격으로 timelapse-webcam/ 에 저장한다 (/api/timelapse/webcam, 보기 화면에서 웹캠).

표준 라이브러리만 쓴다. 설정은 같은 폴더의 .env (없으면 기본값).
실행: python3 -u gateway.py
"""

import json
import logging
import os
import queue
import re
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from light import LightController, command_runner  # noqa: E402
from timelapse import Saver, interval_minutes, is_jpeg  # noqa: E402
from sprout import (SproutWatch, check_runner, collect_frames, observed_stage, roi_text, save_temp_jpeg,  # noqa: E402
                    stack_runner)
from sprout_check import parse_roi  # noqa: E402
from aim import Aim, Camera, locate_runner  # noqa: E402
from dataset import Dataset  # noqa: E402
from pot_zero import AlignedFrames, PotZero, crop_runner  # noqa: E402
from bloom import BloomAlarm, expected_date, flower_window_open  # noqa: E402

KST = timezone(timedelta(hours=9))


def load_env(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


ENV = load_env(HERE / ".env")
ENV.update({k: v for k, v in os.environ.items() if k.startswith(("FARM_", "TELEGRAM_", "LISTEN_"))})

FARM_URL = ENV.get("FARM_URL", "http://smart-farm.local/api/data")
POLL_SECONDS = int(ENV.get("FARM_POLL_SECONDS", "60"))
OFFLINE_MINUTES = int(ENV.get("FARM_OFFLINE_MINUTES", "10"))
DEBOUNCE = int(ENV.get("FARM_DEBOUNCE_SAMPLES", "2"))
# 마른 흙 알림 기준(%). 비우면 보드의 건조 기준을 따른다. 기준 + 여유 이상이 되어야 "다시 촉촉"
SOIL_ALERT_PCT = ENV.get("FARM_SOIL_ALERT_PCT", "").strip()
SOIL_ALERT_PCT = int(SOIL_ALERT_PCT) if SOIL_ALERT_PCT else None
SOIL_ALERT_MARGIN = 5
LISTEN_HOST = ENV.get("LISTEN_HOST", "127.0.0.1")
LISTEN_PORT = int(ENV.get("LISTEN_PORT", "8795"))
DB_PATH = HERE / ENV.get("FARM_DB", "state/farm.db")
PLANT_PATH = HERE / ENV.get("FARM_PLANT", "state/plant.json")
# 아이폰 카메라: 같은 서버의 camera-gateway가 받고 있는 사진을 가져와 보여 준다
CAMERA_SNAPSHOT_URL = ENV.get("FARM_CAMERA_SNAPSHOT_URL", "http://127.0.0.1:8789/camera/phone/snapshot.jpg")
CAMERA_STATUS_URL = ENV.get("FARM_CAMERA_STATUS_URL", "http://127.0.0.1:8789/camera/phone/status")
CAMERA_MAX_BYTES = 6 * 1024 * 1024
TIMELAPSE_MINUTES = interval_minutes(ENV.get("FARM_TIMELAPSE_MINUTES", "15"))
TIMELAPSE_DIR = HERE / ENV.get("FARM_TIMELAPSE_DIR", "timelapse")
# 위쪽 웹캠(ESP-CAM) 원본. 아이폰 폴더와 섞지 않는다. 주소가 비면 저장하지 않는다.
WEBCAM_TIMELAPSE_DIR = HERE / ENV.get("FARM_WEBCAM_TIMELAPSE_DIR", "timelapse-webcam")
TIMELAPSE_STALE_MS = 8000
TIMELAPSE_TICK_SECONDS = 20
# 싹 감지: 몇 분마다 사진을 보고 새 초록 점이 이어지면 한 번 알린다. 0이면 끈다
SPROUT_MINUTES = int(ENV.get("FARM_SPROUT_MINUTES", "5") or "0")
# 싹 감지를 위쪽 웹캠(ESP-CAM)으로도 한다. 같은 서버의 camera-gateway가 받는 사진을 쓴다. 주소를 비우면 끈다
WEBCAM_SNAPSHOT_URL = ENV.get("FARM_WEBCAM_SNAPSHOT_URL", "http://127.0.0.1:8789/camera/snapshot.jpg")
WEBCAM_STREAM_URL = ENV.get("FARM_WEBCAM_STREAM_URL", "").strip()
# 화분은 2개이고 두 카메라가 둘 다 본다. 이름 순서가 토양 센서(soil, soil2) 순서다
POT_NAMES = ("왼쪽 화분(바질 1)", "오른쪽 화분(바질 2)")
# 흙 영역의 처음 값 (12/13 카메라 위치). 조준 화면(/aim)에서 지정하면 그 값이 우선한다
PHONE_ROIS = (ENV.get("FARM_SPROUT_ROI") or "0.275,0.784,0.17,0.052", "0.715,0.781,0.17,0.052")
WEBCAM_ROIS = (ENV.get("FARM_WEBCAM_SPROUT_ROI") or "0.345,0.65,0.11,0.065", "0.706,0.80,0.1875,0.158")
WEBCAM_BLOB_MIN = ENV.get("FARM_WEBCAM_BLOB_MIN", "8")       # 싹으로 칠 최소 점 수. 화분이 크게 찍히면 아래 비율로 커진다
WEBCAM_BLOB_RATIO = "0.0003"                                 # 흙 영역 점 수 대비 (11/30 위치에서 12점. 9점이면 빛 변화에 오탐)
IPHONE_BLOB_RATIO = "0.00027"
SETTLING_SECONDS = 60                                        # 카메라 영역이나 기준 사진을 맞추는 동안의 확인 간격
CAMERA_ALERT_QUIET = 600                                     # 같은 카메라의 위치 알림을 화분마다 따로 보내지 않게 묶는 시간(초)
# 학습 자료 수집 (state/dataset). 감지·알림과 무관하며 0이면 끈다
DATASET_ENABLED = ENV.get("FARM_DATASET", "1") != "0"
# 꽃 확인: 몇 분마다 사진을 보고 붉은 꽃을 찾는다. 0이면 끈다. 알림은 예상일 2주 전부터만 보낸다
FLOWER_MINUTES = int(ENV.get("FARM_FLOWER_MINUTES", "10") or "0")
# Pillow가 있는 파이썬 (예: 다른 프로젝트 venv의 bin/python). 비우면 게이트웨이와 같은 파이썬
IMAGE_PYTHON = ENV.get("FARM_IMAGE_PYTHON") or sys.executable
STATE_DIR = HERE / "state"
# 조명: Tapo 플러그 주소가 있어야 실제로 켜고 끈다. 계정 정보는 tapo_plug.py만 읽는다
LIGHT_PATH = HERE / ENV.get("FARM_LIGHT", "state/light.json")
TAPO_HOST = ENV.get("FARM_TAPO_HOST", "")
PLUG_PYTHON = ENV.get("FARM_PLUG_PYTHON") or sys.executable
PLUG_SCRIPT = ENV.get("FARM_PLUG_SCRIPT") or str(HERE / "tapo_plug.py")
LIGHT_TICK_SECONDS = int(ENV.get("FARM_LIGHT_TICK_SECONDS", "15"))
PLANT_PRESETS = {"balsam", "basil", "lettuce", "cherry_tomato", "custom"}
DEFAULT_PLANT = {"preset": "balsam", "name": "봉선화", "started_on": None, "note": ""}
TG_TOKEN = ENV.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT = ENV.get("TELEGRAM_CHAT_ID", "")

log = logging.getLogger("farm")
stop_event = threading.Event()
db_lock = threading.Lock()

FIELDS = ["device_time", "uptime_s", "rssi", "light_raw", "water_raw", "water_low",
          "soil_raw", "temp_c", "humidity_pct", "climate_ok", "pump_today_ml", "soil_pct", "soil2_raw", "soil2_pct"]


def kst(ts):
    return datetime.fromtimestamp(ts, KST).strftime("%Y-%m-%d %H:%M:%S")


# ---------- 저장 ----------
def db_connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS readings (ts INTEGER PRIMARY KEY, device_time TEXT, uptime_s INTEGER,"
        " rssi INTEGER, light_raw INTEGER, water_raw INTEGER, water_low INTEGER, soil_raw INTEGER,"
        " temp_c REAL, humidity_pct REAL, climate_ok INTEGER, pump_today_ml REAL)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS events (ts INTEGER, kind TEXT, message TEXT)")
    columns = [row[1] for row in conn.execute("PRAGMA table_info(readings)")]
    if "soil_pct" not in columns:   # 3단계에서 추가한 열 (예전 기록은 빈칸)
        conn.execute("ALTER TABLE readings ADD COLUMN soil_pct INTEGER")
    # 바질 2(두 번째 화분) 토양. 예전 기록과 예전 펌웨어는 빈칸(NULL)
    for name in ("soil2_raw", "soil2_pct"):
        if name not in columns:
            conn.execute("ALTER TABLE readings ADD COLUMN {} INTEGER".format(name))
    conn.commit()
    return conn


DB = None


def store_reading(ts, data):
    row = [ts]
    for name in FIELDS:
        value = data.get(name)
        if isinstance(value, bool):
            value = int(value)
        row.append(value)
    with db_lock:
        DB.execute("INSERT OR REPLACE INTO readings (ts, " + ", ".join(FIELDS) + ") VALUES (" + ",".join("?" * len(row)) + ")", row)
        DB.commit()


def store_event(ts, kind, message):
    with db_lock:
        DB.execute("INSERT INTO events VALUES (?, ?, ?)", (ts, kind, message))
        DB.commit()


# ---------- 알림 ----------
TG_CAPTION_MAX = 1024  # 사진 설명 글자 한도 (사진 크기는 is_jpeg가 6MB로 막아 텔레그램 한도 10MB 안쪽)


def notify(kind, message, telegram=True, photo=None):
    """기록하고 텔레그램으로 알린다. photo(사진 경로)를 주면 사진에 글을 붙여 보내고,
    사진을 못 보내면 글만 보낸다 (알림은 빠지지 않게)."""
    ts = int(time.time())
    log.info("알림 [%s] %s", kind, message)
    store_event(ts, kind, message)
    if not (telegram and TG_TOKEN and TG_CHAT):
        return
    text = "[Hero's SmartFarm] " + message
    if photo is not None and telegram_photo(photo, text):
        return
    telegram_text(text)


def telegram_text(text):
    body = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text}).encode()
    request = urllib.request.Request(
        "https://api.telegram.org/bot" + TG_TOKEN + "/sendMessage", data=body, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
    except Exception as exc:  # 알림이 실패해도 기록은 계속한다 (주소에 토큰이 있어 예외 종류만 남긴다)
        log.warning("Telegram 전송 실패: %s", exc.__class__.__name__)


def telegram_photo(path, caption):
    """사진 한 장을 글과 함께 보낸다. 보냈으면 True. 사진이 없거나 JPEG가 아니거나 보내지 못하면 False."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return False
    if not is_jpeg(data):
        return False
    boundary = "farm" + os.urandom(12).hex()
    head = ""
    for name, value in (("chat_id", TG_CHAT), ("caption", caption[:TG_CAPTION_MAX])):
        head += '--{}\r\nContent-Disposition: form-data; name="{}"\r\n\r\n{}\r\n'.format(boundary, name, value)
    head += ('--{}\r\nContent-Disposition: form-data; name="photo"; filename="farm.jpg"\r\n'
             'Content-Type: image/jpeg\r\n\r\n').format(boundary)
    body = head.encode("utf-8") + data + "\r\n--{}--\r\n".format(boundary).encode()
    request = urllib.request.Request(
        "https://api.telegram.org/bot" + TG_TOKEN + "/sendPhoto", data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8") or "{}").get("ok") is True
    except Exception as exc:  # 사진을 못 보내면 글로 다시 보낸다
        log.warning("Telegram 사진 전송 실패: %s", exc.__class__.__name__)
        return False


def photo_alert(photo_of):
    """감시기의 알림(kind, message)에 그때의 사진을 붙인다. photo_of(): 붙일 사진 경로."""
    def send(kind, message):
        notify(kind, message, photo=photo_of())
    return send


# ---------- 감시 ----------
class Monitor(threading.Thread):
    def __init__(self):
        super().__init__(name="farm-monitor", daemon=True)
        self.started = time.time()
        self.last_ok = None
        self.latest = None
        self.last_error = ""
        self.offline = False
        self.states = {}
        self.alerts_ready = False
        self.last_water_seen = None   # 보드가 마지막으로 급수(판단)한 시각

    def run(self):
        while not stop_event.is_set():
            self.poll_once()
            stop_event.wait(POLL_SECONDS)

    def poll_once(self):
        now = int(time.time())
        try:
            request = urllib.request.Request(FARM_URL, headers={"Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=8) as response:
                data = json.loads(response.read().decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON 형식이 아니에요")
        except Exception as exc:
            self.last_error = "{}: {}".format(exc.__class__.__name__, exc)
            reference = self.last_ok or self.started
            if not self.offline and now - reference >= OFFLINE_MINUTES * 60:
                self.offline = True
                notify("offline", "보드가 {}분 넘게 응답하지 않아요. 전원과 Wi-Fi를 확인해 주세요.".format(OFFLINE_MINUTES))
            return

        self.last_ok = now
        self.latest = data
        self.last_error = ""
        store_reading(now, data)
        if not self.alerts_ready:
            self.last_water_seen = adopt_alerts(self.states, data)
            self.alerts_ready = True
            self.offline = False
            return
        if self.offline:
            self.offline = False
            notify("online", "보드가 다시 응답해요.")
        self.transition("water", bool(data.get("water_low")),
                        "물통 물이 최저선 아래예요. 물을 채워 주세요.", "물통 물이 다시 충분해요.")
        self.transition("climate", not data.get("climate_ok", False),
                        "온습도 값을 받지 못하고 있어요. 온습도 보드를 확인해 주세요.", "온습도 값을 다시 받아요.")
        auto = data.get("auto") if isinstance(data.get("auto"), dict) else {}
        self.check_soil_sensor(data)
        self.check_soil(data, auto)
        self.check_soil2(data, auto)
        if auto:
            self.check_daily_cap(data, auto)
            self.transition("lock", bool(auto.get("locked")),
                            "자동 급수가 멈췄어요: {}".format(auto.get("lock_reason") or "이유 없음"),
                            "자동 급수 잠김이 풀렸어요.")
            last_water = auto.get("last_water")
            if self.last_water_seen is not None and last_water and last_water != self.last_water_seen:
                dry_run = auto.get("mode") == "dry_run"
                amount = "{}mL, 오늘 {}/{}mL ({}회)".format(auto.get("dose_ml"), auto.get("daily_ml"),
                                                           auto.get("daily_cap_ml"), auto.get("waterings_today"))
                if dry_run:
                    # 시험 모드는 기록에만 남긴다 (Telegram 안 보냄)
                    notify("water_dry_run", "급수 판단: 지금이면 물을 줬을 거예요 (시험 모드, 펌프 안 켬). " + amount, telegram=False)
                else:
                    notify("water", "물을 줬어요. " + amount)
            self.last_water_seen = last_water or ""

    def check_soil(self, data, auto):
        """펌프를 쓰지 않는 동안, 흙이 마르면 직접 물을 주라고 알린다.

        센서가 빠졌거나 가짜 값이면 판단하지 않는다. 게이트웨이를 켠 때 이미 말라 있어도 알린다.
        """
        if auto.get("mode") != "dry_run":   # 펌프를 켠 보드(mode "on")는 직접 주므로 알리지 않는다
            return
        pct = data.get("soil_pct")
        if not data.get("soil_ok") or data.get("soil_simulated") or not isinstance(pct, (int, float)):
            return
        below = SOIL_ALERT_PCT if SOIL_ALERT_PCT is not None else auto.get("dry_below_pct")
        if not isinstance(below, (int, float)):
            return
        was_dry = self.states.get("soil", {}).get("bad", False)
        dry = pct < below + (SOIL_ALERT_MARGIN if was_dry else 0)
        self.transition("soil", dry,
                        "바질 1 흙이 말랐어요 (토양 수분 {}%, 기준 {}%). 직접 물을 주세요.".format(pct, below),
                        "바질 1 흙이 다시 촉촉해요 (토양 수분 {}%).".format(pct))

    def check_soil2(self, data, auto):
        """바질 2(두 번째 화분) 흙이 마르면 알린다. 알림만 하고, 급수 판단은 첫 화분만 쓴다.

        예전 펌웨어(soil2 값 없음)이거나 센서 값이 이상하면 판단하지 않는다. 기준은 첫 화분과 같다.
        """
        if auto.get("mode") != "dry_run":
            return
        pct = data.get("soil2_pct")
        if data.get("soil2_ok") is not True or not isinstance(pct, (int, float)):
            return
        below = SOIL_ALERT_PCT if SOIL_ALERT_PCT is not None else auto.get("dry_below_pct")
        if not isinstance(below, (int, float)):
            return
        was_dry = self.states.get("soil2", {}).get("bad", False)
        dry = pct < below + (SOIL_ALERT_MARGIN if was_dry else 0)
        self.transition("soil2", dry,
                        "바질 2 흙이 말랐어요 (토양 수분 {}%, 기준 {}%). 직접 물을 주세요.".format(pct, below),
                        "바질 2 흙이 다시 촉촉해요 (토양 수분 {}%).".format(pct))

    def check_soil_sensor(self, data):
        """토양 센서 값이 정상 범위를 벗어나면 알린다. 그동안 보드는 급수 판단을 멈춘다.

        센서 이상은 사람이 고쳐야 하므로, 게이트웨이를 켠 때 이미 이상해도 알린다. 가짜 값이면 판단하지 않는다.
        """
        ok = data.get("soil_ok")
        if not isinstance(ok, bool) or data.get("soil_simulated"):
            return
        self.transition("soil_sensor", not ok,
                        "토양 센서 값이 이상해요 (원시값 {}). 센서와 배선을 확인해 주세요. "
                        "그동안 급수 판단이 멈춰요.".format(data.get("soil_raw")),
                        "토양 센서 값이 다시 정상이에요.")

    def check_daily_cap(self, data, auto):
        """흙이 말랐는데 하루 상한 때문에 급수를 못 하는 상태에 들어가면, 하루에 한 번 알린다.

        자정 직후에는 보드의 시각만 넘어가고 판단은 어제 것일 수 있어, 상태가 새로 바뀐 때만 본다.
        """
        state = self.states.setdefault("daily_cap", {"code": None, "day": None})
        code = auto.get("code")
        entered = code == "daily_cap" and state["code"] != code
        state["code"] = code
        today = board_day(data)
        if not entered or state["day"] == today:
            return
        state["day"] = today
        amount = "오늘 {}/{}mL".format(auto.get("daily_ml"), auto.get("daily_cap_ml"))
        if auto.get("mode") == "dry_run":
            # 시험 모드의 급수 판단은 기록에만 남긴다 (Telegram 안 보냄)
            notify("daily_cap", "급수 판단: 오늘 상한에 도달했어요 (시험 모드, 펌프 안 켬). " + amount, telegram=False)
        else:
            notify("daily_cap", "오늘 급수 상한에 도달했는데 흙이 아직 말라 있어요 ({}). "
                                "필요하면 직접 물을 주세요.".format(amount))

    def transition(self, key, bad, bad_message, ok_message):
        """상태가 DEBOUNCE번 연속으로 바뀌었을 때만 알린다."""
        state = self.states.setdefault(key, {"bad": False, "candidate": None, "count": 0})
        if bad == state["bad"]:
            state["candidate"], state["count"] = None, 0
            return
        if state["candidate"] != bad:
            state["candidate"], state["count"] = bad, 1
        else:
            state["count"] += 1
        if state["count"] >= DEBOUNCE:
            state["bad"], state["candidate"], state["count"] = bad, None, 0
            notify(key, bad_message if bad else ok_message)

    def snapshot(self):
        return {
            "ok": self.last_ok is not None and not self.offline and self.last_error == "",
            "last_ok": kst(self.last_ok) if self.last_ok else None,
            "error": self.last_error,
            "offline": self.offline,
            "water_low": self.states.get("water", {}).get("bad", False),
            "climate_missing": self.states.get("climate", {}).get("bad", False),
            "data": self.latest,
            "farm_url": FARM_URL,
            "poll_seconds": POLL_SECONDS,
        }


MONITOR = None
LIGHT = None
TIMELAPSE = None
SPROUTS = []                 # 아이폰 싹 감지기, 화분 순서 (왼쪽, 오른쪽)
WEBCAMS = []                 # 위쪽 웹캠 싹 감지기, 화분 순서
WEBCAM_STACKS = []           # 화분별 사진 합치기. 첫째는 조준 화면과 학습 자료에도 쓴다
AIM = None
DATASET = None
DATASET_QUEUE = queue.Queue()
SPROUT_WAKE = threading.Event()
WEBCAM_WAKE = threading.Event()
BLOOM = None
FLOWER = None


def adopt_alerts(states, data):
    """첫 수신은 이미 그렇게 있는 상태다. 알림은 그 다음 변화부터 보낸다."""
    auto = data.get("auto") if isinstance(data.get("auto"), dict) else {}
    states["water"] = {"bad": bool(data.get("water_low")), "candidate": None, "count": 0}
    states["climate"] = {"bad": not bool(data.get("climate_ok", False)), "candidate": None, "count": 0}
    states["lock"] = {"bad": bool(auto.get("locked")), "candidate": None, "count": 0}
    code = auto.get("code")
    states["daily_cap"] = {"code": code, "day": board_day(data) if code == "daily_cap" else None}
    return auto.get("last_water") or ""


def board_day(data):
    """보드가 하루 누적을 세는 날짜. 보드 시각이 없으면 서버의 오늘."""
    stamp = data.get("time")
    if isinstance(stamp, str) and len(stamp) >= 10:
        return stamp[:10]
    return datetime.now(KST).strftime("%Y-%m-%d")


def light_loop():
    while not stop_event.is_set():
        try:
            LIGHT.tick()
        except Exception:
            log.exception("조명 예약 처리 실패")
        stop_event.wait(LIGHT_TICK_SECONDS)


# ---------- 지금 키우는 식물 ----------
plant_lock = threading.Lock()


def load_plant():
    try:
        data = json.loads(PLANT_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**DEFAULT_PLANT, **{k: data.get(k) for k in DEFAULT_PLANT if k in data}}
    except (OSError, ValueError):
        pass
    return dict(DEFAULT_PLANT)


def validate_plant(body):
    """잘못된 값이면 ValueError(한국어 설명)."""
    if not isinstance(body, dict):
        raise ValueError("형식이 잘못됐어요")
    preset = str(body.get("preset", "")).strip()
    if preset not in PLANT_PRESETS:
        raise ValueError("식물 종류를 골라 주세요")
    name = str(body.get("name", "")).strip()
    if not 1 <= len(name) <= 30:
        raise ValueError("이름은 1~30자로 적어 주세요")
    started = body.get("started_on")
    if started in (None, ""):
        started = None
    else:
        started = str(started).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", started):
            raise ValueError("시작일은 2026-11-29 형식이에요")
        datetime.strptime(started, "%Y-%m-%d")
    note = str(body.get("note", "")).strip()
    if len(note) > 200:
        raise ValueError("메모는 200자 안으로 적어 주세요")
    return {"preset": preset, "name": name, "started_on": started, "note": note}


def save_plant(plant):
    with plant_lock:
        PLANT_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PLANT_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(plant, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, PLANT_PATH)


# ---------- 카메라 ----------
def camera_status():
    if not CAMERA_STATUS_URL:
        return {"connected": False, "error": "카메라를 설정하지 않았어요"}
    try:
        with urllib.request.urlopen(CAMERA_STATUS_URL, timeout=4) as response:
            data = json.loads(response.read(65536).decode("utf-8"))
        age = data.get("frame_age_ms")
        return {
            "connected": bool(data.get("connected")),
            "frame_age_ms": age if isinstance(age, (int, float)) else None,
            "sender": data.get("sender") if isinstance(data.get("sender"), str) else None,
        }
    except Exception:
        return {"connected": False, "error": "카메라 상태를 읽지 못했어요"}


def fetch_timelapse_jpeg():
    """지금 칸에 넣을 원본. 끊겼거나 오래되면 None."""
    status = camera_status()
    age = status.get("frame_age_ms")
    if not status.get("connected") or not isinstance(age, (int, float)) or age > TIMELAPSE_STALE_MS:
        TIMELAPSE.last_error = "카메라가 끊겨 이 시각은 건너뛰어요"
        return None
    if not CAMERA_SNAPSHOT_URL:
        TIMELAPSE.last_error = "카메라를 설정하지 않았어요"
        return None
    try:
        with urllib.request.urlopen(CAMERA_SNAPSHOT_URL, timeout=8) as response:
            kind = response.headers.get("Content-Type", "")
            body = response.read(CAMERA_MAX_BYTES + 1)
        if not kind.startswith("image/") or not is_jpeg(body):
            raise ValueError("사진이 아니에요")
    except Exception:
        TIMELAPSE.last_error = "카메라 사진을 가져오지 못했어요"
        return None
    return body


def fetch_webcam_timelapse_jpeg():
    """위쪽 웹캠의 지금 원본. 끊기면 None. 다시 인코딩하지 않는다."""
    if not WEBCAM_SNAPSHOT_URL:
        WEBCAM_TIMELAPSE.last_error = "웹캠을 설정하지 않았어요"
        return None
    jpeg = fetch_webcam_jpeg()
    if jpeg is None:
        WEBCAM_TIMELAPSE.last_error = "웹캠 사진을 가져오지 못했어요"
        return None
    return jpeg


def webcam_timelapse_enabled():
    return bool(WEBCAM_SNAPSHOT_URL)


def webcam_stream_url():
    """위쪽 웹캠 MJPEG. 주소를 따로 안 주면 스냅샷 주소의 /stream 을 쓴다."""
    if WEBCAM_STREAM_URL:
        return WEBCAM_STREAM_URL
    marker = "/snapshot.jpg"
    if WEBCAM_SNAPSHOT_URL.endswith(marker):
        return WEBCAM_SNAPSHOT_URL[:-len(marker)] + "/stream"
    return ""


def timelapse_loop():
    announced = None
    webcam_announced = None
    while not stop_event.is_set():
        try:
            slot = TIMELAPSE.slot_path().name
            if TIMELAPSE.needs_save():
                jpeg = fetch_timelapse_jpeg()
                saved = TIMELAPSE.save(jpeg) if jpeg else None
                if saved:
                    log.info("타임랩스 저장 %s (%d바이트)", saved.name, saved.stat().st_size)
                    collect_slot("iphone", saved)
                    announced = None
                elif announced != slot:
                    announced = slot
                    log.info("타임랩스 건너뜀 %s: %s", slot, TIMELAPSE.last_error)
        except Exception:
            log.exception("타임랩스 저장 실패")
        try:
            if webcam_timelapse_enabled() and WEBCAM_TIMELAPSE.needs_save():
                slot = WEBCAM_TIMELAPSE.slot_path().name
                jpeg = fetch_webcam_timelapse_jpeg()
                saved = WEBCAM_TIMELAPSE.save(jpeg) if jpeg else None
                if saved:
                    log.info("웹캠 타임랩스 저장 %s (%d바이트)", saved.name, saved.stat().st_size)
                    collect_slot("webcam", saved)
                    webcam_announced = None
                elif webcam_announced != slot:
                    webcam_announced = slot
                    log.info("웹캠 타임랩스 건너뜀 %s: %s", slot, WEBCAM_TIMELAPSE.last_error)
        except Exception:
            log.exception("웹캠 타임랩스 저장 실패")
        stop_event.wait(TIMELAPSE_TICK_SECONDS)


def dataset_context(camera, pot=0):
    """자료 한 줄에 함께 적는 그때의 상태. roi는 pot번째 화분, rois는 사진에 있는 화분 전부 (왼쪽부터)."""
    watchers = WEBCAMS if camera == "webcam" else SPROUTS
    watcher = watchers[pot] if watchers else None
    state = watcher.status() if watcher else {}
    data = (MONITOR.latest if MONITOR else None) or {}
    return {"pot": pot + 1, "roi": watcher.roi() if watcher else None, "rois": [w.roi() for w in watchers], "roi_source": state.get("roi_source") or "default",
            "baseline_at": state.get("baseline_at"), "moved": state.get("moved", 0),
            "detected_at": state.get("detected_at"), "soil_raw": data.get("soil_raw"),
            "soil_pct": data.get("soil_pct"), "light_raw": data.get("light_raw")}


def collect_slot(camera, saved):
    """타임랩스 한 장이 저장되면 학습 자료 목록에 적는다. 웹캠은 합친 사진도 만들게 맡긴다."""
    if DATASET is None:
        return
    try:
        DATASET.reference(camera, "full", saved, dataset_context(camera))
        if camera == "webcam" and WEBCAM_STACKS:
            DATASET_QUEUE.put(camera)
    except Exception:
        log.exception("학습 자료 목록 저장 실패")


def collect_webcam_stack():
    """감지와 같은 방식으로 합친 웹캠 사진 한 장. 감지가 끝난 뒤(싹 확인 뒤)에도 계속 모은다."""
    directory = DATASET.directory / "work"
    frames = collect_frames(fetch_webcam_jpeg, directory, wait=stop_event.wait)
    if not frames:
        return None
    out = directory / "stack.jpg"
    if not WEBCAM_STACKS[0](frames, out).get("ok"):
        return None
    return DATASET.save("webcam", "stack", out, dataset_context("webcam"))


def dataset_loop():
    """합친 사진은 여러 장을 받아야 해서(약 12초) 타임랩스와 감지를 막지 않게 따로 만든다."""
    while not stop_event.is_set():
        try:
            DATASET_QUEUE.get(timeout=1)
        except queue.Empty:
            continue
        try:
            collect_webcam_stack()
        except Exception:
            log.exception("웹캠 학습 자료 저장 실패")


def candidate_collector(camera, watch, pot=0):
    """감지기가 후보를 본 사진을 그 위치와 함께 모은다. watch: sprout 또는 flower. pot: 몇 번째 화분인지 (0부터)."""
    def collect(frame, result, streak):
        if DATASET is None:
            return
        meta = dataset_context(camera, pot)
        meta.update(watch=watch, streak=streak, shift=result.get("shift"), blobs=result.get("blobs"))
        DATASET.save(camera, "cand", frame, meta)
    return collect


def fetch_fresh_jpeg():
    """지금 카메라 사진. 끊겼거나 오래됐거나 사진이 아니면 None."""
    status = camera_status()
    age = status.get("frame_age_ms")
    if not status.get("connected") or not isinstance(age, (int, float)) or age > TIMELAPSE_STALE_MS:
        return None
    if not CAMERA_SNAPSHOT_URL:
        return None
    try:
        with urllib.request.urlopen(CAMERA_SNAPSHOT_URL, timeout=8) as response:
            kind = response.headers.get("Content-Type", "")
            body = response.read(CAMERA_MAX_BYTES + 1)
    except Exception:
        return None
    return body if kind.startswith("image/") and is_jpeg(body) else None


def pause(wake, watchers):
    """다음 확인까지 기다린다. 영역을 맞추는 중이면 짧게, 조준 화면에서 저장하면 바로 깬다."""
    seconds = min(SETTLING_SECONDS, SPROUT_MINUTES * 60) if any(w.unsettled() for w in watchers) else SPROUT_MINUTES * 60
    wake.wait(seconds)
    wake.clear()


def sprout_loop():
    while not stop_event.is_set():
        try:
            # 싹을 알린 뒤에도 카메라가 옮겨졌는지 보려고 계속 받는다 (싹은 더 세지 않는다)
            jpeg = fetch_fresh_jpeg()
            if jpeg:
                started_on = load_plant()["started_on"]
                for name, watcher in zip(POT_NAMES, SPROUTS):       # 사진 한 장으로 화분을 차례로 본다
                    last = watcher.check(save_temp_jpeg(watcher.directory, jpeg), started_on).get("last") or {}
                    if not last.get("ok"):
                        log.info("싹 감지 실패 (%s): %s", name, last.get("error"))
        except Exception:
            log.exception("싹 감지 실패")
        pause(SPROUT_WAKE, SPROUTS)


def fetch_webcam_jpeg():
    """위쪽 웹캠의 지금 사진. 받지 못하면 None."""
    try:
        with urllib.request.urlopen(WEBCAM_SNAPSHOT_URL, timeout=8) as response:
            kind = response.headers.get("Content-Type", "")
            body = response.read(CAMERA_MAX_BYTES + 1)
    except Exception:
        return None
    return body if kind.startswith("image/") and len(body) <= CAMERA_MAX_BYTES and is_jpeg(body) else None


def webcam_check():
    """사진을 한 번 모아 화분마다 따로 합친다. 밝기와 색을 그 화분 흙에 맞추므로, 한쪽 영역을 바꿔도 다른 쪽 비교가 흔들리지 않는다."""
    frames = collect_frames(fetch_webcam_jpeg, STATE_DIR / "sprout_cam" / "frames", wait=stop_event.wait)
    if not frames:
        return
    started_on = load_plant()["started_on"]
    for name, watcher, stack in zip(POT_NAMES, WEBCAMS, WEBCAM_STACKS):
        watcher.directory.mkdir(parents=True, exist_ok=True)
        out = watcher.directory / "sprout_last.jpg"
        stacked = stack(frames, out)
        last = (watcher.check(out, started_on).get("last") or {}) if stacked.get("ok") else stacked
        if not last.get("ok"):
            log.info("웹캠 싹 감지 실패 (%s): %s", name, last.get("error"))


def webcam_loop():
    while not stop_event.is_set():
        try:
            # 싹을 알린 뒤에도 카메라가 옮겨졌는지 보려고 계속 확인한다 (싹은 더 세지 않는다)
            webcam_check()
        except Exception:
            log.exception("웹캠 싹 감지 실패")
        pause(WEBCAM_WAKE, WEBCAMS)


def webcam_preview(path):
    """조준 화면용 웹캠 사진: 세 장을 합쳐 밝혀서 보여 준다."""
    frames = collect_frames(fetch_webcam_jpeg, path.parent / "webcam_frames", count=4, minimum=1, pause=0.3)
    return bool(frames) and WEBCAM_STACKS[0](frames[:3], path).get("ok") is True


def iphone_preview(path):
    jpeg = fetch_fresh_jpeg()
    if not jpeg:
        return False
    path.write_bytes(jpeg)
    return True


def camera_alert(photo_of=None, quiet=0, clock=time.monotonic):
    """카메라 위치 알림. photo_of(): 그 카메라가 방금 찍은 사진 경로 (위치가 어떻게 바뀌었는지 보이게).
    한 카메라의 화분 감지기들이 함께 쓴다. quiet초 안의 다음 알림은 같은 일이므로 보내지 않는다."""
    sent = []

    def send(message):
        now = clock()
        if sent and now - sent[-1] < quiet:
            return
        sent[:] = [now]
        notify("camera", message, photo=photo_of() if photo_of else None)
    return send


def pot_watchers(directories, rois, script, extra_env, label, camera, key):
    """한 카메라의 싹 감지기를 화분마다 하나씩 만든다. 돌려주는 값: (감지기들, 화분별 분석 환경 변수 함수들)."""
    watchers, envs = [], []
    tell = camera_alert(lambda: directories[0] / "sprout_last.jpg", quiet=CAMERA_ALERT_QUIET)
    for pot, (directory, roi) in enumerate(zip(directories, rois)):
        def env(pot=pot):
            others = [w.roi() for n, w in enumerate(watchers) if n != pot]
            return dict(extra_env, FARM_SPROUT_ROI=roi_text(watchers[pot].roi()),
                        FARM_OTHER_ROI=roi_text(others[0]) if others else "")
        envs.append(env)
        # 싹 알림에는 알린 때의 사진(sprout_found.jpg)을, 카메라 위치 알림에는 방금 찍은 사진(sprout_last.jpg)을 붙인다
        watchers.append(SproutWatch(directory, check_runner(IMAGE_PYTHON, script, env),
                                    photo_alert(lambda pot=pot: watchers[pot].found), label=label.format(POT_NAMES[pot]),
                                    default_roi=parse_roi(roi), camera=camera, camera_notify=tell,
                                    collect=candidate_collector(key, "sprout", pot)))
    return watchers, envs


def first_seen(watchers):
    """싹이 확인된 감지기의 상태. 없으면 첫 화분의 상태."""
    states = [watcher.status() for watcher in watchers]
    return next((state for state in states if state.get("detected_at")), states[0])


def pot_list(watchers):
    """화분별 상태 (왼쪽부터)."""
    return [dict(watcher.status(), name=name) for name, watcher in zip(POT_NAMES, watchers)]


def webcam_enabled():
    return SPROUT_MINUTES > 0 and bool(WEBCAM_SNAPSHOT_URL)


def bloom_loop():
    """꽃 예상일은 날짜만 보므로 한 시간마다 확인하면 충분하다."""
    while not stop_event.is_set():
        try:
            BLOOM.check(load_plant())
        except Exception:
            log.exception("꽃 예상일 확인 실패")
        stop_event.wait(3600)


def flower_loop():
    """꽃 확인: 시작일부터 사진을 보고 붉은 덩어리를 찾는다. 알림은 예상일 2주 전부터 보낸다.
    확인과 알림이 끝나면 더 보지 않는다."""
    while not stop_event.is_set():
        try:
            plant = load_plant()
            if expected_date(plant.get("started_on"), plant.get("preset")) and not FLOWER.done():
                jpeg = fetch_fresh_jpeg()
                if jpeg:
                    allowed = flower_window_open(plant["started_on"], plant["preset"], datetime.now(KST).date())
                    FLOWER.check(save_temp_jpeg(STATE_DIR / "flower", jpeg), plant["started_on"], may_alert=allowed,
                                 refresh_hours=None if allowed else 24)   # 알림 기간 전에는 기준 사진을 하루마다 새로
        except Exception:
            log.exception("꽃 확인 실패")
        stop_event.wait(FLOWER_MINUTES * 60)


def observed_payload():
    """사진으로 확인된 상태. 웹의 식물 그림이 이것을 우선해서 쓴다."""
    plant = load_plant()
    sprout = first_seen(SPROUTS)
    webcam = first_seen(WEBCAMS)
    flower = FLOWER.status()
    expected = expected_date(plant.get("started_on"), plant.get("preset"))
    # 그림의 "꽃"은 알림 기간에 확인된 꽃만 쓴다 (그 전의 붉은 점은 줄기·잎일 수 있다)
    return {
        "stage": observed_stage(sprout if sprout.get("detected_at") else webcam,   # 어느 카메라든 싹을 봤으면 새싹
                                flower if flower.get("alerted") else None),
        "sprout": dict(sprout, enabled=SPROUT_MINUTES > 0),
        "sprout_webcam": dict(webcam, enabled=webcam_enabled()),
        "flower": dict(flower, enabled=FLOWER_MINUTES > 0),
        "expected": expected.isoformat() if expected else None,
        "window_open": flower_window_open(plant.get("started_on"), plant.get("preset"), datetime.now(KST).date()),
    }


# ---------- 웹 ----------
def history(hours):
    hours = max(1, min(hours, 24 * 14))
    since = int(time.time()) - hours * 3600
    with db_lock:
        rows = DB.execute(
            "SELECT ts, light_raw, water_raw, water_low, temp_c, humidity_pct, soil_raw, soil_pct, soil2_raw, soil2_pct FROM readings"
            " WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    step = max(1, len(rows) // 1500)   # 그래프용으로 1500점 안쪽으로 줄인다
    keys = ["ts", "light", "water", "water_low", "temp", "humidity", "soil", "soil_pct", "soil2", "soil2_pct"]
    return [dict(zip(keys, row)) for row in rows[::step]]


def events(limit):
    with db_lock:
        rows = DB.execute("SELECT ts, kind, message FROM events ORDER BY ts DESC LIMIT ?",
                          (max(1, min(limit, 200)),)).fetchall()
    return [{"time": kst(ts), "kind": kind, "message": message} for ts, kind, message in rows]


class Handler(BaseHTTPRequestHandler):
    server_version = "SmartFarmGateway/1"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        try:
            if url.path in ("/", "/index.html"):
                self.send_html("dashboard.html")
            elif url.path in ("/timelapse", "/timelapse/"):
                self.send_html("timelapse.html")
            elif url.path == "/api/latest":
                self.send_json(MONITOR.snapshot())
            elif url.path == "/api/history":
                self.send_json(history(int(query.get("hours", ["24"])[0])))
            elif url.path == "/api/events":
                self.send_json(events(int(query.get("limit", ["20"])[0])))
            elif url.path == "/api/plant":
                self.send_json(load_plant())
            elif url.path == "/api/camera.jpg":
                self.send_camera()
            elif url.path == "/api/webcam.mjpg":
                self.send_webcam_stream()
            elif url.path == "/api/camera/status":
                self.send_json(camera_status())
            elif url.path == "/api/light":
                self.send_json(LIGHT.snapshot())
            elif url.path == "/api/timelapse":
                self.send_json(TIMELAPSE.status())
            elif url.path == "/api/timelapse/frames":
                day = query.get("day", [""])[0] or None
                self.send_json(TIMELAPSE.frames(day))
            elif url.path == "/api/timelapse/webcam":
                status = WEBCAM_TIMELAPSE.status()
                status["enabled"] = webcam_timelapse_enabled()
                self.send_json(status)
            elif url.path == "/api/timelapse/webcam/frames":
                day = query.get("day", [""])[0] or None
                self.send_json(WEBCAM_TIMELAPSE.frames(day))
            elif url.path.startswith("/api/timelapse/webcam/file/"):
                name = urllib.parse.unquote(url.path[len("/api/timelapse/webcam/file/"):])
                path = WEBCAM_TIMELAPSE.frame_path(name)
                if path is None:
                    self.send_json({"error": "없는 사진이에요"}, 404)
                else:
                    self.send_bytes(path.read_bytes(), "image/jpeg", "public, max-age=86400")
            elif url.path.startswith("/api/timelapse/file/"):
                name = urllib.parse.unquote(url.path[len("/api/timelapse/file/"):])
                path = TIMELAPSE.frame_path(name)
                if path is None:
                    self.send_json({"error": "없는 사진이에요"}, 404)
                else:
                    self.send_bytes(path.read_bytes(), "image/jpeg", "public, max-age=86400")
            elif url.path == "/api/pot-zero":
                self.send_json(POTZERO.status(query.get("at", [""])[0] or None))
            elif url.path == "/api/pot-zero/live.jpg":
                self.send_pot_live()
            elif url.path.startswith("/api/timelapse/aligned/"):
                name = urllib.parse.unquote(url.path[len("/api/timelapse/aligned/"):])
                path = TIMELAPSE.frame_path(name)
                body = ALIGNED.frame(path) if path is not None else None
                if path is None:
                    self.send_json({"error": "없는 사진이에요"}, 404)
                elif body is None:
                    self.send_json({"error": "사진을 맞추지 못했어요"}, 503)
                else:
                    self.send_bytes(body, "image/jpeg", "no-cache")      # 옛 영점을 나중에 고치면 달라질 수 있어 매번 확인한다
            elif url.path in ("/aim", "/aim/"):
                self.send_html("aim.html")
            elif url.path in ("/api/aim", "/api/aim/measure"):
                name = query.get("camera", [""])[0]
                find = query.get("find", [""])[0] == "1"
                self.send_json(AIM.status(name) if url.path == "/api/aim" else AIM.measure(name, find))
            elif url.path == "/api/aim/frame.jpg":
                body = AIM.frame(query.get("camera", [""])[0])
                if body:
                    self.send_bytes(body, "image/jpeg", "no-store")
                else:
                    self.send_json({"error": "카메라 사진을 가져오지 못했어요"}, 503)
            elif url.path == "/api/observed":
                self.send_json(observed_payload())
            elif url.path == "/api/bloom":
                self.send_json(BLOOM.status(load_plant()))
            elif url.path == "/api/sprout":
                self.send_json(dict(first_seen(SPROUTS), enabled=SPROUT_MINUTES > 0, every_minutes=SPROUT_MINUTES,
                                    pots=pot_list(SPROUTS),
                                    webcam=dict(first_seen(WEBCAMS), enabled=webcam_enabled(), pots=pot_list(WEBCAMS))))
            else:
                self.send_json({"error": "없는 주소예요"}, 404)
        except ValueError as exc:
            message = str(exc) if re.search(r"[가-힣]", str(exc)) else "숫자를 확인해 주세요"
            self.send_json({"error": message}, 400)

    def send_bytes(self, body, content_type, cache):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, filename):
        self.send_bytes((HERE / filename).read_bytes(), "text/html; charset=utf-8", "no-store")

    def send_camera(self):
        if not CAMERA_SNAPSHOT_URL:
            self.send_json({"error": "카메라를 설정하지 않았어요"}, 404)
            return
        try:
            with urllib.request.urlopen(CAMERA_SNAPSHOT_URL, timeout=8) as response:
                kind = response.headers.get("Content-Type", "")
                body = response.read(CAMERA_MAX_BYTES + 1)
            if not kind.startswith("image/") or len(body) > CAMERA_MAX_BYTES or not body:
                raise ValueError("사진이 아니에요")
        except Exception:
            self.send_json({"error": "카메라 사진을 가져오지 못했어요"}, 503)
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_pot_live(self):
        """지금 아이폰 사진을 지금 영점으로 맞춰 자른 것 (저장하지 않는다)."""
        if not CAMERA_SNAPSHOT_URL:
            self.send_json({"error": "카메라를 설정하지 않았어요"}, 404)
            return
        try:
            with urllib.request.urlopen(CAMERA_SNAPSHOT_URL, timeout=8) as response:
                body = response.read(CAMERA_MAX_BYTES + 1)
            if len(body) > CAMERA_MAX_BYTES or not is_jpeg(body):
                raise ValueError("사진이 아니에요")
        except Exception:
            self.send_json({"error": "카메라 사진을 가져오지 못했어요"}, 503)
            return
        aligned = ALIGNED.live(body, STATE_DIR / "pot_zero_aligned")
        if aligned is None:
            self.send_json({"error": "사진을 맞추지 못했어요"}, 503)
        else:
            self.send_bytes(aligned, "image/jpeg", "no-store")

    def send_webcam_stream(self):
        """위쪽 웹캠 MJPEG를 그대로 이어 보낸다. 화면이 끊기면 여기서도 끊긴다."""
        url = webcam_stream_url()
        if not url:
            self.send_json({"error": "웹캠을 설정하지 않았어요"}, 404)
            return
        try:
            upstream = urllib.request.urlopen(url, timeout=20)
        except Exception:
            self.send_json({"error": "웹캠 영상을 가져오지 못했어요"}, 503)
            return
        kind = upstream.headers.get("Content-Type", "")
        if getattr(upstream, "status", 200) != 200 or not kind.startswith("multipart/"):
            upstream.close()
            self.send_json({"error": "웹캠 영상을 가져오지 못했어요"}, 503)
            return
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            while not stop_event.is_set():
                chunk = upstream.read(16384)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass
        finally:
            upstream.close()

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        handlers = {
            "/api/plant": self.post_plant,
            "/api/light/schedule": lambda body: LIGHT.set_schedule(body),
            "/api/light/switch": lambda body: LIGHT.switch(body.get("on") if isinstance(body, dict) else None),
            "/api/sprout/reset": self.post_sprout_reset,
            "/api/aim": lambda body: AIM.save(body),
            "/api/pot-zero": self.post_pot_zero,
        }
        if path not in handlers:
            self.send_json({"error": "없는 주소예요"}, 404)
            return
        # JSON만 받는다. 다른 사이트의 폼이 몰래 보내는 요청을 막는다.
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            self.send_json({"error": "JSON으로 보내 주세요"}, 415)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 < length <= 4096:
            self.send_json({"error": "내용이 없거나 너무 길어요"}, 400)
            return
        try:
            result = handlers[path](json.loads(self.rfile.read(length).decode("utf-8")))
        except ValueError as exc:
            message = str(exc) if re.search(r"[가-힣]", str(exc)) else "형식이 잘못됐어요"
            self.send_json({"error": message}, 400)
            return
        self.send_json(result)

    def post_plant(self, body):
        plant = validate_plant(body)
        before = load_plant()
        save_plant(plant)
        if (before["preset"], before["name"], before["started_on"]) != (plant["preset"], plant["name"], plant["started_on"]):
            started = plant["started_on"] or "시작일 미정"
            notify("plant", "키우는 식물을 바꿨어요: {} ({})".format(plant["name"], started))
        if before["started_on"] != plant["started_on"]:
            for watcher in (*SPROUTS, *WEBCAMS, FLOWER):     # 새로 심었으면 싹 감지도 처음부터
                watcher.reset(plant["started_on"])
        BLOOM.check(plant)
        return plant

    def post_pot_zero(self, body):
        if not isinstance(body, dict):
            raise ValueError("{\"dx\": 0, \"dy\": 0} 형식으로 보내 주세요")
        return POTZERO.set(body.get("dx"), body.get("dy"), body.get("effective_from"), body.get("ref"), body.get("pots"))

    def post_sprout_reset(self, body):
        if body != {"confirm": True}:
            raise ValueError("{\"confirm\": true} 로 보내 주세요")
        started_on = load_plant()["started_on"]
        for watcher in (*WEBCAMS, *SPROUTS):
            watcher.reset(started_on)
        result = dict(first_seen(SPROUTS), pots=pot_list(SPROUTS))
        SPROUT_WAKE.set()
        WEBCAM_WAKE.set()
        return result


def main():
    global DB, MONITOR, LIGHT, TIMELAPSE, WEBCAM_TIMELAPSE, SPROUTS, WEBCAMS, WEBCAM_STACKS, BLOOM, FLOWER, AIM, DATASET, POTZERO, ALIGNED
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    DB = db_connect()
    MONITOR = Monitor()
    MONITOR.start()
    plug_env = {k: ENV[k] for k in ("FARM_TAPO_HOST", "FARM_TAPO_ENV", "FARM_TAPO_MODEL") if k in ENV}
    LIGHT = LightController(LIGHT_PATH, command_runner(PLUG_PYTHON, PLUG_SCRIPT, plug_env), notify, configured=bool(TAPO_HOST))
    threading.Thread(target=light_loop, name="farm-light", daemon=True).start()
    if DATASET_ENABLED:
        DATASET = Dataset(STATE_DIR / "dataset", HERE)
        threading.Thread(target=dataset_loop, name="farm-dataset", daemon=True).start()
    TIMELAPSE = Saver(TIMELAPSE_DIR, TIMELAPSE_MINUTES)
    WEBCAM_TIMELAPSE = Saver(WEBCAM_TIMELAPSE_DIR, TIMELAPSE_MINUTES)
    threading.Thread(target=timelapse_loop, name="farm-timelapse", daemon=True).start()
    # 화분 영점: 대시보드에서 잡은 위치를 저장하고, 그 위치로 맞춘 사진을 만든다 (pot_zero.py)
    POTZERO = PotZero(STATE_DIR / "pot_zero.json")
    ALIGNED = AlignedFrames(POTZERO, STATE_DIR / "pot_zero_aligned", crop_runner(IMAGE_PYTHON, str(HERE / "pot_crop.py")))
    script = str(HERE / "sprout_check.py")
    # 왼쪽 화분은 예전 폴더를 그대로 쓰고, 오른쪽 화분은 그 안의 pot2에 둔다
    SPROUTS, phone_envs = pot_watchers((STATE_DIR, STATE_DIR / "pot2"), PHONE_ROIS, script,
                                       {"FARM_GREEN_BLOB_RATIO": IPHONE_BLOB_RATIO},
                                       "{}에 싹이 난 것 같아요", "아이폰 카메라", "iphone")
    WEBCAMS, webcam_envs = pot_watchers((STATE_DIR / "sprout_cam", STATE_DIR / "sprout_cam" / "pot2"), WEBCAM_ROIS, script,
                                        {"FARM_GREEN_BLOB_MIN": WEBCAM_BLOB_MIN, "FARM_GREEN_BLOB_RATIO": WEBCAM_BLOB_RATIO},
                                        "위쪽 웹캠: {}에 싹이 난 것 같아 보여요", "위쪽 웹캠", "webcam")
    WEBCAM_STACKS = [stack_runner(IMAGE_PYTHON, script, env) for env in webcam_envs]

    def flower_env():
        # 꽃을 찾는 영역은 아이폰의 흙 영역에서 따라 만든다 (FARM_BLOOM_ROI를 적으면 그것을 쓴다)
        env = {"FARM_SPROUT_ROI": roi_text(FLOWER.roi())}
        if ENV.get("FARM_BLOOM_ROI"):
            env["FARM_BLOOM_ROI"] = ENV["FARM_BLOOM_ROI"]
        return env

    FLOWER = SproutWatch(STATE_DIR / "flower", check_runner(IMAGE_PYTHON, script, flower_env, extra_args=("--red",)),
                         photo_alert(lambda: FLOWER.found), kind="flower", label="꽃이 핀 것 같아요", default_roi=parse_roi(PHONE_ROIS[0]), camera="아이폰 카메라",
                         collect=candidate_collector("iphone", "flower"),
                         # 카메라 위치 알림은 싹 감지기가 맡는다 (같은 카메라를 두 감지기가 보니 같은 알림이 두 번 나가지 않게)
                         camera_notify=None)

    # 조준 화면은 카메라와 화분의 짝마다 하나씩이다: webcam, webcam2, iphone, iphone2 (2가 오른쪽 화분).
    # 웹캠 자동 찾기는 화분이 하나일 때만 맞으므로 쓰지 않는다
    cameras = []
    for key, title, watchers, envs, preview, wake in (("webcam", "위쪽 웹캠", WEBCAMS, webcam_envs, webcam_preview, WEBCAM_WAKE),
                                                      ("iphone", "아이폰", SPROUTS, phone_envs, iphone_preview, SPROUT_WAKE)):
        for pot, watcher in enumerate(watchers):
            follow = [FLOWER] if key == "iphone" and pot == 0 else []     # 꽃은 왼쪽 화분 영역을 따라간다
            cameras.append(Camera(key + ("" if pot == 0 else str(pot + 1)), "{} · {}".format(title, POT_NAMES[pot]),
                                  [watcher] + follow, preview, locate_runner(IMAGE_PYTHON, script, envs[pot]),
                                  auto=False, wake=wake))
    AIM = Aim(STATE_DIR / "aim", cameras)
    if SPROUT_MINUTES > 0:
        threading.Thread(target=sprout_loop, name="farm-sprout", daemon=True).start()
    if webcam_enabled():
        threading.Thread(target=webcam_loop, name="farm-webcam", daemon=True).start()
    if FLOWER_MINUTES > 0:
        threading.Thread(target=flower_loop, name="farm-flower", daemon=True).start()
    BLOOM = BloomAlarm(STATE_DIR / "bloom.json", notify)
    threading.Thread(target=bloom_loop, name="farm-bloom", daemon=True).start()
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    server.daemon_threads = True

    def shutdown(*_):
        stop_event.set()
        SPROUT_WAKE.set()
        WEBCAM_WAKE.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    log.info("시작: %s 를 %d초마다 읽음, 웹 http://%s:%d/ , Telegram %s, 조명 플러그 %s, 타임랩스 %d분, 웹캠 타임랩스 %s",
             FARM_URL, POLL_SECONDS, LISTEN_HOST, LISTEN_PORT, "켜짐" if TG_TOKEN and TG_CHAT else "꺼짐",
             "설정됨" if TAPO_HOST else "미설정", TIMELAPSE_MINUTES,
             "켜짐" if webcam_timelapse_enabled() else "꺼짐")
    log.info("싹 감지: %s, 위쪽 웹캠 %s", "{}분마다".format(SPROUT_MINUTES) if SPROUT_MINUTES > 0 else "꺼짐",
             "켜짐" if webcam_enabled() else "꺼짐")
    try:
        server.serve_forever()
    finally:
        stop_event.set()
        DB.close()


if __name__ == "__main__":
    main()
