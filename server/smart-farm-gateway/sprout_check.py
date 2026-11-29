#!/usr/bin/env python3
"""카메라 사진에서 화분 안쪽에 새로 생긴 초록 점을 센다. 게이트웨이(sprout.py)가 부른다.

Pillow가 있는 파이썬으로 실행한다 (게이트웨이 자체는 표준 라이브러리만 쓴다).

사용: sprout_check.py <사진.jpg> [<기준 사진.jpg>]
환경 변수:
  FARM_SPROUT_ROI   화분 흙 영역 타원 "가운데x,가운데y,가로반지름,세로반지름" (사진 크기에 대한 비율 0~1)
출력: JSON 한 줄.
  {"ok": true, "bright": 72, "green_px": 0, "new_px": 0, "blobs": [{"px": 9, "zone": "중앙"}], "roi_px": 14658}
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

import json
import os
import sys

SCALE = 3
GREEN_MIN = 10
DIFF_MIN = 15
BLOB_MIN = 4
DEFAULT_ROI = (0.468, 0.706, 0.278, 0.073)   # 11/29 20:45 카메라 위치 기준, 화분 테두리까지 넉넉히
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


def excess_map(image, roi):
    """타원 안 각 점의 초록 정도(G - max(R, B))와 밝기. 타원 밖은 None."""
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
                grid[(x, y)] = (g - max(r, b), (r + g + b) / 3, u, v)
    return grid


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


def analyse(frame, baseline, roi):
    shift_x = shift_y = 0
    if baseline is not None:
        shift_x, shift_y = find_shift(frame, baseline, roi)
    width, height = frame.size
    moved = (roi[0] + shift_x / width, roi[1] + shift_y / height, roi[2], roi[3])
    now = excess_map(frame, moved)
    if not now:
        raise ValueError("화분 영역이 사진 밖이에요")
    before = excess_map(baseline, roi) if baseline is not None else {}
    sx, sy = round(shift_x / SCALE), round(shift_y / SCALE)
    green = [p for p, (ex, _, _, _) in now.items() if ex >= GREEN_MIN]

    def is_new(p):
        old = before.get((p[0] - sx, p[1] - sy))
        return old is None or now[p][0] - old[0] >= DIFF_MIN
    new = [p for p in green if is_new(p)]
    found = []
    for group in blobs(new):
        if len(group) < BLOB_MIN:
            continue
        u = sum(now[p][2] for p in group) / len(group)
        v = sum(now[p][3] for p in group) / len(group)
        found.append({"px": len(group), "zone": zone_name(u, v)})
    found.sort(key=lambda b: -b["px"])
    return {
        "ok": True,
        "bright": round(sum(item[1] for item in now.values()) / len(now)),
        "green_px": len(green),
        "new_px": sum(b["px"] for b in found),
        "blobs": found[:10],
        "roi_px": len(now),
        "shift": [shift_x, shift_y],
    }


def main():
    try:
        from PIL import Image
        if len(sys.argv) not in (2, 3):
            raise ValueError("사용: sprout_check.py <사진.jpg> [<기준 사진.jpg>]")
        roi = parse_roi(os.environ.get("FARM_SPROUT_ROI", ""))
        frame = Image.open(sys.argv[1]).convert("RGB")
        baseline = None
        if len(sys.argv) == 3:
            baseline = Image.open(sys.argv[2]).convert("RGB")
            if baseline.size != frame.size:
                baseline = baseline.resize(frame.size)
        result = analyse(frame, baseline, roi)
    except ImportError:
        result = {"ok": False, "error": "Pillow가 없어요. FARM_IMAGE_PYTHON에 Pillow가 있는 파이썬을 지정해 주세요"}
    except Exception as exc:  # 어떤 오류든 한 줄 JSON으로 알린다
        result = {"ok": False, "error": "{}: {}".format(exc.__class__.__name__, exc)[:200]}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
