"""화분 가장자리 흙과 가운데 흙의 밝기 차이를 사진으로 재고, 평소보다 뚜렷이 커지면 텔레그램으로 알린다.

화분과 카메라는 건드리지 않는다. 읽는 것은 타임랩스의 최신 사진과 상태 파일의 흙 영역뿐이다.
- 기록: state/edge_log.csv 에 한 줄씩 덧붙인다
- 기준: state/edge_baseline.json. 처음 실행한 때의 차이가 기준이다.
  카메라를 옮겼으면 이 파일을 지워서 기준을 다시 잡는다.
- 알림: 기준보다 ALERT 이상 더 벌어지면 보내고, COOL_HOURS 안에는 한 번만 보낸다.
- 조명이 꺼진 사진(어두움)은 건너뛴다.

사용: edge_watch.py [--dry-run]   (--dry-run 은 파일도 쓰지 않고 알림도 보내지 않는다)
"""

import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image

HERE = Path(__file__).resolve().parent
STATE = HERE / "state"
KST = timezone(timedelta(hours=9))
DARK = 110            # 이보다 밝은 점은 흰 돌이나 화분 벽으로 보고 뺀다
LAMP_DARK = 18        # 흙 영역 평균이 이보다 어두우면 조명이 꺼진 것으로 본다
ALERT = {"iphone": 5.0, "webcam": 4.0}   # 기준보다 이만큼 더 벌어지면 알린다 (처음 정한 추정값, 조정 가능)
COOL_HOURS = 6        # 알림은 이 시간 안에 한 번만 보낸다
CAMERAS = {
    "iphone": ("timelapse", STATE / "sprout.json"),
    "webcam": ("timelapse-webcam", STATE / "sprout_cam" / "sprout.json"),
}
LOG = STATE / "edge_log.csv"
BASELINE = STATE / "edge_baseline.json"
STAMP = "%Y-%m-%d %H:%M"


def mean(values):
    return sum(values) / len(values) if values else None


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_env(path):
    values = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def latest_photo(folder):
    files = sorted((HERE / folder).glob("*.jpg"))
    return files[-1] if files else None


def soil_bins(path, roi):
    """흙 타원 안을 가운데(0~50%)와 가장자리(80~100%)로 나눠 평균 밝기를 잰다."""
    im = Image.open(path).convert("RGB")
    small = im.resize((max(1, im.width // 2), max(1, im.height // 2)))
    w, h = small.size
    cx, cy, rx, ry = roi[0] * w, roi[1] * h, roi[2] * w, roi[3] * h
    px = small.load()
    center, edge, whole = [], [], []
    for y in range(max(0, int(cy - ry)), min(h, int(cy + ry) + 1)):
        for x in range(max(0, int(cx - rx)), min(w, int(cx + rx) + 1)):
            d = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
            if d > 1:
                continue
            r, g, b = px[x, y]
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            whole.append(lum)
            if lum >= DARK:
                continue
            if d < 0.25:
                center.append(lum)
            elif d > 0.64:
                edge.append(lum)
    return {"lamp": mean(whole), "center": mean(center), "edge": mean(edge), "points": min(len(center), len(edge))}


def measure():
    out = {}
    for cam, (folder, roi_file) in CAMERAS.items():
        photo = latest_photo(folder)
        roi = (load_json(roi_file) or {}).get("roi")
        if photo is None or not roi:
            raise RuntimeError("%s: 사진이나 흙 영역이 없어요" % cam)
        out[cam] = dict(soil_bins(photo, roi), photo=photo.name)
    return out


def send_telegram(text):
    env = load_env(HERE / ".env")
    token, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise RuntimeError("텔레그램 설정이 없어요")
    body = urlencode({"chat_id": chat, "text": text}).encode("utf-8")
    request = Request("https://api.telegram.org/bot" + token + "/sendMessage", data=body, method="POST")
    with urlopen(request, timeout=15) as response:
        response.read()


def append_log(now, result, diffs, dry):
    if dry:
        return
    STATE.mkdir(parents=True, exist_ok=True)
    new = not LOG.exists()
    with LOG.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if new:
            writer.writerow(["time", "iphone_center", "iphone_edge", "webcam_center", "webcam_edge",
                             "iphone_diff", "webcam_diff", "iphone_photo", "webcam_photo"])
        writer.writerow([now.strftime(STAMP)]
                        + [round(result[cam][key], 1) for cam in ("iphone", "webcam") for key in ("center", "edge")]
                        + [round(diffs["iphone"], 1), round(diffs["webcam"], 1),
                           result["iphone"]["photo"], result["webcam"]["photo"]])


def run(dry):
    now = datetime.now(KST)
    result = measure()
    if any(item["lamp"] is None or item["lamp"] < LAMP_DARK for item in result.values()):
        print("조명이 꺼진 사진이라 건너뜀")
        return 0
    if any(item["center"] is None or item["edge"] is None for item in result.values()):
        print("흙 점이 부족해 건너뜀")
        return 0
    diffs = {cam: result[cam]["edge"] - result[cam]["center"] for cam in CAMERAS}
    print("차이(가장자리-가운데):", {cam: round(value, 1) for cam, value in diffs.items()})

    base = load_json(BASELINE)
    if base is None:
        base = {"at": now.strftime(STAMP), "diff": diffs, "last_alert": None}
        print("기준을 잡았어요:", base["at"])
        if not dry:
            BASELINE.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
    append_log(now, result, diffs, dry)

    grown = {cam: round(diffs[cam] - base["diff"][cam], 1) for cam in CAMERAS}
    print("기준 대비 변화:", grown)
    over = [cam for cam in CAMERAS if grown[cam] >= ALERT[cam]]
    last = datetime.strptime(base["last_alert"], STAMP).replace(tzinfo=KST) if base.get("last_alert") else None
    if over and (last is None or now - last >= timedelta(hours=COOL_HOURS)):
        names = {"iphone": "아이폰", "webcam": "웹캠"}
        text = ("화분 가장자리 흙이 가운데보다 평소보다 밝아졌어요 (%s). 마르는 중일 수 있어요.\n"
                "화분은 건드리지 않고 사진만 봤어요. 기준 대비: %s"
                % (", ".join(names[cam] for cam in over),
                   ", ".join("%s %+.1f" % (names[cam], grown[cam]) for cam in CAMERAS)))
        if dry:
            print("(시험) 알림 문장:", text)
        else:
            try:
                send_telegram(text)
                base["last_alert"] = now.strftime(STAMP)
                BASELINE.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
                print("알림을 보냈어요")
            except Exception as exc:  # 토큰이 든 주소를 출력하지 않도록 예외 이름만 적는다
                print("알림을 보내지 못했어요:", type(exc).__name__, file=sys.stderr)
                return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run("--dry-run" in sys.argv))
    except Exception as exc:
        print("실패:", type(exc).__name__, str(exc)[:200], file=sys.stderr)
        sys.exit(1)
