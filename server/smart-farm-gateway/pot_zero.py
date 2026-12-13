"""화분 영점: 대시보드에서 잡은 화분 위치(영점)를 서버에 저장하고, 그 위치를 따라 맞춘 사진을 만든다.

영점 (dx, dy) 은 기준 사진(ref)의 화분 벽 위치에서 지금 화분이 얼마나 벗어났는지다. 사진을 1080x1920으로 본 px.
화분 구성이 바뀌면 기준 사진과 자를 자리를 새로 정한다 (BOXES). 화분이 2개면 화분별 이동(pots)도 함께 적는다.
화분을 옮길 때마다 새로 잡으면 기록(history)에 한 줄씩 쌓인다. 옛 사진은 그 시각에 적용됐던 영점으로 맞춘다.
- 기록은 적용 시작 시각(effective_from) 순서다. 사진 시각보다 앞선 것 중 가장 늦은 줄이 그 사진의 영점이다.
- 기록이 하나도 없거나 사진이 첫 줄보다 앞이면 (0, 0), 곧 기준 위치다.
- 파일: state/pot_zero.json. 쓸 때마다 임시 파일에 쓴 뒤 바꿔 넣는다 (중간에 꺼져도 안 깨진다).

맞춘 사진은 그 기준의 자리(BOXES)를 MARGIN 만큼 넓힌 창을 영점만큼 옮겨 잘라낸다. 창이 사진 밖으로 나가면 그 부분은 검게 둔다 (위치는 그대로 맞는다).
자르는 일은 Pillow가 필요해서 pot_crop.py 를 FARM_IMAGE_PYTHON 으로 따로 실행한다 (싹 감지와 같은 방식).
"""

import json
import math
import os
import re
import subprocess
import threading
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
REF_NAME = "20261130-070000.jpg"                      # 화분 1개(봉선화) 때의 기준 사진. 기록에 기준이 안 적혀 있으면 이것이다
POT_BOX = (280, 1450, 540, 300)                       # x, y, w, h (1080x1920). 그때 화분 벽 자리
PAIR_REF = "20261213-133000.jpg"                      # 화분 2개(바질)의 기준 사진. 대시보드 GUIDE_REF 와 같다
BOXES = {REF_NAME: POT_BOX, PAIR_REF: (89, 1135, 888, 725)}   # 기준 사진마다 맞춘 사진에 담을 자리 (2개면 두 화분 전체)
MARGIN = 60                                           # 맞춘 사진은 POT_BOX 둘레에 이만큼 더 넣는다
FRAME_SIZE = (1080, 1920)
LIMIT = 300                                           # 영점 한 쪽 최대 px (대시보드는 ±48 안에서만 잡지만, 서버는 넉넉히 막는다)
MAX_HISTORY = 500
FRAME_NAME = re.compile(r"^(\d{8})-(\d{6})\.jpg$")
FUTURE_SLACK = timedelta(minutes=5)


def parse_when(value):
    """적용 시작 시각. 'YYYYMMDD-HHMMSS', 'YYYY-MM-DD HH:MM[:SS]', ISO 8601 (+09:00 같은 시간대 포함 가능). 시간대가 없으면 한국시간."""
    if isinstance(value, bool) or not isinstance(value, str):
        raise ValueError("시각은 2026-12-07 20:23 형식으로 적어 주세요")
    text = value.strip()
    when = None
    for pattern in ("%Y%m%d-%H%M%S", "%Y%m%d-%H%M"):
        try:
            when = datetime.strptime(text, pattern)
            break
        except ValueError:
            pass
    if when is None:
        try:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("시각은 2026-12-07 20:23 형식으로 적어 주세요")
    if when.tzinfo is None:
        when = when.replace(tzinfo=KST)
    return when.astimezone(KST).replace(microsecond=0)


def frame_time(name):
    """20261207-201500.jpg → 한국시간 datetime. 이름이 아니면 None."""
    found = FRAME_NAME.match(name) if isinstance(name, str) else None
    if not found:
        return None
    try:
        return datetime.strptime(found.group(1) + found.group(2), "%Y%m%d%H%M%S").replace(tzinfo=KST)
    except ValueError:
        return None


def _offset(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("{} 값이 숫자가 아니에요".format(label))
    number = int(round(value))
    if abs(number) > LIMIT:
        raise ValueError("{} 값은 ±{}px 안이어야 해요".format(label, LIMIT))
    return number


def _pots(value):
    """화분별 이동 [{"dx", "dy"}, ...], 왼쪽부터. 안 주면 None (화분 1개 때의 기록)."""
    if value is None:
        return None
    if not isinstance(value, list) or not 1 <= len(value) <= 4 or not all(isinstance(pot, dict) for pot in value):
        raise ValueError("화분별 값은 [{\"dx\": 0, \"dy\": 0}, ...] 형식으로 보내 주세요")
    return [{"dx": _offset(pot.get("dx"), "dx"), "dy": _offset(pot.get("dy"), "dy")} for pot in value]


def crop_box(dx, dy, size=FRAME_SIZE, margin=MARGIN, ref=REF_NAME):
    """맞춘 사진의 자를 창 (왼, 위, 오른, 아래). 1080x1920 좌표를 사진 크기에 맞게 늘린다. 사진 밖이어도 된다."""
    x, y, w, h = BOXES.get(ref, POT_BOX)
    sx, sy = size[0] / FRAME_SIZE[0], size[1] / FRAME_SIZE[1]
    return (round((x + dx - margin) * sx), round((y + dy - margin) * sy),
            round((x + dx + w + margin) * sx), round((y + dy + h + margin) * sy))


class PotZero:
    def __init__(self, path, now=None):
        self.path = path
        self.now = now or (lambda: datetime.now(KST))
        self._lock = threading.Lock()

    # ----- 파일 -----
    def _load(self):
        """읽을 수 없거나 모양이 틀린 줄은 건너뛴다. 파일이 없으면 빈 기록."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = []
        for item in data.get("history", []) if isinstance(data, dict) else []:
            try:
                row = {
                    "dx": _offset(item["dx"], "dx"), "dy": _offset(item["dy"], "dy"),
                    "set_at": parse_when(item["set_at"]).isoformat(),
                    "effective_from": parse_when(item["effective_from"]).isoformat(),
                    "ref": str(item.get("ref") or REF_NAME)[:40],
                }
                if item.get("pots") is not None:
                    row["pots"] = _pots(item["pots"])
                rows.append(row)
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
        rows.sort(key=lambda row: row["effective_from"])
        return rows

    def _save(self, rows):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"history": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    # ----- 조회 -----
    @staticmethod
    def _row_at(rows, when):
        found = None
        for row in rows:                       # rows 는 effective_from 순서. 문자열이 아니라 시각으로 비교한다
            if datetime.fromisoformat(row["effective_from"]) <= when:
                found = row
            else:
                break
        return found

    def place_at(self, when):
        """그 시각에 적용되는 (dx, dy, 기준 사진). 기록이 없거나 첫 줄보다 앞이면 (0, 0, REF_NAME)."""
        with self._lock:
            row = self._row_at(self._load(), when)
        return (row["dx"], row["dy"], row["ref"]) if row else (0, 0, REF_NAME)

    def offset_at(self, when):
        return self.place_at(when)[:2]

    def place_for_frame(self, name):
        when = frame_time(name)
        if when is None:
            raise ValueError("사진 이름을 확인해 주세요")
        return self.place_at(when)

    def offset_for_frame(self, name):
        return self.place_for_frame(name)[:2]

    def status(self, at=None):
        """지금 영점과 기록. at (사진 이름이나 시각)을 주면 그때 영점도 함께 돌려준다."""
        with self._lock:
            rows = self._load()
        last = rows[-1] if rows else None
        now = self.now()
        current = self._row_at(rows, now)
        x, y, w, h = BOXES.get(current["ref"] if current else REF_NAME, POT_BOX)
        result = {
            "dx": current["dx"] if current else 0,
            "dy": current["dy"] if current else 0,
            "set_at": current["set_at"] if current else None,
            "effective_from": current["effective_from"] if current else None,
            "ref": current["ref"] if current else REF_NAME,
            "pots": current.get("pots") if current else None,
            "saved": current is not None,
            "history": rows,
            "box": {"x": x, "y": y, "w": w, "h": h, "margin": MARGIN},
            "limit": LIMIT,
        }
        if last and current is not last:
            result["pending_from"] = last["effective_from"]      # 아직 오지 않은 시각에 적용될 줄이 있다
        if at:
            when = frame_time(at) or parse_when(at)
            row = self._row_at(rows, when)
            result["at"] = {"when": when.isoformat(), "dx": row["dx"] if row else 0, "dy": row["dy"] if row else 0}
        return result

    # ----- 쓰기 -----
    def set(self, dx, dy, effective_from=None, ref=None, pots=None):
        """영점을 기록한다. effective_from 을 안 주면 지금부터. 같은 값이 이미 그 시각에 적용 중이면 새 줄을 만들지 않는다.
        pots: 화분이 여러 개일 때 화분별 이동 (왼쪽부터). dx, dy 는 사진을 맞춰 자를 때 쓰는 전체 이동이다."""
        dx, dy, pots = _offset(dx, "dx"), _offset(dy, "dy"), _pots(pots)
        now = self.now().replace(microsecond=0)
        start = parse_when(effective_from) if effective_from not in (None, "") else now
        if start > now + FUTURE_SLACK:
            raise ValueError("미래 시각으로는 저장할 수 없어요")
        ref = REF_NAME if ref in (None, "") else str(ref)
        if not FRAME_NAME.match(ref):
            raise ValueError("기준 사진 이름을 확인해 주세요")
        with self._lock:
            rows = self._load()
            before = self._row_at(rows, start)
            same_slot = [row for row in rows if datetime.fromisoformat(row["effective_from"]) == start]
            if before and (before["dx"], before["dy"], before["ref"], before.get("pots")) == (dx, dy, ref, pots) and not same_slot:
                changed = False                      # 이미 그 값이 적용 중
            else:
                rows = [row for row in rows if row not in same_slot]       # 같은 시각이면 덮어쓴다
                row = {"dx": dx, "dy": dy, "set_at": now.isoformat(), "effective_from": start.isoformat(), "ref": ref}
                rows.append(dict(row, pots=pots) if pots else row)
                rows.sort(key=lambda row: row["effective_from"])
                self._save(rows[-MAX_HISTORY:])
                changed = True
        result = self.status()
        result["changed"] = changed
        return result


def crop_runner(python, script, timeout=60):
    """pot_crop.py 를 실행해 사진을 자르는 함수를 돌려준다. 성공하면 True.
    crop(src, dst, box): box 는 crop_box() 가 돌려준 1080x1920 기준 (왼, 위, 오른, 아래)."""
    def crop(src, dst, box):
        tmp = dst.with_name(dst.name + ".tmp.jpg")
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            done = subprocess.run([python, script, str(src), str(tmp)] + [str(int(v)) for v in box],
                                  capture_output=True, text=True, timeout=timeout)
            if done.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 500:
                return False
            os.replace(tmp, dst)
            return True
        except (subprocess.TimeoutExpired, OSError):
            return False
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
    return crop


class AlignedFrames:
    """맞춘 사진 만들기. 같은 사진·같은 영점이면 state/pot_zero_aligned/ 에 저장해 둔 것을 다시 쓴다."""

    def __init__(self, zero, cache_dir, crop):
        self.zero, self.cache_dir, self.crop = zero, cache_dir, crop
        self._lock = threading.Lock()                       # 한 번에 하나만 자른다 (서버 부담을 줄인다)

    def cache_path(self, name, dx, dy, ref=REF_NAME):
        return self.cache_dir / "{}@{}_{}_m{}{}.jpg".format(name[:-4], dx, dy, MARGIN, "" if ref == REF_NAME else "_" + ref[:-4])

    def frame(self, path):
        """원본 사진 경로 → 맞춘 사진 바이트. 못 만들면 None."""
        dx, dy, ref = self.zero.place_for_frame(path.name)
        cached = self.cache_path(path.name, dx, dy, ref)
        if cached.is_file():
            return cached.read_bytes()
        with self._lock:
            if not cached.is_file() and not self.crop(path, cached, crop_box(dx, dy, ref=ref)):
                return None
        return cached.read_bytes() if cached.is_file() else None

    def live(self, jpeg, workdir):
        """지금 카메라 사진(JPEG 바이트)을 지금 영점으로 맞춘다. 저장하지 않는다."""
        status = self.zero.status()
        with self._lock:
            workdir.mkdir(parents=True, exist_ok=True)
            src, dst = workdir / "live_src.jpg", workdir / "live_aligned.jpg"
            src.write_bytes(jpeg)
            if not self.crop(src, dst, crop_box(status["dx"], status["dy"], ref=status["ref"])):
                return None
            return dst.read_bytes()
