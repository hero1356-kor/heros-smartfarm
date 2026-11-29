"""아이폰 카메라 JPEG를 15분마다 한 장 저장한다.

파일 이름은 한국시간 슬롯이다. 15분이면 20261129-201500.jpg 처럼
매시 0, 15, 30, 45분이다. 그 칸에 이미 파일이 있으면 다시 쓰지 않는다.
카메라가 끊긴 칸은 비워 둔다.
"""

import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
DEFAULT_MINUTES = 15
MAX_BYTES = 6 * 1024 * 1024
MIN_BYTES = 1000
# 60을 나누는 간격만 받는다. 그러면 슬롯이 시계의 분에 맞는다.
ALLOWED_MINUTES = (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60)


def interval_minutes(value, default=DEFAULT_MINUTES):
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return default
    return minutes if minutes in ALLOWED_MINUTES else default


def slot_time(dt, minutes):
    """dt가 속한 슬롯의 시작 시각."""
    if dt.tzinfo is None:
        raise ValueError("시간대 없는 시각이에요")
    start = dt.astimezone(KST).replace(second=0, microsecond=0)
    return start.replace(minute=(start.minute // minutes) * minutes)


def slot_name(dt, minutes):
    return slot_time(dt, minutes).strftime("%Y%m%d-%H%M%S")


def is_jpeg(body):
    return (
        isinstance(body, (bytes, bytearray))
        and MIN_BYTES <= len(body) <= MAX_BYTES
        and bytes(body[:2]) == b"\xff\xd8"
    )


class Saver:
    def __init__(self, directory, minutes=DEFAULT_MINUTES, now=None):
        self.directory = Path(directory)
        self.minutes = interval_minutes(minutes)
        self.now = now or (lambda: datetime.now(KST))
        self.last_error = ""
        self._lock = threading.Lock()

    def slot_path(self, dt=None):
        name = slot_name(dt or self.now(), self.minutes) + ".jpg"
        return self.directory / name

    def needs_save(self, dt=None):
        return not self.slot_path(dt).is_file()

    def save(self, jpeg, dt=None):
        """현재 슬롯에 한 장 저장한다. 이미 있거나 사진이 아니면 None."""
        with self._lock:
            if not is_jpeg(jpeg):
                self.last_error = "사진이 아니에요"
                return None
            path = self.slot_path(dt)
            if path.is_file():
                self.last_error = ""
                return None
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(jpeg)
            os.replace(tmp, path)
            self.last_error = ""
            return path

    def status(self):
        with self._lock:
            files = sorted(self.directory.glob("????????-??????.jpg")) if self.directory.is_dir() else []
            today = self.now().astimezone(KST).strftime("%Y%m%d")
            last = files[-1].name if files else None
            return {
                "enabled": True,
                "interval_minutes": self.minutes,
                "last_file": last,
                "saved_today": sum(1 for path in files if path.name.startswith(today)),
                "saved_total": len(files),
                "error": self.last_error,
            }
