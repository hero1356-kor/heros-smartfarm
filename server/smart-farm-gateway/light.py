"""조명 예약: 정한 시각에 플러그를 켜고 끈다 ("몇 시부터 몇 시까지").

- 예약은 state/light.json에 저장한다. 처음에는 꺼 둔 상태(enabled false)라 아무것도 하지 않는다.
- 시간대(rules)를 여러 개 둘 수 있다. 시간대마다 요일(0=일 ... 6=토)과 켜는·끄는 시각이 있다 (예: 평일 06시, 주말 08시).
  한 요일은 한 시간대에만 들어간다. 어느 시간대에도 없는 요일은 켜지 않는다.
  요일은 켜지는 날 기준이라, 자정을 넘기는 시간대는 다음 날 새벽까지 이어진다.
- 기상 예약(state/light-wake.json)은 하루만 켜는 시각을 바꾼다. 06:00은 말한 시각을 따라가고,
  그 시각보다 이르게 켜지도록 된 요일만 그 시각으로 미룬다. 더 늦은 켠 시각과 끄는 시각, 다른 요일은 그대로다.
- 예전 형식(on, off, days 하나)으로 저장한 예약은 시간대 하나로 읽는다.
- 켜야 하는지 꺼야 하는지가 바뀌는 때(예약 시각, 예약 저장, 게이트웨이 시작)에만 명령을 보낸다.
  그래서 직접 바꾼 상태는 다음 예약 시각까지 그대로 둔다.
- 켜져 있던 예약을 끄면(enabled false) 그때 한 번 플러그를 끄고, 실패하면 성공할 때까지 다시 보낸다.
  직접 켜거나 예약을 다시 켜면 버린다. 게이트웨이를 다시 켜면 이어서 보내지 않는다.
  꺼 둔 예약을 다시 저장하거나 게이트웨이를 켤 때는 보내지 않는다.
- 예약 명령이 실패하면 처음 5분은 1분마다, 그 뒤로는 5분마다 다시 보내고, 5분 넘게 안 되면 알린다.
  거부하는 플러그에 계속 로그인하지 않으려는 것이다. 직접 누른 명령은 다시 보내지 않는다.
- 화재 잠금(lock_out): 화재·연기·열 이상 알림이 나가면 플러그를 끄고 예약을 막는다. 잠겨 있는 동안은 예약 시각이 와도 켜지 않고,
  직접 켜기도 거절하며, 꺼질 때까지 10초마다(꺼진 뒤에는 5분마다) 끄기를 다시 보낸다 (그 사이 누가 켜도 다시 꺼진다).
  잠금은 state/fire_lock.json에 저장해 게이트웨이를 다시 켜도 이어진다. 풀기(unlock)는 사람이 확인한 뒤 /api/fire/unlock으로 한다.
- 플러그는 별도 프로그램(tapo_plug.py)이 다룬다. 이 파일은 계정 정보를 읽지 않는다.
"""

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]     # 0 일요일 ... 6 토요일 (자바스크립트 getDay와 같다)
DEFAULT_SCHEDULE = {"enabled": False, "on": "07:30", "off": "19:30", "days": ALL_DAYS}
RETRY_SECONDS = 60
ALERT_AFTER_SECONDS = 300
STATUS_SECONDS = 300
FIRE_RETRY_SECONDS = 10      # 화재 잠금으로 끄는 중에는 실패해도 이 간격으로 다시
FIRE_FAIL_ALERT_SECONDS = 60 # 이만큼 못 끄면 직접 뽑으라고 알린다


def minutes(text):
    """'07:30' → 450. 형식이 틀리면 ValueError."""
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(text))
    if not match:
        raise ValueError("시각은 07:30 같은 형식이에요")
    return int(match.group(1)) * 60 + int(match.group(2))


def validate_days(value):
    """없으면 매일 (요일 기능 전에 저장한 예약)."""
    if value is None:
        return list(ALL_DAYS)
    if not isinstance(value, list) or not all(type(day) is int and 0 <= day <= 6 for day in value):
        raise ValueError("요일 형식이 잘못됐어요")
    if not value:
        raise ValueError("요일을 하나 이상 골라 주세요")
    return sorted(set(value))


def validate_rule(body):
    on, off = str(body.get("on", "")), str(body.get("off", ""))
    if minutes(on) == minutes(off):
        raise ValueError("켜는 시각과 끄는 시각이 같아요")
    return {"on": on, "off": off, "days": validate_days(body.get("days"))}


def validate_schedule(body):
    """{"enabled", "rules": [{"days", "on", "off"}]}. rules가 없으면 예전 형식 하나로 읽는다.

    예전 화면과 기록을 위해 첫 시간대의 on, off와 모든 요일(days)도 함께 돌려준다.
    """
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        raise ValueError("형식이 잘못됐어요")
    raw = body.get("rules")
    if raw is None:
        raw = [body]
    if not isinstance(raw, list) or not 1 <= len(raw) <= 7 or not all(isinstance(item, dict) for item in raw):
        raise ValueError("시간대는 1개에서 7개까지예요")
    if body.get("rules") is not None and any(item.get("days") is None for item in raw):
        raise ValueError("시간대마다 요일을 골라 주세요")
    rules = [validate_rule(item) for item in raw]
    used = [day for rule in rules for day in rule["days"]]
    if len(used) != len(set(used)):
        raise ValueError("한 요일은 한 시간대에만 넣을 수 있어요")
    return {"enabled": body["enabled"], "rules": rules,
            "on": rules[0]["on"], "off": rules[0]["off"], "days": sorted(used)}


def day_index(when):
    """요일 번호: 0 일요일 ... 6 토요일."""
    return (when.weekday() + 1) % 7


def rules_of(schedule):
    return schedule.get("rules") or [schedule]


def rule_on(rule, day, minute):
    """그 시간대 하나가 그 요일 그 시각에 켜져 있어야 하는지. 끄는 시각이 더 이르면 자정을 넘긴다."""
    on, off = minutes(rule["on"]), minutes(rule["off"])
    days = rule["days"]
    if on < off:
        return day in days and on <= minute < off
    return (day in days and minute >= on) or ((day - 1) % 7 in days and minute < off)


def is_on(schedule, day, minute):
    """그 요일 그 시각(0~1439분)에 켜져 있어야 하는지. 어느 시간대든 해당하면 켠다."""
    return any(rule_on(rule, day, minute) for rule in rules_of(schedule))


def next_change(schedule, when, hold=None):
    """켜짐/꺼짐이 다음에 바뀌는 때. {"at", "on", "day", "in_days"} 또는 None.

    hold가 있으면 그 날의 켜는 시각도 경계로 본다.
    """
    current = is_on_when(schedule, when, hold)
    edges = {minutes(rule[key]) for rule in rules_of(schedule) for key in ("on", "off")}
    if isinstance(hold, dict) and isinstance(hold.get("on"), str):
        try:
            hold_day = datetime.strptime(hold["date"], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            hold_day = None
        if hold_day is not None and 0 <= (hold_day - when.date()).days <= 7:
            edges.add(minutes(hold["on"]))
    now_minute = when.hour * 60 + when.minute
    base = when.replace(hour=0, minute=0, second=0, microsecond=0)
    for ahead in range(8):
        for edge in sorted(edges):
            if ahead == 0 and edge <= now_minute:
                continue
            moment = base + timedelta(days=ahead, minutes=edge)
            if is_on_when(schedule, moment, hold) != current:
                return {"at": "%02d:%02d" % divmod(edge, 60), "on": not current,
                        "day": day_index(moment), "in_days": ahead}
    return None


def last_edge(schedule, when, state, hold=None):
    """지금의 상태(state)가 시작된 시각 "HH:MM". 알림 문구에 쓴다."""
    cursor = when.replace(second=0, microsecond=0)
    for _ in range(8 * 1440):
        before = cursor - timedelta(minutes=1)
        if is_on_when(schedule, before, hold) != state:
            break
        cursor = before
    return cursor.strftime("%H:%M")


def duration_hours(schedule, day=None):
    """한 시간대의 켜는 시간(시간 단위). day를 주면 그 요일의 시간대, 없는 요일이면 0."""
    rules = rules_of(schedule)
    if day is not None:
        rules = [rule for rule in rules if day in rule.get("days", ALL_DAYS)]
        if not rules:
            return 0
    return ((minutes(rules[0]["off"]) - minutes(rules[0]["on"])) % 1440) / 60


def shift_on_time(current, wake):
    """켜는 시각을 기상 시각에 맞출지. 06:00(평일 기본)은 그대로 따라가고, 그보다 이른 시각만 뒤로 민다."""
    if current == "06:00" or minutes(current) < minutes(wake):
        return wake
    return current


def _hold_active(hold, when):
    return isinstance(hold, dict) and hold.get("date") == when.strftime("%Y-%m-%d")


def effective_schedule(schedule, hold, when):
    """그 날짜만 켜는 시각을 바꾼 예약. 저장본은 건드리지 않는다. 다른 요일은 그대로다."""
    if not _hold_active(hold, when):
        return schedule
    wake = str(hold.get("on") or "")
    minutes(wake)
    day = day_index(when)
    rules = []
    changed = False
    for rule in rules_of(schedule):
        days = list(rule.get("days", ALL_DAYS))
        if day not in days:
            rules.append(rule)
            continue
        new_on = shift_on_time(rule["on"], wake)
        new_m, off_m = minutes(new_on), minutes(rule["off"])
        same_day = minutes(rule["on"]) < off_m
        if new_on == rule["on"] or new_m == off_m or (same_day and new_m > off_m):
            rules.append(rule)
            continue
        others = [item for item in days if item != day]
        rules.append({"on": new_on, "off": rule["off"], "days": [day]})
        if others:
            rules.append({"on": rule["on"], "off": rule["off"], "days": others})
        changed = True
    if not changed:
        return schedule
    covered = sorted({item for rule in rules for item in rule["days"]})
    return {"enabled": bool(schedule.get("enabled", True)), "rules": rules,
            "on": rules[0]["on"], "off": rules[0]["off"], "days": covered}


def is_on_when(schedule, when, hold=None):
    """그 시각에 켜져 있어야 하는지. hold가 그 날짜면 켠 시각만 바꿔 본다."""
    return is_on(effective_schedule(schedule, hold, when), day_index(when), when.hour * 60 + when.minute)


def light_on_for(schedule, hold):
    """hold 날짜의 켜는 시각. 그 요일 예약이 없으면 None."""
    if not isinstance(hold, dict) or not hold.get("date"):
        return None
    try:
        when = datetime.strptime(hold["date"], "%Y-%m-%d").replace(tzinfo=KST)
    except ValueError:
        return None
    day = day_index(when)
    for rule in rules_of(effective_schedule(schedule, hold, when)):
        if day in rule.get("days", []):
            return rule["on"]
    return None


def command_runner(python, script, extra_env, timeout=25):
    """플러그 프로그램을 실행해 결과 dict를 돌려주는 함수를 만든다."""
    def run(action):
        env = dict(os.environ, **extra_env)
        try:
            done = subprocess.run([python, script, action], capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "플러그 응답 시간이 지났어요"}
        except OSError:
            return {"ok": False, "error": "플러그 프로그램을 실행하지 못했어요"}
        lines = [line for line in done.stdout.splitlines() if line.strip()]
        try:
            result = json.loads(lines[-1])
            if isinstance(result, dict) and isinstance(result.get("ok"), bool):
                return result
        except (IndexError, ValueError):
            pass
        return {"ok": False, "error": "플러그 프로그램이 결과를 내지 않았어요"}
    return run


class LightController:
    def __init__(self, path, runner, notify, configured, now=None, clock=time.monotonic, lock_path=None, hold_path=None):
        self.path = path
        self.lock_path = lock_path
        self.hold_path = hold_path
        self.runner = runner
        self.notify = notify
        self.configured = configured
        self.now = now or (lambda: datetime.now(KST))
        self.clock = clock
        self.lock = threading.RLock()
        self.schedule = self._load()
        self.hold = self._load_hold()
        self.want = None          # 예약상 지금 상태 (예약을 안 쓰면 None)
        self.pending = None       # 보내야 할 예약 명령 (True 켜기, False 끄기)
        self.turning_off = False  # 예약을 끄면서 남은 끄기 명령 (성공할 때까지 다시 보낸다)
        self.retry_at = 0.0
        self.status_at = 0.0
        self.manual = False
        self.failing_since = None
        self.alerted = False
        self.plug = {"ok": None, "on": None, "error": "", "checked": None}
        self.locked = self._load_lock()     # 화재 잠금: {"reason", "at", "notified", "failed"} 또는 None
        self.cut_failing_since = None

    # ---------- 저장 ----------
    def _load_lock(self):
        if self.lock_path is None:
            return None
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return {"reason": str(data.get("reason") or "화재 의심"), "at": str(data.get("at") or ""),
                "notified": bool(data.get("notified")), "failed": bool(data.get("failed"))} if isinstance(data, dict) else None

    def _save_lock(self):
        if self.lock_path is None:
            return
        if self.locked is None:
            try:
                self.lock_path.unlink()
            except FileNotFoundError:
                pass
            return
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.lock_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.locked, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.lock_path)

    def _load(self):
        try:
            return validate_schedule(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return dict(DEFAULT_SCHEDULE)

    def _load_hold(self):
        if self.hold_path is None:
            return None
        try:
            data = json.loads(self.hold_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        try:
            minutes(str(data.get("on") or ""))
        except ValueError:
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(data.get("date") or "")):
            return None
        return {"date": data["date"], "on": str(data["on"])}

    def _save_hold(self):
        if self.hold_path is None:
            return
        if self.hold is None:
            try:
                self.hold_path.unlink()
            except FileNotFoundError:
                pass
            return
        self.hold_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.hold_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.hold, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.hold_path)

    def _expire_hold(self, when):
        if self.hold and self.hold["date"] < when.strftime("%Y-%m-%d"):
            self.hold = None
            self._save_hold()

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.schedule, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---------- 동작 ----------
    def tick(self):
        with self.lock:
            if self.locked:
                self._hold_off()
                return
            if self.schedule["enabled"]:
                now = self.now()
                self._expire_hold(now)
                want = is_on_when(self.schedule, now, self.hold)
                if want != self.want:
                    self.want, self.pending, self.manual, self.retry_at = want, want, False, 0.0
            else:
                self.want = None
                self.pending = False if self.turning_off else None
                self.manual = False
            if not self.configured:
                return
            if self.pending is not None:
                if self.clock() >= self.retry_at:
                    target = self.pending
                    if self._send(target):
                        self.pending = None
                        why = "예약 끔" if self.turning_off else "예약 " + last_edge(self.schedule, self.now(), target, self.hold)
                        self.turning_off = False
                        self.notify("light_switch", "조명을 {} ({})".format("켰어요" if target else "껐어요", why),
                                    telegram=False)
                    else:
                        self.retry_at = self.clock() + self._retry_delay()
            elif self.clock() >= self.status_at:
                self._record(self.runner("status"))

    def _hold_off(self):
        """화재 잠금 중: 예약을 무시하고 플러그를 꺼 둔다."""
        if not self.configured or self.clock() < self.retry_at:
            return
        if self._send(False):
            self.retry_at = self.clock() + STATUS_SECONDS
            self.cut_failing_since = None
            if not self.locked["notified"]:
                self.locked["notified"] = True
                self._save_lock()
                self.notify("fire_cutoff", "화재 의심으로 조명 플러그 전원을 껐어요 ({}). 확인하신 뒤 웹의 '화재 잠금 해제'로 풀기 전에는 "
                                           "예약이 와도 켜지 않아요.".format(self.locked["reason"]), telegram=True)
            return
        self.retry_at = self.clock() + FIRE_RETRY_SECONDS
        if self.cut_failing_since is None:
            self.cut_failing_since = self.clock()
        if not self.locked["failed"] and self.clock() - self.cut_failing_since >= FIRE_FAIL_ALERT_SECONDS:
            self.locked["failed"] = True
            self._save_lock()
            self.notify("fire_cutoff_fail", "조명 플러그 전원을 끄지 못했어요 ({}). 화재가 의심되니 직접 플러그를 뽑아 주세요."
                        .format(self.plug["error"] or "응답 없음"), telegram=True)

    def lock_out(self, reason):
        """화재 의심: 플러그를 끄고 예약을 막는다. 이미 잠겨 있으면 아무것도 안 한다 (돌려주는 값: 새로 잠갔는지)."""
        with self.lock:
            if self.locked:
                return False
            self.locked = {"reason": str(reason)[:100], "at": self.now().strftime("%Y-%m-%d %H:%M:%S"), "notified": False, "failed": False}
            self._save_lock()
            self.pending, self.turning_off, self.manual = None, False, False
            self.retry_at, self.cut_failing_since = 0.0, None
            self.tick()
            return True

    def unlock(self):
        """사람이 확인한 뒤 잠금을 푼다. 예약이 다시 적용된다 (돌려주는 값: 잠겨 있었는지)."""
        with self.lock:
            if not self.locked:
                return False
            self.locked = None
            self._save_lock()
            self.want = self.pending = None
            self.retry_at = 0.0
            self.notify("fire_unlock", "화재 잠금을 풀었어요. 조명 예약이 다시 적용돼요.", telegram=True)
            self.tick()
            return True

    def _retry_delay(self):
        long_failure = self.failing_since is not None and self.clock() - self.failing_since >= ALERT_AFTER_SECONDS
        return STATUS_SECONDS if long_failure else RETRY_SECONDS

    def _send(self, target):
        result = self.runner("on" if target else "off")
        self._record(result)
        return result.get("ok") is True and result.get("on") is target

    def _record(self, result):
        ok = result.get("ok") is True
        self.plug = {
            "ok": ok,
            "on": result.get("on") if ok else self.plug["on"],
            "error": "" if ok else str(result.get("error") or "알 수 없는 오류")[:200],
            "checked": self.now().strftime("%H:%M"),
        }
        self.status_at = self.clock() + STATUS_SECONDS   # 상태 확인은 실패해도 5분 간격
        if ok:
            if self.alerted:
                self.notify("light", "조명 플러그가 다시 응답해요.", telegram=True)
            self.failing_since, self.alerted = None, False
            return
        if self.failing_since is None:
            self.failing_since = self.clock()
        if not self.alerted and self.clock() - self.failing_since >= ALERT_AFTER_SECONDS:
            self.alerted = True
            self.notify("light", "조명 플러그가 응답하지 않아요: " + self.plug["error"], telegram=True)

    def set_schedule(self, body):
        schedule = validate_schedule(body)
        with self.lock:
            was_enabled = self.schedule["enabled"]
            self.schedule = schedule
            self._save()
            if schedule["enabled"]:
                self.turning_off = False
            elif was_enabled:
                self.turning_off = True       # 켜져 있던 예약을 끄면 플러그도 한 번 끈다
            self.want = self.pending = None   # 새 예약을 바로 적용한다
            self.manual = False
            self.retry_at = 0.0
            self.tick()
            return self.snapshot()

    def set_wake_hold(self, body):
        """하루만 켠 시각을 바꾼다. {"date", "on"} 또는 {"clear": true}. 끄는 시각은 그대로다."""
        if not isinstance(body, dict):
            raise ValueError("형식이 잘못됐어요")
        with self.lock:
            if body.get("clear") is True:
                self.hold = None
            else:
                date = str(body.get("date") or "")
                on = str(body.get("on") or "")
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                    raise ValueError("날짜는 2026-12-16 같은 형식이에요")
                minutes(on)
                if date < self.now().strftime("%Y-%m-%d"):
                    raise ValueError("지난 날짜예요")
                self.hold = {"date": date, "on": on}
            self._save_hold()
            self._apply_hold()
            return self._wake_result()

    def _apply_hold(self):
        """원하는 상태가 바뀔 때만 플러그에 보낸다. 밤중에 내일 시각을 정해도 지금 불은 건드리지 않는다."""
        if self.locked or not self.schedule["enabled"]:
            return
        now = self.now()
        self._expire_hold(now)
        want = is_on_when(self.schedule, now, self.hold)
        if want == self.want:
            return
        self.want = None
        self.pending = None
        self.retry_at = 0.0
        self.manual = False
        self.tick()

    def _wake_result(self):
        snap = self.snapshot()
        on = light_on_for(self.schedule, self.hold)
        snap["ok"] = True
        snap["light_on"] = on
        snap["no_rule"] = self.hold is not None and on is None
        return snap

    def switch(self, on):
        if not isinstance(on, bool):
            raise ValueError("형식이 잘못됐어요")
        with self.lock:
            if not self.configured:
                raise ValueError("플러그가 아직 연결되지 않았어요")
            if on and self.locked:
                raise ValueError("화재 의심으로 잠겨 있어요. 확인한 뒤 먼저 화재 잠금을 풀어 주세요")
            if on:
                self.turning_off = False   # 직접 켜면, 예약을 끄며 남은 끄기 명령은 버린다
            self.tick()               # 예약 시각이 막 지났다면 먼저 반영해서, 직접 누른 값이 덮이지 않게 한다
            self.pending = None
            if self._send(on):
                self.turning_off = False
                self.manual = self.want is not None and on != self.want
                self.notify("light_switch", "조명을 {} (직접)".format("켰어요" if on else "껐어요"), telegram=False)
            return self.snapshot()

    def light_state(self):
        """(플러그가 켜졌는지 또는 None, 화재 잠금 중인지). 화재 감시가 자주 부르므로 잠금(self.lock)을 기다리지 않는다
        (플러그 명령이 오래 걸려도 화재 감시가 멈추지 않게). 값 하나씩 읽는 것이라 그 사이 바뀌어도 다음에 맞춰진다."""
        return self.plug.get("on"), self.locked is not None

    def snapshot(self):
        with self.lock:
            now = self.now()
            self._expire_hold(now)
            upcoming = None
            if self.schedule["enabled"] and self.want is not None:
                upcoming = next_change(self.schedule, now, self.hold)
            return {
                "configured": self.configured,
                "schedule": dict(self.schedule),
                "hours": duration_hours(effective_schedule(self.schedule, self.hold, now), day_index(now)),
                "desired": self.want,
                "next": upcoming,
                "wake_hold": dict(self.hold) if self.hold else None,
                "manual": self.manual,
                "locked": dict(self.locked) if self.locked else None,
                "plug": dict(self.plug),
            }
