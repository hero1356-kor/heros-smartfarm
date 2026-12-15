"""화재 의심을 알린다. 진짜 화재감지기를 대신하지 않는다 (보조 장치).

두 가지를 본다.
1. 열 (HeatWatch): 온습도 보드의 온도가 너무 높거나 짧은 시간에 확 오르면 알린다.
   기록상 평소는 14.8~25.7°C, 5분 상승폭 최대 3.9°C였다 (2026-12-15까지 2만 건). 기준은 45°C 이상이거나 5분에 7°C 이상 상승.
   2번 연속 읽혀야 알린다. 알린 뒤에도 계속 높으면 5분마다 다시 알리고, 내려가면 해제를 알린다.
2. 불꽃 (FireWatch): 카메라(아이폰, 위쪽 웹캠) 사진을 20초마다 1초 간격으로 3장 받아 fire_check.py(Pillow 필요)로 본다.
   불꽃처럼 깜빡이는 밝은 주황빛이 보이면 "불꽃이 보인 것"으로 센다. 가만히 있는 빨간 전선, 노란 조명 띠는 깜빡임이 없어 세지 않는다.
   - 3번 연속(누적 기준, 한 번 놓치면 1 감소) 보이면 알린다. 사진에는 감지한 자리에 청록 원을 친다.
   - 알린 뒤에도 보이면 2분마다 다시 알린다 (최대 5번). 10분 동안 안 보이면 해제를 알린다.
   - 기준 사진(평소 모습)은 한 시간마다, 그리고 조명이 바뀌었을 때(밝기나 빛 색이 크게 달라짐) 새로 찍는다.
     불꽃이 보이는 동안에는 새로 찍지 않는다 (불꽃이 평소 모습으로 굳어지지 않게).
   - 게이트웨이가 조명 플러그를 켜거나 끄면(예약, 웹, Tapo 앱으로 바뀐 것을 알아챈 때) light_switched()를 부른다.
     카메라가 노출과 색을 다시 맞출 동안(SETTLE_SECONDS) 연기는 세지 않고, 그 뒤 화면을 새 기준 사진으로 삼는다.
     2026-12-15 22:00 조명이 꺼지고 실내등만 남은 화면을 연기로 잘못 본 뒤 넣었다. 화재 잠금으로 끈 때는 하지 않는다.
3. 연기 (FireWatch): 같은 사진으로 화면이 뿌옇게 흐려졌는지도 본다 (fire_check.py의 haze). 20초마다 보고 5번 누적되면(약 100초) 알린다.
   알림 사진은 왼쪽 평소(기준), 오른쪽 지금. 불꽃과 같은 방식으로 다시 알리고 해제한다. 조명이 꺼진 밤에는 못 본다.
   연기를 알리는 중에 화면을 못 보게 되면(어두워짐, 빛 색이 바뀜) 해제하지 않고 그대로 둔다 (못 보는 것은 연기가 걷힌 것이 아니다).
   뿌예지는 중에는 기준 사진을 새로 찍지 않아서 서서히 번지는 연기도 잡는다 (12시간이 지나면 새로 찍는다).
4. 감시 중단: 카메라 사진을 20분 넘게 못 받거나 분석이 계속 실패하면 "화재 감시가 안 돼요"를 한 번 알리고, 다시 되면 알린다.
처음 알림(fire, smoke, fire_heat)이 나가면 게이트웨이가 조명 플러그를 끄고 예약을 막는다 (gateway.fire_notify, light.lock_out).
다시 알림(*_repeat)은 잠그지 않는다. 풀기는 사람이 한다 (/api/fire/unlock). 풀면 acknowledge()로 경보를 처음으로 돌리고 기준 사진을 새로 찍는다.
상태는 메모리에만 둔다 (게이트웨이를 다시 켜면 기준 사진부터 다시 모은다). 기준 사진은 디렉터리에 있어 그대로 쓴다.
"""

import json
import logging
import os
import shutil
import subprocess
import time
from collections import deque

log = logging.getLogger("farm")

CONFIRM = 3                 # 불꽃을 몇 번 봐야 알리는지
REPEAT_SECONDS = 120        # 계속 보이면 다시 알리는 간격
MAX_REPEATS = 5             # 처음 알림 말고 다시 알리는 최대 횟수
CLEAR_SECONDS = 600         # 이만큼 안 보이면 해제
BASELINE_HOURS = 1          # 기준 사진을 새로 찍는 간격
BASELINE_MAX_HOURS = 12     # 뿌예지는 중이라 미룬 경우에도 이만큼 지나면 새로 (식물이 자라고 물건이 옮겨져 낡은 기준이 되므로)
BLIND_SECONDS = 1200        # 이만큼 카메라를 못 보면 "감시가 멈췄다"고 알린다 (카메라가 끊기면 불도 연기도 못 보므로)
SMOKE_CONFIRM = 5           # 뿌옇게 보이는 것을 몇 번 봐야 알리는지 (20초 간격이면 100초쯤). 손·종이가 잠깐 가리는 것을 거른다
HAZE_HOLD = 0.15            # 뿌옇게 흐린 정도가 이 이상이면 기준 사진을 새로 찍지 않는다 (서서히 번지는 연기가 평소가 되지 않게)
SETTLE_SECONDS = 60         # 조명이 바뀐 뒤 카메라가 노출과 색을 다시 맞출 때까지 기다리는 시간

HEAT_ABSOLUTE_C = 45.0      # 이 온도 이상이면 열 이상
HEAT_RISE_C = 7.0           # 5분 안에 이만큼 올랐으면 열 이상
HEAT_WINDOW_SECONDS = 300
HEAT_CONFIRM = 2            # 연속 몇 번 읽혀야 알리는지
HEAT_CLEAR_C = 40.0         # 이 아래로 내려오고 상승도 멈추면 해제
HEAT_REPEAT_SECONDS = 300


def _minutes(seconds):
    return max(1, round(seconds / 60))


def fire_runner(python, script, extra_env=None, timeout=60):
    """fire_check.py를 실행해 결과 dict를 돌려주는 함수를 만든다. frames: 사진 경로들, baseline: 기준 사진 경로 또는 None."""
    def run(frames, baseline):
        args = [python, script] + (["--baseline", str(baseline)] if baseline else []) + [str(f) for f in frames]
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                                  env=dict(os.environ, **(extra_env or {})))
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


def mark_runner(python, script, timeout=60):
    """fire_check.py --mark를 실행해 불꽃 자리에 원을 친 사진을 만드는 함수. 만들었으면 True."""
    def draw(photo, out, boxes):
        args = [python, script, "--mark", str(out), str(photo)] + [",".join(str(v) for v in box) for box in boxes]
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
            return json.loads([line for line in done.stdout.splitlines() if line.strip()][-1]).get("ok") is True
        except (subprocess.TimeoutExpired, OSError, IndexError, ValueError, AttributeError):
            return False
    return draw


def compare_runner(python, script, timeout=60):
    """fire_check.py --compare를 실행해 평소·지금을 나란히 붙인 사진을 만드는 함수. 만들었으면 True."""
    def draw(base, now, out):
        args = [python, script, "--compare", str(out), str(base), str(now)]
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
            return json.loads([line for line in done.stdout.splitlines() if line.strip()][-1]).get("ok") is True
        except (subprocess.TimeoutExpired, OSError, IndexError, ValueError, AttributeError):
            return False
    return draw


class _Alarm:
    """보였는지(seen)를 받아 알릴 때를 정한다. 누적 방식: 보이면 +1, 못 보면 -1 (0 아래로는 안 간다).
    update()가 돌려주는 값: "first"(처음 알림), "repeat"(계속돼서 다시), "clear"(해제), 아니면 None."""

    def __init__(self, confirm):
        self.confirm = confirm
        self.streak = 0
        self.alerting = False
        self.alerts = 0
        self.last_alert = None
        self.first_seen = None
        self.last_seen = None

    def update(self, seen, now):
        if seen:
            self.streak += 1
            self.last_seen = now
            self.first_seen = self.first_seen or now
        else:
            self.streak = max(0, self.streak - 1)
            if not self.alerting and self.streak == 0:
                self.first_seen = None
        if seen and self.streak >= self.confirm:
            if not self.alerting:
                self.alerting, self.alerts, self.last_alert = True, 0, now
                return "first"
            if now - self.last_alert >= REPEAT_SECONDS and self.alerts < MAX_REPEATS:
                self.alerts += 1
                self.last_alert = now
                return "repeat"
        elif self.alerting and not seen and self.last_seen is not None and now - self.last_seen >= CLEAR_SECONDS:
            self.alerting, self.streak, self.first_seen = False, 0, None
            return "clear"
        return None


class FireWatch:
    """한 카메라의 불꽃과 연기 감시. check(frames)를 20초마다 부른다. notify(kind, message, photo=경로)로 알린다.
    comparer(평소 사진, 지금 사진, 저장할 곳): 연기 알림에 붙일 나란히 비교 사진을 만든다 (없으면 지금 사진만)."""

    def __init__(self, directory, runner, marker, notify, label, clock=time.time, comparer=None):
        self.directory = directory
        self.runner = runner
        self.marker = marker
        self.comparer = comparer
        self.notify = notify
        self.label = label
        self.clock = clock
        self.flame = _Alarm(CONFIRM)
        self.smoke = _Alarm(SMOKE_CONFIRM)
        self.baseline_at = None
        self.last = {}
        self.errors = 0
        self.boxes = []
        self.haze_score = None
        self.started = clock()
        self.last_ok_at = None
        self.blind = False
        self.miss_reason = ""
        self.relearn_at = None      # 이 시각이 지나면 화면을 새 기준 사진으로 삼는다 (그 전까지 연기는 세지 않는다)
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.baseline_path.exists():
            self.baseline_at = self.baseline_path.stat().st_mtime

    @property
    def baseline_path(self):
        return self.directory / "baseline.jpg"

    def _adopt_baseline(self, frame, now):
        tmp = self.directory / "baseline.jpg.tmp"
        shutil.copyfile(frame, tmp)
        os.replace(tmp, self.baseline_path)
        self.baseline_at = now

    def _photo(self, frame):
        """불꽃 알림에 붙일 사진: 마지막 사진에 불꽃 자리를 원으로 친 것. 못 치면 원래 사진."""
        saved = self.directory / "last.jpg"
        shutil.copyfile(frame, saved)
        out = self.directory / "alert.jpg"
        return out if self.boxes and self.marker(saved, out, self.boxes) else saved

    def _compare_photo(self, frame):
        """연기 알림에 붙일 사진: 왼쪽 평소(기준), 오른쪽 지금. 못 만들면 지금 사진만."""
        saved = self.directory / "last.jpg"
        shutil.copyfile(frame, saved)
        out = self.directory / "alert_smoke.jpg"
        if self.comparer and self.baseline_path.exists() and self.comparer(self.baseline_path, saved, out):
            return out
        return saved

    def check(self, frames):
        """사진 여러 장(경로)을 보고 상태를 갱신한다. 돌려주는 값: 이번 분석 결과."""
        now = self.clock()
        baseline = self.baseline_path if self.baseline_path.exists() else None
        result = self.runner(frames, baseline)
        self.last = dict(result, at=now)
        if not result.get("ok"):
            self.errors += 1
            self.miss_reason = str(result.get("error") or "사진 분석에 실패해요")
            self._watchdog(now)
            return result
        self.errors = 0
        self.last_ok_at = now
        if self.blind:
            self.blind = False
            self.notify("fire_blind_clear", "{} 화재 감시가 다시 돼요.".format(self.label))
        flame, smoke = bool(result.get("flame")), bool(result.get("smoke"))
        haze = result.get("haze") or {}
        settling = self.relearn_at is not None
        if settling:                # 조명이 막 바뀌어 지난 기준 사진과 비교할 수 없다
            smoke, haze = False, dict(haze, evaluated=False, skip="settling")
        self.haze_score = haze.get("score") if haze.get("evaluated") else None
        if flame:
            self.boxes = [blob["at"] for blob in result.get("blobs") or [] if blob.get("at")]
        flame_event = self.flame.update(flame, now)
        smoke_event = None
        if haze.get("evaluated") or not self.smoke.alerting:
            smoke_event = self.smoke.update(smoke, now)
        else:       # 연기를 알리는 중에 못 보게 되면(어두워짐, 빛 색이 바뀜) 해제하지 않고, 다시 보인 뒤 10분 동안 맑아야 해제한다
            self.smoke.last_seen = now
        if settling:
            if now >= self.relearn_at and not flame and not self.flame.alerting:
                self._adopt_baseline(frames[-1], now)
                self.relearn_at = None
        else:
            self._baseline(frames[-1], now, result, flame, smoke)
        if flame_event:
            self._flame_alert(flame_event, frames[-1], now)
        if smoke_event:
            self._smoke_alert(smoke_event, frames[-1], now)
        return result

    def light_switched(self, on=None):
        """게이트웨이가 조명 플러그가 켜지거나 꺼진 것을 알린다. 카메라가 노출과 색을 다시 맞출 동안 연기는 세지 않고,
        SETTLE_SECONDS 뒤 화면을 새 기준 사진으로 삼는다. 불꽃이나 연기를 알리는 중이면 하지 않는다 (지금 모습이 평소가 되지 않게).
        돌려주는 값: 새로 찍기로 했으면 True."""
        if self.flame.alerting or self.smoke.alerting:
            return False
        self.relearn_at = self.clock() + SETTLE_SECONDS
        return True

    def acknowledge(self):
        """사람이 확인하고 화재 잠금을 풀었다. 경보를 처음으로 돌리고, SETTLE_SECONDS 뒤 화면을 새 기준 사진으로 삼는다
        (잠금을 풀면 조명 예약이 다시 적용돼 화면이 또 바뀔 수 있다)."""
        self.flame = _Alarm(CONFIRM)
        self.smoke = _Alarm(SMOKE_CONFIRM)
        self.boxes = []
        self.relearn_at = self.clock() + SETTLE_SECONDS

    def missed(self, reason):
        """카메라 사진을 받지 못한 때. 오래 이어지면 감시가 멈췄다고 알린다."""
        self.miss_reason = reason
        self._watchdog(self.clock())

    def _watchdog(self, now):
        since = self.last_ok_at if self.last_ok_at is not None else self.started
        if not self.blind and now - since >= BLIND_SECONDS:
            self.blind = True
            self.notify("fire_blind", "{} 화재 감시가 {}분째 안 돼요 ({}). 이 카메라로는 불꽃도 연기도 못 보니 카메라와 연결을 확인해 주세요."
                        .format(self.label, _minutes(now - since), self.miss_reason))

    def _baseline(self, frame, now, result, flame, smoke):
        """기준 사진(평소 모습)을 새로 찍을지. 불꽃이나 연기가 보이는 동안은 찍지 않는다 (평소 모습으로 굳어지지 않게)."""
        if flame or smoke or self.smoke.alerting:
            return
        age = None if self.baseline_at is None else now - self.baseline_at
        hazy = (self.haze_score or 0) >= HAZE_HOLD or self.smoke.streak > 0   # 뿌예지는 중이면 한 시간이 지나도 그대로 둔다
        # 조명이 켜지고 꺼져도 새로 찍지만, 뿌예지는 중이면 아니다 (연기가 어두운 화면을 밝혀서 조명이 바뀐 것처럼 보일 수 있다)
        if (age is None or not self.baseline_path.exists() or (result.get("light_changed") and not hazy)
                or (age >= BASELINE_HOURS * 3600 and not hazy) or age >= BASELINE_MAX_HOURS * 3600):
            self._adopt_baseline(frame, now)

    def _flame_alert(self, event, frame, now):
        if event == "first":
            self.notify("fire", "화재 의심! {}에서 불꽃처럼 깜빡이는 밝은 주황빛이 보여요. 사진을 바로 확인해 주세요. "
                                "진짜 불이면 전원부터 뽑고 119에 신고하세요. (자동 감지라 오탐일 수 있어요)".format(self.label),
                        photo=self._photo(frame))
        elif event == "repeat":
            self.notify("fire_repeat", "화재 의심이 계속돼요 ({}분째): {}에서 불꽃 같은 빛이 보여요. "
                                "사진을 확인하세요.".format(_minutes(now - self.flame.first_seen), self.label),
                        photo=self._photo(frame))
        else:
            self.notify("fire_clear", "{}에서 불꽃 같은 빛이 {}분째 안 보여요. 화재 의심을 해제해요. "
                                      "그래도 직접 한 번 확인해 주세요.".format(self.label, _minutes(CLEAR_SECONDS)))

    def _smoke_alert(self, event, frame, now):
        if event == "first":
            self.notify("smoke", "연기 의심! {}에서 화면이 뿌옇게 흐려졌어요 (평소보다 철망과 물체의 대비가 줄었어요). "
                                 "사진은 왼쪽이 평소, 오른쪽이 지금이에요. 타는 냄새나 연기가 있으면 전원부터 뽑고 119에 신고하세요. "
                                 "(자동 감지라 오탐일 수 있고, 조명이 꺼진 밤에는 못 봐요)".format(self.label),
                        photo=self._compare_photo(frame))
        elif event == "repeat":
            self.notify("smoke_repeat", "연기 의심이 계속돼요 ({}분째): {}이 뿌옇게 보여요. "
                                 "직접 확인하세요.".format(_minutes(now - self.smoke.first_seen), self.label),
                        photo=self._compare_photo(frame))
        else:
            self.notify("smoke_clear", "{}이 다시 선명해졌어요. 연기 의심을 해제해요. "
                                       "그래도 직접 한 번 확인해 주세요.".format(self.label))

    def status(self):
        return {"label": self.label, "alerting": self.flame.alerting, "streak": self.flame.streak, "alerts": self.flame.alerts,
                "first_flame": self.flame.first_seen, "last_flame": self.flame.last_seen, "checked_at": self.last.get("at"),
                "ok": self.last.get("ok") if self.last else None, "error": self.last.get("error"), "errors": self.errors,
                "luma": self.last.get("luma"), "light_changed": self.last.get("light_changed"),
                "tint": self.last.get("tint"), "settling": self.relearn_at is not None,
                "haze_skip": None if self.haze_score is not None else ("settling" if self.relearn_at is not None
                                                                       else (self.last.get("haze") or {}).get("skip")),
                "baseline_at": self.baseline_at, "boxes": self.boxes if self.flame.alerting else [],
                "smoke_alerting": self.smoke.alerting, "smoke_streak": self.smoke.streak, "haze_score": self.haze_score,
                "blind": self.blind, "last_ok_at": self.last_ok_at}


class HeatWatch:
    """온도로 보는 화재 의심. update(temp)를 온도를 읽을 때마다 부른다 (값이 없으면 None)."""

    def __init__(self, notify, clock=time.time, absolute=HEAT_ABSOLUTE_C, rise=HEAT_RISE_C):
        self.notify = notify
        self.clock = clock
        self.absolute = absolute
        self.rise = rise
        self.history = deque()
        self.hot_count = 0
        self.alerting = False
        self.last_alert = None
        self.reason = ""
        self.temp = None

    def update(self, temp):
        now = self.clock()
        if not isinstance(temp, (int, float)) or isinstance(temp, bool):
            return
        self.temp = float(temp)
        self.history.append((now, self.temp))
        while self.history and now - self.history[0][0] > HEAT_WINDOW_SECONDS:
            self.history.popleft()
        lowest = min(value for _, value in self.history)
        rise = self.temp - lowest
        hot = self.temp >= self.absolute
        rising = rise >= self.rise
        self.hot_count = self.hot_count + 1 if hot or rising else 0
        if hot or rising:
            self.reason = ("지금 {:.1f}°C로 기준 {:.0f}°C 이상이에요".format(self.temp, self.absolute) if hot
                           else "{}분 사이 {:.1f}°C 올라 지금 {:.1f}°C예요".format(_minutes(HEAT_WINDOW_SECONDS), rise, self.temp))
        if not self.alerting:
            if self.hot_count >= HEAT_CONFIRM:
                self.alerting, self.last_alert = True, now
                self.notify("fire_heat", "열 이상! 온습도 보드 온도가 {}. 화재 가능성이 있으니 조명, 어댑터, 전원 멀티탭이 "
                                         "뜨겁지 않은지 바로 확인해 주세요.".format(self.reason))
            return
        if self.hot_count:
            if now - self.last_alert >= HEAT_REPEAT_SECONDS:
                self.last_alert = now
                self.notify("fire_heat_repeat", "열 이상이 계속돼요: 온도가 {}. 전원부터 확인하세요.".format(self.reason))
        elif self.temp < HEAT_CLEAR_C:
            self.alerting = False
            self.notify("fire_heat_clear", "온도가 {:.1f}°C로 내려왔어요. 열 이상을 해제해요. "
                                           "그래도 뜨거워진 곳이 없었는지 확인해 주세요.".format(self.temp))

    def status(self):
        return {"alerting": self.alerting, "temp": self.temp, "reason": self.reason if self.alerting else "",
                "absolute_c": self.absolute, "rise_c": self.rise}
