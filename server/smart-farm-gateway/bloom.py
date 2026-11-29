"""꽃 예상일 알림. 시작일에 식물별 "꽃까지 걸리는 날"을 더한 날을 예상일로 두고,
일주일 전과 예상일 당일에 Telegram으로 한 번씩 알린다.

예상일은 대략적인 값이다. 봉선화 55일은 모니터링 웹의 봉선화 기준이며, 국내 품종의 개화 기준은 확인하지 못했다.
실제 개화는 품종, 기온, 밤 길이(조명 시간)에 따라 며칠에서 몇 주까지 차이 날 수 있다.
"""

import json
import os
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
# 식물별 시작일부터 꽃까지의 날. 꽃 단계가 없는 식물은 여기에 없다.
BLOOM_DAYS = {"balsam": 55}
LEAD_DAYS = 7


def expected_date(started_on, preset):
    days = BLOOM_DAYS.get(preset)
    if not started_on or not days:
        return None
    return date.fromisoformat(started_on) + timedelta(days=days)


class BloomAlarm:
    def __init__(self, path, notify, today=None):
        self.path = path
        self.notify = notify
        self.today = today or (lambda: datetime.now(KST).date())
        self.state = self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("sent"), list):
                return data
        except (OSError, ValueError):
            pass
        return {"key": None, "sent": []}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def _mark(self, stage, message):
        """먼저 기록하고 나서 알린다. 기록이 남으면 같은 알림은 다시 보내지 않는다."""
        self.state["sent"].append(stage)
        self._save()
        self.notify("bloom", message)

    def check(self, plant):
        expected = expected_date(plant.get("started_on"), plant.get("preset"))
        key = None if expected is None else "{}/{}".format(plant["started_on"], plant["preset"])
        if key != self.state.get("key"):
            self.state = {"key": key, "sent": []}   # 시작일이나 식물이 바뀌면 처음부터 다시
            self._save()
        if expected is None:
            return
        today = self.today()
        sent = self.state["sent"]
        if today >= expected:
            if "day" not in sent:
                self._mark("day", "오늘이 봉선화 꽃 예상일이에요 ({}, 시작 후 {}일 기준). 사진으로 확인해 주세요. "
                                  "실제 개화는 며칠 차이 날 수 있어요.".format(expected.isoformat(), BLOOM_DAYS[plant["preset"]]))
            if "soon" not in sent:
                # 예상일이 이미 지나 처음 확인하는 경우, 일주일 전 알림은 보내지 않고 넘어간다
                self.state["sent"].append("soon")
                self._save()
        elif today >= expected - timedelta(days=LEAD_DAYS) and "soon" not in sent:
            self._mark("soon", "꽃 예상일이 일주일 안으로 다가왔어요 (예상 {}, 시작 후 {}일 기준). "
                               "사진으로 꽃 봉오리를 확인해 주세요.".format(expected.isoformat(), BLOOM_DAYS[plant["preset"]]))

    def status(self, plant):
        expected = expected_date(plant.get("started_on"), plant.get("preset"))
        return {
            "expected": expected.isoformat() if expected else None,
            "days_left": (expected - self.today()).days if expected else None,
            "lead_days": LEAD_DAYS,
            "sent": list(self.state.get("sent", [])),
        }


# 꽃 사진 확인은 시작일부터 하고, 알림은 예상일 이 날수 전부터 보낸다 (일찍 피면 그 전에 확인된 꽃은 이때 알린다)
FLOWER_WINDOW_DAYS = 14


def flower_window_open(started_on, preset, today):
    expected = expected_date(started_on, preset)
    return expected is not None and today >= expected - timedelta(days=FLOWER_WINDOW_DAYS)
