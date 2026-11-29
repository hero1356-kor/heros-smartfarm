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


def check_runner(python, script, extra_env, timeout=60, extra_args=()):
    """sprout_check.py를 실행해 결과 dict를 돌려주는 함수를 만든다. extra_args는 예: ("--red",)."""
    def run(frame, baseline):
        args = [python, script, *extra_args, str(frame)] + ([str(baseline)] if baseline else [])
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
    """움직임 감지식 확인 한 종류(싹 또는 꽃). kind는 알림 종류, label은 알림 문장의 앞부분이다."""

    def __init__(self, directory, runner, notify, now=None, kind="sprout", label="싹이 난 것 같아요"):
        self.kind = kind
        self.label = label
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
        return {"started_on": started_on, "has_baseline": False, "baseline_at": None, "detected_at": None,
                "alerted": False, "zones": [], "streak": 0, "last": None}

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "streak" in data:
                state = dict(self._empty(), **data)
                if state.get("detected_at") and "alerted" not in data:
                    state["alerted"] = True     # 예전 기록은 이미 알린 것으로 본다 (다시 알리지 않게)
                return state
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

    def _baseline_age_hours(self):
        try:
            taken = datetime.strptime(self.state.get("baseline_at") or "", "%Y-%m-%d %H:%M")
        except ValueError:
            return None                     # 언제 찍었는지 모르는 예전 기준 사진
        now = self.now()
        return (now - taken.replace(tzinfo=now.tzinfo)).total_seconds() / 3600

    def check(self, frame, started_on, may_alert=True, refresh_hours=None):
        """frame: 방금 받은 사진 파일. started_on: 지금 식물의 시작일.
        확인은 항상 하고, 알림은 may_alert일 때 한 번만 보낸다 (꽃은 예상일 2주 전부터 알린다).
        refresh_hours를 주면, 아무것도 보이지 않는 밝은 사진으로 기준 사진을 그 시간마다 새로 바꾼다
        (몇 주 사이 카메라 위치, 잎, 빛이 달라져도 비교가 맞게. 꽃은 알림 기간 전까지만 바꾼다).
        한 번 확인된 단계는 되돌리지 않는다."""
        if started_on != self.state.get("started_on"):
            self.reset(started_on)
        with self.lock:
            if self.state["detected_at"]:
                self._alert_if_allowed(may_alert)   # 확인은 끝났고, 알림만 남은 경우
                self._save()
                return self.status()
            baseline = self.baseline if self.state["has_baseline"] and self.baseline.is_file() else None
            result = self.runner(frame, baseline)
            last = {"time": self._stamp(), "ok": result.get("ok") is True}
            if not last["ok"]:
                last["error"] = str(result.get("error") or "알 수 없는 오류")[:200]
                self.state["last"] = last
                self._save()
                return self.status()
            last.update({k: result.get(k) for k in ("bright", "hit_px", "new_px", "blobs")})
            if not isinstance(result.get("bright"), (int, float)) or result["bright"] < BRIGHT_MIN:
                last["skipped"] = "어두워서 건너뜀"
            elif baseline is None:
                self.directory.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(frame, self.baseline)
                self.state["has_baseline"] = True
                self.state["baseline_at"] = self._stamp()
                last["skipped"] = "기준 사진으로 저장"
            else:
                blobs = result.get("blobs") or []
                self.state["streak"] = self.state["streak"] + 1 if blobs else 0
                age = self._baseline_age_hours()
                if refresh_hours and not blobs and (age is None or age >= refresh_hours):
                    shutil.copyfile(frame, self.baseline)
                    self.state["baseline_at"] = self._stamp()
                    last["refreshed"] = "기준 사진을 새로 바꿈"
                if self.state["streak"] >= CONFIRM:
                    zones = []
                    for blob in blobs:
                        if blob.get("zone") not in zones:
                            zones.append(blob.get("zone"))
                    self.state["detected_at"] = self._stamp()
                    self.state["zones"] = zones
                    shutil.copyfile(frame, self.found)
                    self._alert_if_allowed(may_alert)
            self.state["last"] = last
            self._save()
            return self.status()

    def _alert_if_allowed(self, may_alert):
        if self.state.get("alerted") or not may_alert:
            return
        zones = self.state.get("zones") or []
        where = ", ".join(z for z in zones if z) or "화분 안쪽"
        self.state["alerted"] = True
        self.notify(self.kind, "{} (사진 기준 {}). 카메라로 직접 확인해 주세요.".format(self.label, where))

    def done(self):
        """확인도 끝나고 알림도 보냈다. 이후에는 더 보지 않는다."""
        return bool(self.state.get("detected_at")) and bool(self.state.get("alerted"))

    def status(self):
        data = dict(self.state)
        data["confirm"] = CONFIRM
        return data


def observed_stage(sprout_state, flower_state):
    """사진으로 확인된 단계. 꽃이 확인되면 꽃, 싹만 확인되면 새싹, 아무것도 없으면 None (날짜 기준을 쓴다)."""
    if flower_state and flower_state.get("detected_at"):
        return "꽃"
    if sprout_state and sprout_state.get("detected_at"):
        return "새싹"
    return None


def save_temp_jpeg(directory, body):
    """분석용 임시 사진. 매번 같은 파일을 덮어쓴다."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "sprout_last.jpg"
    tmp = directory / "sprout_last.jpg.tmp"
    tmp.write_bytes(body)
    os.replace(tmp, path)
    return path

