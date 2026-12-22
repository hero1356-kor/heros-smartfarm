"""싹이 튼 것 같으면 한 번 알린다. 확인은 사람이 사진을 보고 한다.

- 몇 분마다 카메라 사진을 받아 sprout_check.py(Pillow 필요)로 화분 안쪽의 새 초록 점을 센다.
- 시작일 뒤 처음 받은 밝은 사진을 기준 사진으로 둔다. 그 뒤로는 기준과 비교한다 (움직임 감지처럼).
- 같은 자리의 새 초록 덩어리가 CONFIRM번 연속으로 보이면 "싹이 난 것 같아요"를 한 번 보내고, 그 뒤로는 싹을 더 세지 않는다.
  손이나 물방울처럼 잠깐 보이는 것은 연속 조건에서 걸러진다.
- 조명이 꺼져 어두운 사진은 건너뛴다 (연속 횟수는 그대로 둔다).
- 시작일이 바뀌거나 /api/sprout/reset 을 부르면 처음부터 다시 본다.
- 상태는 state/sprout.json, 기준 사진은 state/sprout_baseline.jpg, 알린 때의 사진은 state/sprout_found.jpg.
- 카메라가 옮겨지면(화분 밖 장면이 기준과 달라지면) 감지를 멈추고 영역을 다시 맞춘다.
  웹캠은 화분을 스스로 찾아 두 번 같은 자리면 그 영역을 쓴다. 못 찾거나 아이폰이면 조준 화면(/aim)에서 지정해 달라고 알린다.
  영역이 바뀌면 기준 사진을 새로 찍는다. 카메라가 원래 자리로 돌아오면 그대로 이어 간다.
  싹을 알린 뒤에도 카메라가 옮겨졌는지는 계속 본다. 그때는 위치 알림만 보내고, 싹 확인 결과는 그대로 둔다.
- 위쪽 웹캠은 어두워서 사진 여러 장을 합친 뒤 같은 방법으로 본다 (state/sprout_cam/). 한 장씩 보면 노이즈가 싹처럼 잡힌다.
"""

import json
import logging
import math
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
log = logging.getLogger("farm")
CONFIRM = 3            # 연속 몇 번 보여야 알리는지
BRIGHT_MIN = 25        # 화분 영역 평균 밝기가 이보다 낮으면 조명이 꺼진 것으로 보고 건너뛴다 (12/13 바질 화분: 켬 38~91, 끔 약 0.5.
                       # 웹캠 합친 사진은 꺼지면 18 아래로 남으므로 그보다 높아야 한다)
NEAR = 0.012           # 두 상자가 이 여유(사진 크기 비율) 안에서 닿으면 같은 자리 (조금 흔들리거나 자란 것)
STACK_FRAMES = 8       # 웹캠: 합칠 사진 수
STACK_MIN_FRAMES = 6   # 서로 다른 사진이 이만큼은 모여야 합친다 (적으면 노이즈가 남는다)
STACK_PAUSE = 1.5      # 사진 사이 간격(초)
MOVED_CONFIRM = 2      # 카메라가 옮겨졌다고 보는 연속 횟수 (손이 잠깐 가리는 것과 구분)
MOVED_GIVE_UP = 4      # 자동으로 찾는 카메라도 이만큼 못 맞추면 직접 지정을 부탁한다
SAME_ROI = 0.75        # 두 영역이 이만큼 겹치면 같은 자리
# 싹을 확인한 뒤의 위치 감시: 천천히 어긋나는 것(웹캠이 처지거나 잎이 자라 장면이 달라지는 것)은 알리지 않고,
# 갑자기 크게 옮겨진 것만 한 번 알린다. 작은 어긋남은 기준 사진을 하루마다 새로 바꿔 따라간다 (12/21 웹캠 일치도 12/13 0.998 → 12/21 0.64)
BIG_MATCH = 0.75       # 화분 밖 장면의 일치도가 이보다 낮으면 크게 옮긴 것
BIG_SHIFT = 0.03       # 화분이 사진 가로의 이만큼 움직였으면 크게 옮긴 것
OUTLINE_SAME = 0.55    # 윤곽선이 이만큼 겹치면 조명만 바뀐 것이고 카메라는 제자리다 (12/21~23 조명이 켜지고 꺼질 때마다 온 오탐)
REBASE_BRIGHT = (30, 150)   # 기준 사진으로 쓸 화분 밝기. 소등 뒤 빨간 LED만 비친 사진(25)과 점등 직후 하얗게 날아간 사진은 쓰지 않는다
REBASE_HOURS = 24      # 크게 옮기지 않았을 때 기준 사진을 새로 바꾸는 간격


def _env(extra_env):
    """extra_env는 dict이거나, 부를 때마다 dict를 돌려주는 함수 (영역이 바뀌는 경우)."""
    return dict(os.environ, **(extra_env() if callable(extra_env) else extra_env))


def roi_text(roi):
    return ",".join("{:.4f}".format(v) for v in roi)


def validate_roi(value):
    """조준 화면이 보낸 흙 타원 (가운데x, 가운데y, 가로반지름, 세로반지름, 사진 크기 대비 비율)."""
    if not (isinstance(value, (list, tuple)) and len(value) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)):
        raise ValueError("영역은 숫자 4개예요")
    try:
        cx, cy, rx, ry = (float(v) for v in value)
    except OverflowError:                       # 10**400 같은 정수는 float로 바꿀 수 없다
        raise ValueError("영역 값이 너무 커요")
    if not all(math.isfinite(v) for v in (cx, cy, rx, ry)):
        raise ValueError("영역은 숫자 4개예요")
    if not (0 < cx < 1 and 0 < cy < 1):
        raise ValueError("화분 가운데가 사진 안에 있어야 해요")
    if not (0.05 <= rx <= 0.6 and 0.02 <= ry <= 0.6):
        raise ValueError("영역이 너무 작거나 커요")
    return [round(v, 4) for v in (cx, cy, rx, ry)]


def overlap(a, b):
    """두 타원이 겹치는 정도 (0~1). 타원을 감싼 네모로 잰다."""
    ax0, ay0, ax1, ay1 = a[0] - a[2], a[1] - a[3], a[0] + a[2], a[1] + a[3]
    bx0, by0, bx1, by1 = b[0] - b[2], b[1] - b[3], b[0] + b[2], b[1] + b[3]
    inner = max(0.0, min(ax1, bx1) - max(ax0, bx0)) * max(0.0, min(ay1, by1) - max(ay0, by0))
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inner
    return inner / union if union > 0 else 0.0


def same_spot(a, b, margin=NEAR):
    """두 상자(x0, y0, x1, y1 비율)가 같은 자리인지."""
    return a[0] - margin <= b[2] and b[0] - margin <= a[2] and a[1] - margin <= b[3] and b[1] - margin <= a[3]


def check_runner(python, script, extra_env, timeout=60, extra_args=()):
    """sprout_check.py를 실행해 결과 dict를 돌려주는 함수를 만든다. extra_args는 예: ("--red",)."""
    def run(frame, baseline):
        args = [python, script, *extra_args, str(frame)] + ([str(baseline)] if baseline else [])
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=_env(extra_env))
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


def collect_frames(fetch, directory, count=STACK_FRAMES, minimum=STACK_MIN_FRAMES, pause=STACK_PAUSE, wait=time.sleep):
    """fetch()로 사진을 여러 번 받아 서로 다른 것만 저장한다. 모자라면 빈 목록 (카메라가 끊겼거나 멈춘 경우)."""
    directory.mkdir(parents=True, exist_ok=True)
    seen, paths = set(), []
    for index in range(count):
        if index:
            wait(pause)
        body = fetch()
        if not body or body in seen:
            continue
        seen.add(body)
        path = directory / "frame{:02d}.jpg".format(len(paths) + 1)
        path.write_bytes(body)
        paths.append(path)
    return paths if len(paths) >= minimum else []


def stack_runner(python, script, extra_env, timeout=60):
    """sprout_check.py --stack을 실행해 합친 사진을 만드는 함수."""
    def stack(paths, out):
        args = [python, script, "--stack", str(out)] + [str(p) for p in paths]
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=_env(extra_env))
            result = json.loads([line for line in done.stdout.splitlines() if line.strip()][-1])
        except (subprocess.TimeoutExpired, OSError, IndexError, ValueError):
            return {"ok": False, "error": "사진을 합치지 못했어요"}
        return result if isinstance(result, dict) and isinstance(result.get("ok"), bool) else {"ok": False, "error": "사진을 합치지 못했어요"}
    return stack


def mark_runner(python, script, timeout=60):
    """sprout_check.py --mark를 실행해 감지한 자리에 원을 친 사진을 만드는 함수. 만들었으면 True."""
    def draw(photo, out, boxes):
        args = [python, script, "--mark", str(out), str(photo)] + [",".join(str(int(v)) for v in box) for box in boxes]
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
            return json.loads([line for line in done.stdout.splitlines() if line.strip()][-1]).get("ok") is True
        except (subprocess.TimeoutExpired, OSError, IndexError, ValueError, AttributeError):
            return False
    return draw


class SproutWatch:
    """움직임 감지식 확인 한 종류(싹 또는 꽃). kind는 알림 종류, label은 알림 문장의 앞부분이다."""

    def __init__(self, directory, runner, notify, now=None, kind="sprout", label="싹이 난 것 같아요",
                 default_roi=None, locate=None, camera=None, camera_notify=None, collect=None):
        """default_roi: 지정하거나 찾은 영역이 없을 때 쓰는 흙 타원. locate(frame): 화분을 스스로 찾는 함수(없으면 직접 지정만).
        camera: 알림에 쓰는 카메라 이름. camera_notify(message): 카메라 위치 알림 (없으면 조용히 기록만).
        collect(frame, result, streak): 후보가 보인 사진을 학습 자료로 모은다. 실패해도 확인에는 영향이 없다."""
        self.collect = collect
        self.default_roi = list(default_roi) if default_roi else None
        self.locate = locate
        self.camera = camera or "카메라"
        self.camera_notify = camera_notify
        self.kind = kind
        self.label = label
        self.directory = directory
        self.path = directory / "sprout.json"
        self.backup = directory / "sprout.json.bak"          # 저장이 성공할 때마다 같은 내용을 남긴다 (본 파일이 깨졌을 때 쓴다)
        self.roi_file = directory / "sprout_roi.json"        # 직접 지정한 영역만 따로 남긴다 (두 기록이 모두 깨져도 살리려고)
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
                "alerted": False, "zones": [], "streak": 0, "track": [], "last": None,
                "roi": None, "roi_source": None, "moved": 0, "needs_roi": False, "candidate_roi": None}

    def _read(self, path):
        """state 기록이면 돌려주고, 없거나 깨졌으면 None."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(data, dict) and "streak" in data:
            state = dict(self._empty(), **data)
            if state.get("detected_at") and "alerted" not in data:
                state["alerted"] = True     # 예전 기록은 이미 알린 것으로 본다 (다시 알리지 않게)
            return state
        return None

    def _read_roi(self):
        """따로 남겨 둔 영역 ({"roi", "roi_source"}). 없거나 깨졌으면 None."""
        try:
            data = json.loads(self.roi_file.read_text(encoding="utf-8"))
            return {"roi": validate_roi(data.get("roi")), "roi_source": str(data.get("roi_source") or "auto")}
        except (OSError, ValueError, AttributeError):
            return None

    def _load(self):
        state = self._read(self.path)
        if state is not None:
            return state
        if self.path.is_file():             # 있는데 못 읽는 기록: 지우지 않고 옆에 남긴다
            try:
                self.path.replace(self.path.with_name(self.path.name + ".broken"))
            except OSError:
                pass
        state = self._read(self.backup)     # 바로 전에 제대로 저장된 기록으로 되살린다 (직접 지정한 영역도 여기서 살아난다)
        if state is not None:
            return state
        state = self._empty()
        remembered = self._read_roi()
        if remembered:
            state.update(roi=remembered["roi"], roi_source=remembered["roi_source"])
        if self.baseline.is_file():
            # 기준 사진이 남아 있으면 그대로 쓴다. 지금 사진으로 새로 찍으면 이미 보이는 싹이 기준에 들어가 놓치게 된다
            state.update(has_baseline=True, baseline_at=self._stamp(), recovered=True)
        return state

    def _save(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.state, ensure_ascii=False, indent=2)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.path)
        backup_tmp = self.backup.with_suffix(".bak.tmp")
        backup_tmp.write_text(text, encoding="utf-8")
        os.replace(backup_tmp, self.backup)
        if self.state.get("roi"):
            roi_tmp = self.roi_file.with_suffix(".roi.tmp")
            roi_tmp.write_text(json.dumps({"roi": self.state["roi"], "roi_source": self.state.get("roi_source")}),
                               encoding="utf-8")
            os.replace(roi_tmp, self.roi_file)

    def _stamp(self):
        return self.now().strftime("%Y-%m-%d %H:%M")

    def reset(self, started_on=None):
        with self.lock:
            for path in (self.baseline, self.found):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            keep = {key: self.state.get(key) for key in ("roi", "roi_source")}   # 맞춰 둔 영역은 새로 심어도 그대로
            self.state = dict(self._empty(started_on), **keep)
            self._save()
            return self.status()

    def roi(self):
        """지금 쓰는 흙 타원. 지정하거나 찾은 것이 없으면 기본값."""
        return self.state.get("roi") or self.default_roi

    def set_roi(self, roi, source="manual"):
        """영역을 새로 정하고 기준 사진을 다시 찍게 한다. 이미 확인한 싹·꽃 기록은 남긴다."""
        with self.lock:
            self._adopt(validate_roi(roi), source)
            self._save()
            return self.status()

    def _adopt(self, roi, source):
        self.state.update(roi=roi, roi_source=source, has_baseline=False, baseline_at=None, streak=0, track=[],
                          moved=0, needs_roi=False, candidate_roi=None)

    def unsettled(self):
        """영역이나 기준 사진을 맞추는 중 (이때는 자주 확인한다)."""
        if self.state.get("detected_at"):
            return False
        return not self.state.get("has_baseline") or (self.state.get("moved", 0) > 0 and not self.state.get("needs_roi"))

    def _find(self, frame):
        if not self.locate:
            return None
        found = self.locate(frame)
        if not found:
            return None
        try:
            return {"roi": validate_roi(found.get("roi")), "clipped": found.get("clipped") or []}
        except ValueError:
            return None

    def _tell_camera(self, message):
        if self.camera_notify:
            self.camera_notify(message)

    def _camera_moved(self, frame, last):
        """기준과 다른 장면. 감지를 멈추고, 같은 자리가 두 번 보이면 영역을 다시 맞춘다."""
        self.state["streak"], self.state["track"] = 0, []
        self.state["moved"] = self.state.get("moved", 0) + 1
        last["skipped"] = "카메라 위치가 달라짐" if self.state.get("detected_at") else "카메라 위치가 달라져 확인을 멈춤"
        if self.state["moved"] < MOVED_CONFIRM:
            return
        manual = self.state.get("roi_source") == "manual"
        found = None if manual else self._find(frame)     # 직접 지정한 영역은 스스로 바꾸지 않는다
        if found:
            candidate = self.state.get("candidate_roi")
            if candidate and overlap(candidate, found["roi"]) >= SAME_ROI:
                self._adopt(found["roi"], "auto")
                last["skipped"] = "옮긴 자리에서 화분을 다시 찾음"
                cut = "화분 {}쪽이 사진 밖이에요. ".format("·".join(found["clipped"])) if found["clipped"] else ""
                self._tell_camera("{} 위치가 바뀌어 화분을 다시 맞췄어요. {}조준 화면(/aim)에서 영역을 확인해 주세요. "
                                  "이미 난 싹은 더 자라야 잡혀요.".format(self.camera, cut))
                return
            self.state["candidate_roi"] = found["roi"]
        else:
            self.state["candidate_roi"] = None
        give_up = MOVED_GIVE_UP if (self.locate and not manual) else MOVED_CONFIRM
        if self.state["moved"] >= give_up and not self.state.get("needs_roi"):
            self.state["needs_roi"] = True
            what = "위치가 바뀌었는데 화분을 스스로 맞추지 못했어요" if (self.locate and not manual) else "위치가 바뀌었어요"
            self._tell_camera("{} {}. 조준 화면(/aim)에서 화분을 지정해 주세요. 그동안 이 카메라의 확인은 멈춰요.".format(self.camera, what))

    def _watch_after_detection(self, frame):
        """싹을 알린 뒤에도 카메라가 옮겨졌는지만 본다. 싹은 더 세지 않고, 확인 결과도 되돌리지 않는다."""
        baseline = self.baseline if self.state["has_baseline"] and self.baseline.is_file() else None
        result = self.runner(frame, baseline)
        last = {"time": self._stamp(), "ok": result.get("ok") is True}
        if not last["ok"]:
            last["error"] = str(result.get("error") or "알 수 없는 오류")[:200]
        else:
            last.update({k: result[k] for k in ("bright", "match", "moved", "outline") if k in result})
            if not isinstance(result.get("bright"), (int, float)) or result["bright"] < BRIGHT_MIN:
                last["skipped"] = "어두워서 건너뜀"
            elif baseline is None:
                # 영역을 새로 맞춘 뒤의 첫 밝은 사진을 기준으로 삼는다
                self.directory.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(frame, self.baseline)
                self.state.update(has_baseline=True, baseline_at=self._stamp(), moved=0, needs_roi=False,
                                  candidate_roi=None)
                last["skipped"] = "기준 사진으로 저장"
            elif self._big_move(result):
                self._camera_jumped(frame, last)
            else:
                self.state.update(moved=0, needs_roi=False, candidate_roi=None)
                age = self._baseline_age_hours()
                if (age is None or age >= REBASE_HOURS) and REBASE_BRIGHT[0] <= result["bright"] <= REBASE_BRIGHT[1]:
                    shutil.copyfile(frame, self.baseline)
                    self.state["baseline_at"] = self._stamp()
                    last["refreshed"] = "기준 사진을 새로 바꿈"
        self.state["last"] = last

    @staticmethod
    def _big_move(result):
        """싹을 확인한 뒤의 위치 감시: 크게 옮긴 것인지. 작은 어긋남(moved만 켜진 것)은 크게 보지 않는다."""
        outline = result.get("outline")
        if isinstance(outline, (int, float)) and outline >= OUTLINE_SAME:
            return False
        match = result.get("match")
        if isinstance(match, (int, float)) and match < BIG_MATCH:
            return True
        size, shift = result.get("size"), result.get("shift")
        if size and shift and size[0]:
            return max(abs(shift[0]), abs(shift[1])) >= BIG_SHIFT * size[0]
        return False

    def _camera_jumped(self, frame, last):
        """크게 옮겨진 것: 두 번 연속이면 한 번 알리고, 지금 모습을 새 기준으로 삼아 계속 본다 (같은 알림이 되풀이되지 않게)."""
        self.state["moved"] = self.state.get("moved", 0) + 1
        last["skipped"] = "카메라 위치가 크게 달라짐"
        if self.state["moved"] < MOVED_CONFIRM:
            return
        shutil.copyfile(frame, self.baseline)
        self.state.update(baseline_at=self._stamp(), moved=0, needs_roi=False, candidate_roi=None)
        last["refreshed"] = "기준 사진을 새로 바꿈"
        self._tell_camera("{} 위치가 크게 바뀌었어요. 지금 모습을 새 기준으로 삼아 계속 볼게요. 싹은 이미 확인했으니 확인은 멈추지 않아요.".format(self.camera))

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
            if self.state.get("recovered") and self.state.get("started_on") is None:
                self.state.update(started_on=started_on, recovered=False)   # 깨진 기록에서 살린 기준은 새로 심은 것이 아니다
            else:
                self.reset(started_on)
        with self.lock:
            if self.state["detected_at"]:
                self._watch_after_detection(frame)  # 확인은 끝났고, 카메라가 옮겨졌는지만 계속 본다
                self._alert_if_allowed(may_alert)   # 알림이 남은 경우 (꽃은 예상일 전이면 아직 보내지 않는다)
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
            last.update({k: result[k] for k in ("match", "moved") if k in result})
            if not isinstance(result.get("bright"), (int, float)) or result["bright"] < BRIGHT_MIN:
                last["skipped"] = "어두워서 건너뜀"
            elif baseline is None:
                found = None if self.state.get("roi_source") == "manual" else self._find(frame)
                if found and not (self.roi() and overlap(found["roi"], self.roi()) >= 0.85):
                    # 찾은 자리가 지금 영역과 많이 다르면 그 자리를 쓴다. 영역은 비교할 때만 쓰이므로 이 사진이 바로 기준이 된다
                    self.state.update(roi=found["roi"], roi_source="auto")
                self.directory.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(frame, self.baseline)
                self.state.update(has_baseline=True, baseline_at=self._stamp(), moved=0, needs_roi=False,
                                  candidate_roi=None)
                last["skipped"] = "기준 사진으로 저장"
            elif result.get("moved"):
                self._camera_moved(frame, last)
            else:
                self.state.update(moved=0, needs_roi=False, candidate_roi=None)
                blobs = result.get("blobs") or []
                counted = self._count(blobs)
                if blobs:
                    self._collect(frame, result)
                age = self._baseline_age_hours()
                if refresh_hours and not blobs and (age is None or age >= refresh_hours):
                    shutil.copyfile(frame, self.baseline)
                    self.state["baseline_at"] = self._stamp()
                    last["refreshed"] = "기준 사진을 새로 바꿈"
                if self.state["streak"] >= CONFIRM:
                    zones = []
                    for blob in counted:
                        if blob.get("zone") not in zones:
                            zones.append(blob.get("zone"))
                    self.state["detected_at"] = self._stamp()
                    self.state["zones"] = zones
                    self.state["boxes"] = [blob["box"] for blob in counted if blob.get("box")]   # 알림 사진에 원을 칠 자리
                    self.state["marks"] = [blob["at"] for blob in counted if blob.get("at")]           # 워치 화면용 (사진 비율)
                    shutil.copyfile(frame, self.found)
                    self._alert_if_allowed(may_alert)
            self.state["last"] = last
            self._save()
            return self.status()

    def _count(self, blobs):
        """연속 횟수를 센다. 같은 자리에서 이어질 때만 늘고, 다른 자리로 옮겨 가면 1부터 다시 센다.
        돌려주는 값은 이어지고 있는 덩어리들. (자리 정보가 없는 결과는 예전처럼 있기만 하면 센다)"""
        if not blobs:
            self.state["streak"], self.state["track"] = 0, []
            return []
        placed = [blob for blob in blobs if blob.get("at")]
        previous = self.state.get("track") or []
        if placed and previous:
            kept = [blob for blob in placed if any(same_spot(blob["at"], spot) for spot in previous)]
            counted = kept or placed
            self.state["streak"] = self.state["streak"] + 1 if kept else 1
        else:
            counted = blobs
            self.state["streak"] += 1
        self.state["track"] = [blob["at"] for blob in counted if blob.get("at")]
        return counted

    def _collect(self, frame, result):
        if not self.collect:
            return
        try:
            self.collect(frame, result, self.state["streak"])
        except Exception:                       # 자료 수집이 실패해도 확인과 알림은 계속한다
            log.exception("학습 자료 저장 실패")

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

