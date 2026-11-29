"""싹이 튼 것 같으면 한 번 알린다. 확인은 사람이 사진을 보고 한다.

- 몇 분마다 카메라 사진을 받아 sprout_check.py(Pillow 필요)로 화분 안쪽의 새 초록 점을 센다.
- 시작일 뒤 처음 받은 밝은 사진을 기준 사진으로 둔다. 그 뒤로는 기준과 비교한다 (움직임 감지처럼).
- 새 초록 덩어리가 CONFIRM번 연속으로 보이면 "싹이 난 것 같아요"를 한 번 보내고, 그 뒤로는 검사를 멈춘다.
  손이나 물방울처럼 잠깐 보이는 것은 연속 조건에서 걸러진다.
- 조명이 꺼져 어두운 사진은 건너뛴다 (연속 횟수는 그대로 둔다).
- 시작일이 바뀌거나 /api/sprout/reset 을 부르면 처음부터 다시 본다.
- 상태는 state/sprout.json, 기준 사진은 state/sprout_baseline.jpg, 알린 때의 사진은 state/sprout_found.jpg.
"""

import json
import os
import shutil
import subprocess
import threading
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
CONFIRM = 3            # 연속 몇 번 보여야 알리는지
BRIGHT_MIN = 40        # 화분 영역 평균 밝기가 이보다 낮으면 조명이 꺼진 것으로 보고 건너뛴다


def check_runner(python, script, extra_env, timeout=60):
    """sprout_check.py를 실행해 결과 dict를 돌려주는 함수를 만든다."""
    def run(frame, baseline):
        args = [python, script, str(frame)] + ([str(baseline)] if baseline else [])
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                                  env=dict(os.environ, **extra_env))
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "사진 분석 시간이 지났어요"}
        except OSError:
            return {"ok": False, "error": "사진 분석 프로그램을 실행하지 못했어요"}
        lines = [line for line in done.stdout.splitlines() if line.strip()]
        try:
            result = json.loads(lines[-1])
            if isinstance(result, dict) and isinstance(result.get("ok"), bool):
                return result
        except (IndexError, ValueError):
            pass
        return {"ok": False, "error": "사진 분석 프로그램이 결과를 내지 않았어요"}
    return run


class SproutWatch:
    def __init__(self, directory, runner, notify, now=None):
        self.directory = directory
        self.path = directory / "sprout.json"
        self.baseline = directory / "sprout_baseline.jpg"
        self.found = directory / "sprout_found.jpg"
        self.runner = runner
        self.notify = notify
        self.now = now or (lambda: datetime.now(KST))
        self.lock = threading.Lock()
        self.state = self._load()

    @staticmethod
    def _empty(started_on=None):
        return {"started_on": started_on, "has_baseline": False, "detected_at": None, "zones": [],
                "streak": 0, "last": None}

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "streak" in data:
                return dict(self._empty(), **data)
        except (OSError, ValueError):
            pass
        return self._empty()

    def _save(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def _stamp(self):
        return self.now().strftime("%Y-%m-%d %H:%M")

    def reset(self, started_on=None):
        with self.lock:
            for path in (self.baseline, self.found):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            self.state = self._empty(started_on)
            self._save()
            return self.status()

    def detected(self):
        return bool(self.state.get("detected_at"))

    def check(self, frame, started_on):
        """frame: 방금 받은 사진 파일. started_on: 지금 식물의 시작일."""
        if started_on != self.state.get("started_on"):
            self.reset(started_on)
        with self.lock:
            if self.state["detected_at"]:
                return self.status()
            baseline = self.baseline if self.state["has_baseline"] and self.baseline.is_file() else None
            result = self.runner(frame, baseline)
            last = {"time": self._stamp(), "ok": result.get("ok") is True}
            if not last["ok"]:
                last["error"] = str(result.get("error") or "알 수 없는 오류")[:200]
                self.state["last"] = last
                self._save()
                return self.status()
            last.update({k: result.get(k) for k in ("bright", "green_px", "new_px", "blobs")})
            if not isinstance(result.get("bright"), (int, float)) or result["bright"] < BRIGHT_MIN:
                last["skipped"] = "어두워서 건너뜀"
            elif baseline is None:
                self.directory.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(frame, self.baseline)
                self.state["has_baseline"] = True
                last["skipped"] = "기준 사진으로 저장"
            else:
                blobs = result.get("blobs") or []
                self.state["streak"] = self.state["streak"] + 1 if blobs else 0
                if self.state["streak"] >= CONFIRM:
                    zones = []
                    for blob in blobs:
                        if blob.get("zone") not in zones:
                            zones.append(blob.get("zone"))
                    self.state["detected_at"] = self._stamp()
                    self.state["zones"] = zones
                    shutil.copyfile(frame, self.found)
                    where = ", ".join(z for z in zones if z) or "화분 안쪽"
                    self.notify("sprout", "싹이 난 것 같아요 (사진 기준 {}). 카메라로 직접 확인해 주세요.".format(where))
            self.state["last"] = last
            self._save()
            return self.status()

    def status(self):
        data = dict(self.state)
        data["confirm"] = CONFIRM
        return data


def save_temp_jpeg(directory, body):
    """분석용 임시 사진. 매번 같은 파일을 덮어쓴다."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "sprout_last.jpg"
    tmp = directory / "sprout_last.jpg.tmp"
    tmp.write_bytes(body)
    os.replace(tmp, path)
    return path

