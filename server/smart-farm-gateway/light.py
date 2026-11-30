"""조명 예약: 정한 시각에 플러그를 켜고 끈다 ("몇 시부터 몇 시까지").

- 예약은 state/light.json에 저장한다. 처음에는 꺼 둔 상태(enabled false)라 아무것도 하지 않는다.
- 시간대(rules)를 여러 개 둘 수 있다. 시간대마다 요일(0=일 ... 6=토)과 켜는·끄는 시각이 있다 (예: 평일 06시, 주말 08시).
  한 요일은 한 시간대에만 들어간다. 어느 시간대에도 없는 요일은 켜지 않는다.
  요일은 켜지는 날 기준이라, 자정을 넘기는 시간대는 다음 날 새벽까지 이어진다.
- 예전 형식(on, off, days 하나)으로 저장한 예약은 시간대 하나로 읽는다.
- 켜야 하는지 꺼야 하는지가 바뀌는 때(예약 시각, 예약 저장, 게이트웨이 시작)에만 명령을 보낸다.
  그래서 직접 바꾼 상태는 다음 예약 시각까지 그대로 둔다.
- 켜져 있던 예약을 끄면(enabled false) 그때 한 번 플러그를 끄고, 실패하면 성공할 때까지 다시 보낸다.
  직접 켜거나 예약을 다시 켜면 버린다. 게이트웨이를 다시 켜면 이어서 보내지 않는다.
  꺼 둔 예약을 다시 저장하거나 게이트웨이를 켤 때는 보내지 않는다.
- 예약 명령이 실패하면 처음 5분은 1분마다, 그 뒤로는 5분마다 다시 보내고, 5분 넘게 안 되면 알린다.
  거부하는 플러그에 계속 로그인하지 않으려는 것이다. 직접 누른 명령은 다시 보내지 않는다.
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


def next_change(schedule, when):
    """켜짐/꺼짐이 다음에 바뀌는 때. {"at", "on", "day", "in_days"} 또는 None."""
    today, now_minute = day_index(when), when.hour * 60 + when.minute
    current = is_on(schedule, today, now_minute)
    edges = sorted({minutes(rule[key]) for rule in rules_of(schedule) for key in ("on", "off")})
    for ahead in range(8):
        day = (today + ahead) % 7
        for edge in edges:
            if ahead == 0 and edge <= now_minute:
                continue
            state = is_on(schedule, day, edge)
            if state != current:
                return {"at": "%02d:%02d" % divmod(edge, 60), "on": state, "day": day, "in_days": ahead}
    return None


def last_edge(schedule, when, state):
    """지금의 상태(state)가 시작된 시각 "HH:MM". 알림 문구에 쓴다."""
    day, minute = day_index(when), when.hour * 60 + when.minute
    for _ in range(8 * 1440):
        before_day, before = (day, minute - 1) if minute else ((day - 1) % 7, 1439)
        if is_on(schedule, before_day, before) != state:
            break
        day, minute = before_day, before
    return "%02d:%02d" % divmod(minute, 60)


def duration_hours(schedule, day=None):
    """한 시간대의 켜는 시간(시간 단위). day를 주면 그 요일의 시간대, 없는 요일이면 0."""
    rules = rules_of(schedule)
    if day is not None:
        rules = [rule for rule in rules if day in rule.get("days", ALL_DAYS)]
        if not rules:
            return 0
    return ((minutes(rules[0]["off"]) - minutes(rules[0]["on"])) % 1440) / 60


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
    def __init__(self, path, runner, notify, configured, now=None, clock=time.monotonic):
        self.path = path
        self.runner = runner
        self.notify = notify
        self.configured = configured
        self.now = now or (lambda: datetime.now(KST))
        self.clock = clock
        self.lock = threading.RLock()
        self.schedule = self._load()
        self.want = None          # 예약상 지금 상태 (예약을 안 쓰면 None)
        self.pending = None       # 보내야 할 예약 명령 (True 켜기, False 끄기)
        self.turning_off = False  # 예약을 끄면서 남은 끄기 명령 (성공할 때까지 다시 보낸다)
        self.retry_at = 0.0
        self.status_at = 0.0
        self.manual = False
        self.failing_since = None
        self.alerted = False
        self.plug = {"ok": None, "on": None, "error": "", "checked": None}

    # ---------- 저장 ----------
    def _load(self):
        try:
            return validate_schedule(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return dict(DEFAULT_SCHEDULE)

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.schedule, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---------- 동작 ----------
    def tick(self):
        with self.lock:
            if self.schedule["enabled"]:
                now = self.now()
                want = is_on(self.schedule, day_index(now), now.hour * 60 + now.minute)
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
                        why = "예약 끔" if self.turning_off else "예약 " + last_edge(self.schedule, self.now(), target)
                        self.turning_off = False
                        self.notify("light_switch", "조명을 {} ({})".format("켰어요" if target else "껐어요", why),
                                    telegram=False)
                    else:
                        self.retry_at = self.clock() + self._retry_delay()
            elif self.clock() >= self.status_at:
                self._record(self.runner("status"))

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

    def switch(self, on):
        if not isinstance(on, bool):
            raise ValueError("형식이 잘못됐어요")
        with self.lock:
            if not self.configured:
                raise ValueError("플러그가 아직 연결되지 않았어요")
            if on:
                self.turning_off = False   # 직접 켜면, 예약을 끄며 남은 끄기 명령은 버린다
            self.tick()               # 예약 시각이 막 지났다면 먼저 반영해서, 직접 누른 값이 덮이지 않게 한다
            self.pending = None
            if self._send(on):
                self.turning_off = False
                self.manual = self.want is not None and on != self.want
                self.notify("light_switch", "조명을 {} (직접)".format("켰어요" if on else "껐어요"), telegram=False)
            return self.snapshot()

    def snapshot(self):
        with self.lock:
            upcoming = None
            if self.schedule["enabled"] and self.want is not None:
                upcoming = next_change(self.schedule, self.now())
            return {
                "configured": self.configured,
                "schedule": dict(self.schedule),
                "hours": duration_hours(self.schedule, day_index(self.now())),
                "desired": self.want,
                "next": upcoming,
                "manual": self.manual,
                "plug": dict(self.plug),
            }
