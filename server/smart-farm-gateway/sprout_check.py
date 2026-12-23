#!/usr/bin/env python3
"""카메라 사진에서 화분 안쪽에 새로 생긴 초록 점을 센다. 게이트웨이(sprout.py)가 부른다.

Pillow가 있는 파이썬으로 실행한다 (게이트웨이 자체는 표준 라이브러리만 쓴다).

사용: sprout_check.py [--red] <사진.jpg> [<기준 사진.jpg>]
  --stack <결과.jpg> <사진.jpg> ...: 어두운 웹캠 사진 여러 장을 합쳐 밝힌다 (확인은 결과 사진으로 한다)
  --locate <사진.jpg>: 위에서 본 사진에서 화분 흙 타원을 찾고, 밝기와 선명도를 잰다 (pot_locate.py)
  --red: 초록 대신 꽃을 찾는다. 빨강~분홍~자홍(색상 290~360°, 0~6°)이면서 채도와 밝기가 충분한 점이다.
         갈색 흙과 붉은빛 줄기(주황 쪽 색상)는 빠진다. 흰 꽃과 보라 꽃은 아직 못 찾는다.
         영역은 화분 위 식물 전체(FARM_BLOOM_ROI), 위치 맞추기는 화분 테두리(FARM_SPROUT_ROI)로 한다.
환경 변수:
  FARM_SPROUT_ROI   화분 흙 영역 타원 "가운데x,가운데y,가로반지름,세로반지름" (사진 크기에 대한 비율 0~1)
  FARM_BLOOM_ROI    꽃 찾을 영역 (기본: 흙 위쪽, 봉선화 줄기와 꽃이 들어갈 만큼)
  FARM_OTHER_ROI    같은 사진에 있는 다른 화분의 흙 타원. 물을 주면 색이 크게 바뀌므로 카메라가 옮겨졌는지 볼 때 뺀다
출력: JSON 한 줄.
  {"ok": true, "mode": "green", "bright": 72, "hit_px": 0, "new_px": 0, "blobs": [{"px": 9, "zone": "중앙"}], "roi_px": 14658}
  {"ok": false, "error": "..."}

판단 방법 (움직임 감지처럼 기준 사진과 비교):
- 사진을 1/3로 줄이고 타원 안의 점만 본다
- 초록 점: G가 R과 B 중 큰 값보다 GREEN_MIN 이상 크다. 흙, 펄라이트, 흰 돌, 센서 기판은 여기에 걸리지 않는다
  (11/29 실측: 조명 켠 화분 안쪽 최댓값 -8, 사진 전체 최댓값 13)
- 새 초록 점: 기준 사진의 같은 자리보다 DIFF_MIN 이상 더 초록이다 (처음부터 초록이던 것은 뺀다)
- 서로 붙은 새 초록 점을 한 덩어리로 묶고, BLOB_MIN 점보다 작은 덩어리는 잡음으로 버린다
- 옅은 새싹 기준(FARM_SPROUT_PALE=1, 아이폰 카메라): 갓 올라온 싹은 연노랑이라 G가 R보다 크지 않다. 그래서
  G - B가 PALE_MIN 이상이고 G - R이 PALE_RED 이상이며 밝기가 PALE_BRIGHT 이상인 점을 센다 (갈색 흙은 R이 커서, 펄라이트는
  G - B가 작아서 빠진다). 덩어리는 BLOB_MIN["pale"] 점부터. 12/13~14 아이폰 사진으로 맞췄다 (다른 곳 오탐 0)
- 화분이나 카메라가 조금 움직여도 되게, 화분 둘레를 기준 사진과 맞춰 본 뒤(최대 ±MAX_SHIFT 비율) 타원을 그만큼 옮긴다.
  조명 아래에서 흙과 뒤쪽 검은 천의 색이 거의 같아 색으로 화분을 찾을 수는 없다. 대신 밝은 화분 테두리와 벽이 맞춰 보는 기준이 된다
  불을 모두 꺼서 한쪽 사진만 어두우면 맞추지도, 카메라가 옮겨졌는지 비교하지도 않는다 (comparable)
"""

import colorsys
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SCALE = 3
GREEN_MIN = 10
FLOWER_SAT_MIN = 40                          # 꽃: 채도(%) 이상. 아래 색상 범위 안이고 밝기 30% 이상인 점
FLOWER_VALUE_MIN = 0.30
FLOWER_HUE = (290, 6)                        # 색상(도): 290~360과 0~6. 7~20(갈색 흙, 붉은 줄기)은 뺀다
DIFF_MIN = 15
PALE_MIN = 10                                # 옅은 새싹: G - B
PALE_RED = -8                                # 옅은 새싹: G - R이 이보다 작으면 갈색(흙, 코코넛 섬유)
PALE_BRIGHT = 60                             # 옅은 새싹: 이보다 어두운 점은 보지 않는다
PALE_DIFF = 12                               # 옅은 새싹: 기준 사진보다 이만큼 더 노르스름하다
MARK_COLOR = (255, 140, 80)                  # 알림 사진에 치는 원
MARK_RADIUS = 0.024                          # 원 반지름 (사진 긴 변 대비). 싹은 몇 px라 둘레에 넉넉히 친다
RAW_BRIGHT_MIN = 18                          # 웹캠 합치기: 원래 화분 밝기가 이보다 낮으면 조명이 꺼진 것
TARGET_BRIGHT = 70                           # 합친 사진의 화분 밝기 목표 (아이폰 사진과 비슷하게)
MAX_GAIN = 3.0
# 꽃: 기준 사진에서 이미 자홍~분홍~빨강 계열(색상 270~360°, 0~20°)이고 채도 25% 이상, 밝기 22% 이상이던 자리와
# 그 둘레 2점은 보지 않는다. 포스터와 그 가장자리 띠는 노출에 따라 색이 꽃 범위로 넘어오기 때문이다 (11/29 타임랩스).
# 뒤쪽 검은 천(밝기 약 17%)은 빼지 않으므로 그 앞에 핀 꽃은 잡는다.
STATIC_HUE = (270, 20)                       # 230으로 넓히면 보랏빛 조명 아래 뒤쪽 천까지 빠져 꽃을 놓친다 (11/29 비교)
STATIC_SAT_MIN = 0.25
STATIC_VALUE_MIN = 0.22
STATIC_GROW = 2
BLOB_MIN = {"green": 4, "pale": 2, "red": 20}          # 1/3 크기 기준 점 수. 꽃은 2~3cm라 원본 수백 점이므로 크게 잡는다
DEFAULT_ROI = (0.468, 0.706, 0.278, 0.073)   # 11/29 20:45 카메라 위치 기준, 화분 테두리까지 넉넉히
BLOOM_ROI = (0.468, 0.461, 0.315, 0.253)     # 화분 위 식물 전체 (y 약 400~1372px, 1080x1920 기준). 맨 위 조명 빛 번짐은 뺀다
CENTER_RADIUS = 0.4                          # 타원 반지름 대비 이 안쪽은 "중앙"
MAX_SHIFT = 0.09                             # 맞춰 볼 이동 범위 (사진 가로 대비, 1080px 사진에서 약 ±97px)
# 카메라가 옮겨졌는지: 화분 밖 장면의 흑백 상관계수가 (화분에 맞춘 이동과 이동 없음 둘 다) 이보다 낮거나,
# 화분이 사진 가로의 SHIFT_LIMIT 비율만큼 움직였으면 옮긴 것 (화분은 맞춰 따라가므로 가로 이동은 이 값으로만 잡힌다).
# 11/30~12/1 아이폰 낮 사진 16장(고정 상태): 상관 0.992~1.000, 이동 0.
# 합성 시험(1080px): 1도 돌림 0.896, 2% 확대 0.926, 3% 확대 0.871, 가로 1%(12px) 이동은 이동으로 잡힘.
# 11/29~30 기록에는 카메라가 그대로인데 0.86까지 내려간 때도 있어서, 알림은 두 번 연속일 때만 보낸다.
MATCH_MIN = 0.90
SHIFT_LIMIT = 0.01
MATCH_SIDE = 128
OUTLINE_SIDE = 160                           # 윤곽선 비교: 긴 변을 이 크기로 줄인다
OUTLINE_NEAR = 6                             # 윤곽선 세기를 나눌 둘레 평균의 반지름
# 두 사진 중 하나만 어두우면(불을 모두 끔) 위치를 맞추거나 비교하지 않는다. 2026-12-23 23:50 아이폰 오탐: 작은 LED 불빛만 남은 화면(전체 밝기 13)에서
# 화분 맞추기가 9% 빗나가 반짝이는 화분 벽을 흙으로 재는 바람에(밝기 26) 어두운 사진으로 건너뛰지 못했다. 이런 사진은 카메라가 제자리여도
# 윤곽선 상관이 0.33까지 떨어져, 가로 3% 옮긴 것(0.41 이하)과 구분되지 않는다.
# 전체 밝기 실측(12/14~24): 아이폰은 조명이나 실내등을 켜면 57 이상, 모두 끄면 12~28. 웹캠(합친 사진)은 켜도 32부터라 비율을 함께 본다.
DARK_LUMA = 40                               # 사진 전체 평균 밝기(0~255)가 이보다 어둡고
DARK_RATIO = 0.5                             # 다른 사진의 이 비율보다도 어두울 때


PALE_SETTINGS = ("PALE_MIN", "PALE_RED", "PALE_BRIGHT", "PALE_DIFF")   # FARM_PALE_MIN처럼 카메라·화분마다 바꿀 수 있다


def pale_overrides(env):
    """환경 변수로 받은 옅은 새싹 기준. 흙 색과 노이즈가 카메라·화분마다 달라 값이 다르다."""
    for name in PALE_SETTINGS:
        if env.get("FARM_" + name):
            globals()[name] = int(env["FARM_" + name])
    if env.get("FARM_PALE_BLOB_MIN"):
        BLOB_MIN["pale"] = int(env["FARM_PALE_BLOB_MIN"])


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
    "pale": lambda r, g, b: max(0, g - b) if g - r >= PALE_RED else 0,   # 연두~연노랑 정도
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


def bloom_from_soil(soil):
    """흙 타원에서 꽃을 찾을 영역(화분 위 식물 전체)을 만든다. 카메라를 옮겨 흙 위치가 바뀌면 함께 따라간다."""
    cx, cy, rx, ry = soil
    return (cx, cy - ry * 3.36, rx * 1.133, ry * 3.47)


def scene_match(frame, baseline, shift, exclude):
    """이동(shift, 원본 px)을 맞춘 두 사진의 흑백 상관계수. exclude의 타원(흙, 식물 자리)은 자라면 달라지므로 뺀다."""
    from PIL import Image
    width, height = frame.size
    scale = MATCH_SIDE / max(width, height)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    sx, sy = shift
    # 줄이기 전에 원본에서 이동을 맞춘다 (줄인 뒤에 맞추면 반 점씩 어긋나 가는 철망이 달라 보인다)
    now = frame.convert("L").crop((sx, sy, sx + width, sy + height)).resize(size, Image.BOX).load()
    before = baseline.convert("L").resize(size, Image.BOX).load()
    w, h = size
    left, top = max(0.0, -sx * scale), max(0.0, -sy * scale)                   # 맞춘 뒤에도 두 사진에 모두 있는 부분
    right, bottom = min(w, (width - sx) * scale), min(h, (height - sy) * scale)
    ellipses = [(r[0] * w, r[1] * h, r[2] * w * 1.05, r[3] * h * 1.05) for r in exclude]
    pairs = []
    for y in range(int(top + 0.999), int(bottom)):
        for x in range(int(left + 0.999), int(right)):
            if any(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1 for cx, cy, rx, ry in ellipses):
                continue
            pairs.append((now[x, y], before[x, y]))
    if len(pairs) < w * h * 0.15:
        return None                                   # 비교할 화분 밖 장면이 너무 적으면 판단하지 않는다
    count = len(pairs)
    mean_a = sum(a for a, _ in pairs) / count
    mean_b = sum(b for _, b in pairs) / count
    top = sum((a - mean_a) * (b - mean_b) for a, b in pairs)
    bottom = (sum((a - mean_a) ** 2 for a, _ in pairs) * sum((b - mean_b) ** 2 for _, b in pairs)) ** 0.5
    return top / bottom if bottom > count * 4 else None   # 밋밋한 장면(상관을 잴 무늬가 없음)은 판단하지 않는다


def luma(image):
    """사진 전체 평균 밝기(0~255)."""
    return sum(image.convert("L").resize((64, 64)).getdata()) / 4096


def comparable(one, other):
    """두 사진의 위치를 비교할 수 있는지. 하나만 어두우면(불을 모두 끔) 보이는 윤곽이 달라 비교할 수 없다."""
    dark, light = sorted((luma(one), luma(other)))
    return dark >= DARK_LUMA or dark >= light * DARK_RATIO


def outlines(image):
    """밝기 변화가 큰 자리(윤곽선)의 지도. 둘레 평균으로 나눠 조명의 밝기·색이 달라도 비슷한 값이 되게 한다."""
    from PIL import Image
    scale = OUTLINE_SIDE / max(image.size)
    small = image.convert("L").resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.BOX)
    w, h = small.size
    p = small.load()
    edge = [[0.0] * w for _ in range(h)]
    total = [[0.0] * (w + 1) for _ in range(h + 1)]
    for y in range(h):
        row = 0.0
        for x in range(w):
            if 0 < x < w - 1 and 0 < y < h - 1:
                edge[y][x] = abs(p[x + 1, y] - p[x - 1, y]) + abs(p[x, y + 1] - p[x, y - 1])
            row += edge[y][x]
            total[y + 1][x + 1] = total[y][x + 1] + row
    for y in range(h):
        top, bottom = max(0, y - OUTLINE_NEAR), min(h, y + OUTLINE_NEAR + 1)
        for x in range(w):
            left, right = max(0, x - OUTLINE_NEAR), min(w, x + OUTLINE_NEAR + 1)
            mean = (total[bottom][right] - total[top][right] - total[bottom][left] + total[top][left]) / ((bottom - top) * (right - left))
            edge[y][x] = min(3.0, edge[y][x] / (mean + 4))
    return edge, w, h


def outline_match(frame, baseline, exclude):
    """카메라가 제자리인지: 옮기지 않고(1점 이내) 겹쳐 본 윤곽선의 상관계수. 무늬가 없으면 None.
    12/21~23 아이폰: 제자리면 조명이 켜지거나 꺼져도 0.61 이상, 가로의 3%를 옮기거나 3도 기울이면 0.39 이하."""
    if frame.size != baseline.size:
        return None
    now, w, h = outlines(frame)
    before, _, _ = outlines(baseline)
    keep = [(x, y) for y in range(2, h - 2) for x in range(2, w - 2)
            if not any(((x / w - r[0]) / (r[2] * 1.05)) ** 2 + ((y / h - r[1]) / (r[3] * 1.05)) ** 2 <= 1 for r in exclude)]
    best = None
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            n = len(keep)
            sa = sb = aa = bb = ab = 0.0
            for x, y in keep:
                a, b = now[y + dy][x + dx], before[y][x]
                sa += a
                sb += b
                aa += a * a
                bb += b * b
                ab += a * b
            if not n:
                return None
            va, vb = aa - sa * sa / n, bb - sb * sb / n
            if va > n * 0.01 and vb > n * 0.01:
                value = (ab - sa * sb / n) / (va * vb) ** 0.5
                best = value if best is None else max(best, value)
    return best


def analyse(frame, baseline, roi, mode="green", anchor=None, blob_ratio=None, other=None):
    """anchor: 위치를 맞출 때 쓸 영역 (꽃은 화분 테두리). 없으면 roi로 맞춘다. other: 같은 사진에 있는 다른 화분의 흙."""
    threshold = {"red": FLOWER_SAT_MIN, "pale": PALE_MIN}.get(mode, GREEN_MIN)
    diff = PALE_DIFF if mode == "pale" else DIFF_MIN
    floor = PALE_BRIGHT if mode == "pale" else 0
    shift_x = shift_y = 0
    lined_up = baseline is not None and comparable(frame, baseline)
    if lined_up:
        shift_x, shift_y = find_shift(frame, baseline, anchor or roi)
    width, height = frame.size
    moved = (roi[0] + shift_x / width, roi[1] + shift_y / height, roi[2], roi[3])
    now = excess_map(frame, moved, mode)
    if not now:
        raise ValueError("화분 영역이 사진 밖이에요")
    before = excess_map(baseline, roi, mode) if baseline is not None else {}
    sx, sy = round(shift_x / SCALE), round(shift_y / SCALE)
    hits = [p for p, (ex, bright, _, _) in now.items() if ex >= threshold and bright >= floor]

    if mode == "red":
        # 꽃: 기준 사진에서 이미 꽃 색이던 자리(분홍 포스터, 붉은 전선)와 바로 옆은 보지 않는다.
        # 그런 자리는 조명·노출에 따라 채도가 조금씩 변해서 "더 진해졌다"로 세면 오탐이 된다 (11/29 타임랩스에서 확인)
        static = {(x + sx, y + sy) for x, y in static_spots(baseline, roi)} if baseline is not None else set()
        new = [p for p in hits if p not in static]
    else:
        def is_new(p):
            if baseline is None:
                return True
            old = before.get((p[0] - sx, p[1] - sy))
            # 기준 사진에 짝이 없는 점(사진이나 타원 가장자리)은 비교할 수 없으니 세지 않는다 (11/30 웹캠: 화분이 사진 위쪽에 걸쳐 오탐)
            return old is not None and now[p][0] - old[0] >= diff
        new = [p for p in hits if is_new(p)]
    smallest = BLOB_MIN[mode]
    if blob_ratio and mode != "red":                # 화분이 크게 찍히면 싹도 크게 찍힌다
        smallest = max(smallest, round(blob_ratio * len(now)))
    match = outline = None
    moved_camera = False
    if lined_up:
        soil = anchor or roi
        exclude = [soil, roi] if mode == "red" else [soil]
        if other:
            exclude.append(other)
        # 화분에 맞춘 이동으로 장면이 맞으면 카메라가 조금 움직인 것, 이동 없이 맞으면 화분만 밀린 것.
        # 둘 다 아니면 카메라를 옮긴 것으로 본다
        scores = [scene_match(frame, baseline, offset, exclude) for offset in {(shift_x, shift_y), (0, 0)}]
        match = max((v for v in scores if v is not None), default=None)
        moved_camera = (match is not None and match < MATCH_MIN) or max(abs(shift_x), abs(shift_y)) >= SHIFT_LIMIT * width
        if moved_camera:                               # 옮겨진 것 같을 때만 잰다: 조명만 바뀐 것인지 가려내는 값
            outline = outline_match(frame, baseline, exclude)
    found = []
    for group in blobs(new):
        if len(group) < smallest:
            continue
        u = sum(now[p][2] for p in group) / len(group)
        v = sum(now[p][3] for p in group) / len(group)
        # box: 지금 사진의 상자(px). at: 기준 사진에 맞춘 상자(사진 크기 비율). 같은 자리인지 비교하고 자료를 자를 때 쓴다
        xs, ys = [p[0] for p in group], [p[1] for p in group]
        box = [min(xs) * SCALE, min(ys) * SCALE, (max(xs) + 1) * SCALE, (max(ys) + 1) * SCALE]
        at = [round((box[0] - shift_x) / width, 4), round((box[1] - shift_y) / height, 4),
              round((box[2] - shift_x) / width, 4), round((box[3] - shift_y) / height, 4)]
        found.append({"px": len(group), "zone": zone_name(u, v), "box": box, "at": at})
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
        "match": None if match is None else round(match, 3),
        "outline": None if outline is None else round(outline, 3),
        "moved": moved_camera,
        "size": [width, height],
        "blob_min": smallest,
    }


def stack(paths, out, roi):
    """어두운 웹캠용: 사진 여러 장을 평균해 노이즈를 줄이고, 화분 밝기가 TARGET_BRIGHT쯤 되게 밝혀 out에 저장한다.
    웹캠의 자동 색 보정은 시간에 따라 흔들려서(11/30 아침에 초록빛이 오르내림), 화분 영역의 평균이 회색이 되게
    색 채널을 맞춘다. 작은 싹은 평균에 거의 영향이 없어 초록으로 남는다.
    원래 너무 어두우면(조명 꺼짐) 밝히지 않는다. 그러면 확인 단계에서 어두운 사진으로 건너뛴다."""
    from PIL import Image, ImageDraw, ImageStat
    frames = []
    for path in paths:
        image = Image.open(path).convert("RGB")
        if frames and image.size != frames[0].size:
            continue
        frames.append(image)
    if not frames:
        raise ValueError("합칠 사진이 없어요")
    grid = excess_map(frames[len(frames) // 2], roi)
    if not grid:
        raise ValueError("화분 영역이 사진 밖이에요")
    raw = sum(item[1] for item in grid.values()) / len(grid)
    gain = min(MAX_GAIN, max(1.0, TARGET_BRIGHT / raw)) if raw >= RAW_BRIGHT_MIN else 1.0
    table = [min(255, int(value * gain + 0.5)) for value in range(256)] * 3
    mean = frames[0].point(table)
    for count, image in enumerate(frames[1:], start=2):
        mean = Image.blend(mean, image.point(table), 1 / count)
    if raw >= RAW_BRIGHT_MIN:                 # 어두운 사진은 색도 건드리지 않는다
        width, height = mean.size
        cx, cy, rx, ry = roi[0] * width, roi[1] * height, roi[2] * width, roi[3] * height
        mask = Image.new("L", mean.size, 0)
        ImageDraw.Draw(mask).ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=255)
        averages = ImageStat.Stat(mean, mask).mean
        level = sum(averages) / 3
        balance = []
        for average in averages:
            scale = min(1.5, max(0.67, level / max(1.0, average)))
            balance.extend(min(255, int(value * scale + 0.5)) for value in range(256))
        mean = mean.point(balance)
    mean.save(out, "JPEG", quality=95)
    return {"ok": True, "frames": len(frames), "raw_bright": round(raw), "gain": round(gain, 2)}


def mark(path, out, boxes):
    """알림에 붙일 사진: 감지한 자리(지금 사진의 상자, px)마다 원을 쳐서 out에 저장한다."""
    from PIL import Image, ImageDraw
    image = Image.open(path).convert("RGB")
    draw = ImageDraw.Draw(image)
    side = max(image.size)
    for x0, y0, x1, y1 in boxes:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        radius = max(side * MARK_RADIUS, max(x1 - x0, y1 - y0))
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=MARK_COLOR,
                     width=max(3, round(side * 0.0035)))
    image.save(out, "JPEG", quality=92)
    return {"ok": True, "marks": len(boxes)}


def sharpness(image, roi):
    """화분 둘레의 선명도(초점). 같은 구도에서 클수록 또렷하다."""
    from PIL import ImageFilter, ImageStat
    width, height = image.size
    small = image.convert("L").resize((max(1, width // 2), max(1, height // 2)))
    w, h = small.size
    box = (max(0, int((roi[0] - roi[2] * 1.2) * w)), max(0, int((roi[1] - roi[3] * 1.2) * h)),
           min(w, int((roi[0] + roi[2] * 1.2) * w)), min(h, int((roi[1] + roi[3] * 1.2) * h)))
    if box[2] - box[0] < 8 or box[3] - box[1] < 8:
        return 0.0
    edges = small.crop(box).filter(ImageFilter.FIND_EDGES)
    return round(ImageStat.Stat(edges.crop((1, 1, edges.width - 1, edges.height - 1))).rms[0], 1)


def main():
    args = sys.argv[1:]
    if args[:1] == ["--locate"]:
        try:
            from PIL import Image
            import pot_locate
            frame = Image.open(args[1]).convert("RGB")
            found = None if os.environ.get("FARM_NO_LOCATE") else pot_locate.locate(frame)
            roi = found["roi"] if found else parse_roi(os.environ.get("FARM_SPROUT_ROI", ""))
            soil = excess_map(frame, roi)
            result = {"ok": True, "found": found, "sharpness": sharpness(frame, roi),
                      "bright": round(sum(item[1] for item in soil.values()) / len(soil)) if soil else 0}
        except ImportError:
            result = {"ok": False, "error": "Pillow가 없어요. FARM_IMAGE_PYTHON에 Pillow가 있는 파이썬을 지정해 주세요"}
        except Exception as exc:
            result = {"ok": False, "error": "{}: {}".format(exc.__class__.__name__, exc)[:200]}
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    if args[:1] == ["--stack"]:
        try:
            if len(args) < 3:
                raise ValueError("사용: sprout_check.py --stack <결과.jpg> <사진.jpg> ...")
            result = stack(args[2:], args[1], parse_roi(os.environ.get("FARM_SPROUT_ROI", "")))
        except ImportError:
            result = {"ok": False, "error": "Pillow가 없어요. FARM_IMAGE_PYTHON에 Pillow가 있는 파이썬을 지정해 주세요"}
        except Exception as exc:
            result = {"ok": False, "error": "{}: {}".format(exc.__class__.__name__, exc)[:200]}
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    pale = os.environ.get("FARM_SPROUT_PALE") == "1"
    if args[:1] == ["--mark"]:
        try:
            if len(args) < 4:
                raise ValueError("사용: sprout_check.py --mark <결과.jpg> <사진.jpg> <x0,y0,x1,y1> ...")
            result = mark(args[2], args[1], [[float(v) for v in box.split(",")] for box in args[3:]])
        except ImportError:
            result = {"ok": False, "error": "Pillow가 없어요. FARM_IMAGE_PYTHON에 Pillow가 있는 파이썬을 지정해 주세요"}
        except Exception as exc:
            result = {"ok": False, "error": "{}: {}".format(exc.__class__.__name__, exc)[:200]}
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    mode = "red" if "--red" in args else "pale" if pale else "green"
    args = [a for a in args if a != "--red"]
    try:
        from PIL import Image
        if len(args) not in (1, 2):
            raise ValueError("사용: sprout_check.py [--red] <사진.jpg> [<기준 사진.jpg>]")
        soil = parse_roi(os.environ.get("FARM_SPROUT_ROI", ""))
        if os.environ.get("FARM_GREEN_BLOB_MIN"):     # 카메라마다 화분이 찍히는 크기가 다르다
            BLOB_MIN["green"] = int(os.environ["FARM_GREEN_BLOB_MIN"])
        if mode == "red":
            roi = parse_roi(os.environ["FARM_BLOOM_ROI"]) if os.environ.get("FARM_BLOOM_ROI") else bloom_from_soil(soil)
        else:
            roi = soil
        pale_overrides(os.environ)
        ratio = float(os.environ["FARM_GREEN_BLOB_RATIO"]) if os.environ.get("FARM_GREEN_BLOB_RATIO") else None
        frame = Image.open(args[0]).convert("RGB")
        baseline = None
        if len(args) == 2:
            baseline = Image.open(args[1]).convert("RGB")
            if baseline.size != frame.size:
                baseline = baseline.resize(frame.size)
        other = parse_roi(os.environ["FARM_OTHER_ROI"]) if os.environ.get("FARM_OTHER_ROI") else None
        result = analyse(frame, baseline, roi, mode, anchor=soil, blob_ratio=ratio, other=other)
    except ImportError:
        result = {"ok": False, "error": "Pillow가 없어요. FARM_IMAGE_PYTHON에 Pillow가 있는 파이썬을 지정해 주세요"}
    except Exception as exc:  # 어떤 오류든 한 줄 JSON으로 알린다
        result = {"ok": False, "error": "{}: {}".format(exc.__class__.__name__, exc)[:200]}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
