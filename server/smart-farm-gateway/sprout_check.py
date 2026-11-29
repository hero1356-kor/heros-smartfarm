#!/usr/bin/env python3
"""카메라 사진에서 화분 안쪽에 새로 생긴 초록 점을 센다. 게이트웨이(sprout.py)가 부른다.

Pillow가 있는 파이썬으로 실행한다 (게이트웨이 자체는 표준 라이브러리만 쓴다).

사용: sprout_check.py [--red] <사진.jpg> [<기준 사진.jpg>]
  --red: 초록 대신 꽃을 찾는다. 빨강~분홍~자홍(색상 290~360°, 0~6°)이면서 채도와 밝기가 충분한 점이다.
         갈색 흙과 붉은빛 줄기(주황 쪽 색상)는 빠진다. 흰 꽃과 보라 꽃은 아직 못 찾는다.
         영역은 화분 위 식물 전체(FARM_BLOOM_ROI), 위치 맞추기는 화분 테두리(FARM_SPROUT_ROI)로 한다.
환경 변수:
  FARM_SPROUT_ROI   화분 흙 영역 타원 "가운데x,가운데y,가로반지름,세로반지름" (사진 크기에 대한 비율 0~1)
  FARM_BLOOM_ROI    꽃 찾을 영역 (기본: 흙 위쪽, 봉선화 줄기와 꽃이 들어갈 만큼)
출력: JSON 한 줄.
  {"ok": true, "mode": "green", "bright": 72, "hit_px": 0, "new_px": 0, "blobs": [{"px": 9, "zone": "중앙"}], "roi_px": 14658}
  {"ok": false, "error": "..."}

판단 방법 (움직임 감지처럼 기준 사진과 비교):
- 사진을 1/3로 줄이고 타원 안의 점만 본다
- 초록 점: G가 R과 B 중 큰 값보다 GREEN_MIN 이상 크다. 흙, 펄라이트, 흰 돌, 센서 기판은 여기에 걸리지 않는다
  (11/29 실측: 조명 켠 화분 안쪽 최댓값 -8, 사진 전체 최댓값 13)
- 새 초록 점: 기준 사진의 같은 자리보다 DIFF_MIN 이상 더 초록이다 (처음부터 초록이던 것은 뺀다)
- 서로 붙은 새 초록 점을 한 덩어리로 묶고, BLOB_MIN 점보다 작은 덩어리는 잡음으로 버린다
- 화분이나 카메라가 조금 움직여도 되게, 화분 둘레를 기준 사진과 맞춰 본 뒤(최대 ±MAX_SHIFT 비율) 타원을 그만큼 옮긴다.
  조명 아래에서 흙과 뒤쪽 검은 천의 색이 거의 같아 색으로 화분을 찾을 수는 없다. 대신 밝은 화분 테두리와 벽이 맞춰 보는 기준이 된다
"""

import colorsys
import json
import os
import sys

SCALE = 3
GREEN_MIN = 10
FLOWER_SAT_MIN = 40                          # 꽃: 채도(%) 이상. 아래 색상 범위 안이고 밝기 30% 이상인 점
FLOWER_VALUE_MIN = 0.30
FLOWER_HUE = (290, 6)                        # 색상(도): 290~360과 0~6. 7~20(갈색 흙, 붉은 줄기)은 뺀다
DIFF_MIN = 15
# 꽃: 기준 사진에서 이미 자홍~분홍~빨강 계열(색상 270~360°, 0~20°)이고 채도 25% 이상, 밝기 22% 이상이던 자리와
# 그 둘레 2점은 보지 않는다. 포스터와 그 가장자리 띠는 노출에 따라 색이 꽃 범위로 넘어오기 때문이다 (11/29 타임랩스).
# 뒤쪽 검은 천(밝기 약 17%)은 빼지 않으므로 그 앞에 핀 꽃은 잡는다.
STATIC_HUE = (270, 20)                       # 230으로 넓히면 보랏빛 조명 아래 뒤쪽 천까지 빠져 꽃을 놓친다 (11/29 비교)
STATIC_SAT_MIN = 0.25
STATIC_VALUE_MIN = 0.22
STATIC_GROW = 2
BLOB_MIN = {"green": 4, "red": 20}           # 1/3 크기 기준 점 수. 꽃은 2~3cm라 원본 수백 점이므로 크게 잡는다
DEFAULT_ROI = (0.468, 0.706, 0.278, 0.073)   # 11/29 20:45 카메라 위치 기준, 화분 테두리까지 넉넉히
BLOOM_ROI = (0.468, 0.461, 0.315, 0.253)     # 화분 위 식물 전체 (y 약 400~1372px, 1080x1920 기준). 맨 위 조명 빛 번짐은 뺀다
CENTER_RADIUS = 0.4                          # 타원 반지름 대비 이 안쪽은 "중앙"
MAX_SHIFT = 0.09                             # 맞춰 볼 이동 범위 (사진 가로 대비, 1080px 사진에서 약 ±97px)


def parse_roi(text):
    if not text:
        return DEFAULT_ROI
    values = tuple(float(v) for v in text.split(","))
    if len(values) != 4 or not all(0 < v < 1 for v in values):
        raise ValueError("FARM_SPROUT_ROI는 0~1 사이 숫자 4개예요")
    return values


def zone_name(u, v):
    """타원 안 위치(-1~1)를 사진 기준 이름으로. 씨앗은 가운데 하나, 대각선 네 곳에 심었다."""
    if u * u + v * v < CENTER_RADIUS * CENTER_RADIUS:
        return "중앙"
    return ("왼쪽" if u < 0 else "오른쪽") + " " + ("위" if v < 0 else "아래")


def gray(image, scale):
    width, height = image.size
    small = image.convert("L").resize((max(1, width // scale), max(1, height // scale)))
    return small.load(), small.size


def window(roi, w, h):
    """맞춰 볼 영역: 흙 타원과 그 아래 화분 벽 위쪽까지 (화분 테두리가 들어가게)."""
    cx, cy, rx, ry = roi[0] * w, roi[1] * h, roi[2] * w, roi[3] * h
    return (max(0, int(cx - rx * 1.15)), max(0, int(cy - ry * 1.4)),
            min(w, int(cx + rx * 1.15)), min(h, int(cy + ry * 3.0)))


def best_shift(now, before, size, box, center, reach, step):
    """before의 box를 now에서 (dx, dy)만큼 옮겨 볼 때 차이가 가장 작은 이동. center 둘레 ±reach를 step 간격으로."""
    w, h = size
    x0, y0, x1, y1 = box
    best = None
    for dy in range(center[1] - reach, center[1] + reach + 1, step):
        for dx in range(center[0] - reach, center[0] + reach + 1, step):
            total = count = 0
            for y in range(y0, y1, 2):
                ny = y + dy
                if not 0 <= ny < h:
                    continue
                for x in range(x0, x1, 2):
                    nx = x + dx
                    if 0 <= nx < w:
                        total += abs(now[nx, ny] - before[x, y])
                        count += 1
            if count and (best is None or total / count < best[0]):
                best = (total / count, dx, dy)
    return (best[1], best[2]) if best else (0, 0)


def find_shift(frame, baseline, roi):
    """기준 사진에 비해 화분이 몇 px(원본 기준) 움직였는지. 거칠게 찾고(1/9) 다시 곱게(1/3) 찾는다."""
    coarse, fine = 9, SCALE
    now, size = gray(frame, coarse)
    before, _ = gray(baseline, coarse)
    reach = max(1, int(MAX_SHIFT * frame.size[0] / coarse))
    dx, dy = best_shift(now, before, size, window(roi, *size), (0, 0), reach, 1)
    now, size = gray(frame, fine)
    before, _ = gray(baseline, fine)
    ratio = coarse // fine
    dx, dy = best_shift(now, before, size, window(roi, *size), (dx * ratio, dy * ratio), ratio, 1)
    return dx * fine, dy * fine


def flower_score(r, g, b):
    """꽃 색이면 채도(0~100), 아니면 -1. 색상으로 거르므로 밝기가 달라도 같은 꽃은 같은 값에 가깝다."""
    hue, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    deg = hue * 360
    if val < FLOWER_VALUE_MIN or not (deg >= FLOWER_HUE[0] or deg <= FLOWER_HUE[1]):
        return -1
    return round(sat * 100)


SCORES = {
    "green": lambda r, g, b: g - max(r, b),   # 초록 정도
    "red": flower_score,                       # 꽃 색 (빨강~분홍~자홍)
}


def excess_map(image, roi, mode="green"):
    """타원 안 각 점의 색 정도(mode에 따라)와 밝기. 타원 밖은 없다."""
    score = SCORES[mode]
    width, height = image.size
    small = image.resize((max(1, width // SCALE), max(1, height // SCALE)))
    pixels = small.load()
    w, h = small.size
    cx, cy, rx, ry = roi[0] * w, roi[1] * h, roi[2] * w, roi[3] * h
    grid = {}
    for y in range(max(0, int(cy - ry)), min(h, int(cy + ry) + 1)):
        for x in range(max(0, int(cx - rx)), min(w, int(cx + rx) + 1)):
            u, v = (x - cx) / rx, (y - cy) / ry
            if u * u + v * v <= 1:
                r, g, b = pixels[x, y][:3]
                grid[(x, y)] = (score(r, g, b), (r + g + b) / 3, u, v)
    return grid


def static_spots(image, roi):
    """기준 사진에서 꽃 색 근처라 비교에서 뺄 자리 (excess_map과 같은 격자)."""
    width, height = image.size
    small = image.resize((max(1, width // SCALE), max(1, height // SCALE)))
    pixels = small.load()
    w, h = small.size
    cx, cy, rx, ry = roi[0] * w, roi[1] * h, roi[2] * w, roi[3] * h
    seed = []
    for y in range(max(0, int(cy - ry)), min(h, int(cy + ry) + 1)):
        for x in range(max(0, int(cx - rx)), min(w, int(cx + rx) + 1)):
            r, g, b = pixels[x, y][:3]
            hue, sat, val = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            deg = hue * 360
            if sat >= STATIC_SAT_MIN and val >= STATIC_VALUE_MIN and (deg >= STATIC_HUE[0] or deg <= STATIC_HUE[1]):
                seed.append((x, y))
    grown = set()
    for x, y in seed:
        for dx in range(-STATIC_GROW, STATIC_GROW + 1):
            for dy in range(-STATIC_GROW, STATIC_GROW + 1):
                grown.add((x + dx, y + dy))
    return grown


def blobs(points):
    """붙어 있는 점(상하좌우)끼리 묶는다."""
    left = set(points)
    groups = []
    while left:
        stack = [left.pop()]
        group = []
        while stack:
            x, y = stack.pop()
            group.append((x, y))
            for nxt in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if nxt in left:
                    left.remove(nxt)
                    stack.append(nxt)
        groups.append(group)
    return groups


def analyse(frame, baseline, roi, mode="green", anchor=None):
    """anchor: 위치를 맞출 때 쓸 영역 (꽃은 화분 테두리). 없으면 roi로 맞춘다."""
    threshold = FLOWER_SAT_MIN if mode == "red" else GREEN_MIN
    shift_x = shift_y = 0
    if baseline is not None:
        shift_x, shift_y = find_shift(frame, baseline, anchor or roi)
    width, height = frame.size
    moved = (roi[0] + shift_x / width, roi[1] + shift_y / height, roi[2], roi[3])
    now = excess_map(frame, moved, mode)
    if not now:
        raise ValueError("화분 영역이 사진 밖이에요")
    before = excess_map(baseline, roi, mode) if baseline is not None else {}
    sx, sy = round(shift_x / SCALE), round(shift_y / SCALE)
    hits = [p for p, (ex, _, _, _) in now.items() if ex >= threshold]

    if mode == "red":
        # 꽃: 기준 사진에서 이미 꽃 색이던 자리(분홍 포스터, 붉은 전선)와 바로 옆은 보지 않는다.
        # 그런 자리는 조명·노출에 따라 채도가 조금씩 변해서 "더 진해졌다"로 세면 오탐이 된다 (11/29 타임랩스에서 확인)
        static = {(x + sx, y + sy) for x, y in static_spots(baseline, roi)} if baseline is not None else set()
        new = [p for p in hits if p not in static]
    else:
        def is_new(p):
            old = before.get((p[0] - sx, p[1] - sy))
            return old is None or now[p][0] - old[0] >= DIFF_MIN
        new = [p for p in hits if is_new(p)]
    found = []
    for group in blobs(new):
        if len(group) < BLOB_MIN[mode]:
            continue
        u = sum(now[p][2] for p in group) / len(group)
        v = sum(now[p][3] for p in group) / len(group)
        found.append({"px": len(group), "zone": zone_name(u, v)})
    found.sort(key=lambda b: -b["px"])
    return {
        "ok": True,
        "mode": mode,
        "bright": round(sum(item[1] for item in now.values()) / len(now)),
        "hit_px": len(hits),
        "new_px": sum(b["px"] for b in found),
        "blobs": found[:10],
        "roi_px": len(now),
        "shift": [shift_x, shift_y],
    }


def main():
    args = sys.argv[1:]
    mode = "red" if "--red" in args else "green"
    args = [a for a in args if a != "--red"]
    try:
        from PIL import Image
        if len(args) not in (1, 2):
            raise ValueError("사용: sprout_check.py [--red] <사진.jpg> [<기준 사진.jpg>]")
        soil = parse_roi(os.environ.get("FARM_SPROUT_ROI", ""))
        if mode == "red":
            roi = parse_roi(os.environ.get("FARM_BLOOM_ROI", "")) if os.environ.get("FARM_BLOOM_ROI") else BLOOM_ROI
        else:
            roi = soil
        frame = Image.open(args[0]).convert("RGB")
        baseline = None
        if len(args) == 2:
            baseline = Image.open(args[1]).convert("RGB")
            if baseline.size != frame.size:
                baseline = baseline.resize(frame.size)
        result = analyse(frame, baseline, roi, mode, anchor=soil)
    except ImportError:
        result = {"ok": False, "error": "Pillow가 없어요. FARM_IMAGE_PYTHON에 Pillow가 있는 파이썬을 지정해 주세요"}
    except Exception as exc:  # 어떤 오류든 한 줄 JSON으로 알린다
        result = {"ok": False, "error": "{}: {}".format(exc.__class__.__name__, exc)[:200]}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
