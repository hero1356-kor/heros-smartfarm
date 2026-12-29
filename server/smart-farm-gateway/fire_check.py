#!/usr/bin/env python3
"""카메라 사진 여러 장에서 불꽃처럼 깜빡이는 밝은 주황빛을 찾는다. 게이트웨이(fire.py)가 부른다.

Pillow가 있는 파이썬으로 실행한다 (게이트웨이 자체는 표준 라이브러리만 쓴다).

사용: fire_check.py [--baseline 기준사진.jpg] <사진.jpg> <사진.jpg> ...   (같은 카메라가 1초쯤 간격으로 찍은 사진 2장 이상)
      fire_check.py --mark <결과.jpg> <사진.jpg> x0,y0,x1,y1 ...             (감지한 자리를 원으로 표시, 좌표는 0~1 비율)
      fire_check.py --compare <결과.jpg> <평소 사진.jpg> <지금 사진.jpg>      (왼쪽 평소, 오른쪽 지금으로 나란히 붙임)
환경 변수: FARM_FIRE_NEW_MIN, FARM_FIRE_FLICKER_MIN, FARM_FIRE_FLICKER_ALONE, FARM_HAZE_SCORE (아래 기준값을 카메라마다 바꿀 때)
출력: JSON 한 줄.
  {"ok": true, "flame": false, "smoke": false, "haze": {"evaluated": true, "score": 0.0, ...}, "light_changed": false, "luma": 71.2, ...}
  {"ok": false, "error": "..."}

판단 방법:
- 사진을 긴 변 320점으로 줄인다. 불꽃색(센 주황)은 R 200 이상, R-B 100 이상, 색상 15~57도인 점이다.
  피부, 흰 철망에 비친 노란 조명, 흙은 채도가 낮아 빠진다. 더 느슨한 기준(R 150 이상, R-B 60 이상)도 함께 본다.
- 깜빡임: 어떤 사진에서는 불꽃색인데 다른 사진에서는 느슨한 기준에도 못 드는 점. 불꽃은 1초 사이에 모양과 밝기가 크게 변하고,
  빨간 전선, 노란 조명 띠, 빨간 상자는 가만히 있어서 이 점이 거의 없다. 카메라 노이즈는 센 기준과 느슨한 기준 사이에서만 흔들려 빠진다.
  그리고 두 사진의 색이 뚜렷이 달라야 센다(FLICKER_RG, FLICKER_B). 카메라가 화면 전체의 밝기나 색(화이트밸런스)을 바꾼 것은 불꽃이 아니므로,
  불꽃색이 아닌 자리에서 잰 전체 변화를 먼저 맞춘 뒤에도 달라야 한다.
- 화면이 흔들림(unsteady): 불꽃색이 아닌 자리도 전체 변화를 맞춘 뒤에 색이 많이 다르면(UNSTEADY), 두 사진 사이에 카메라의 초점·노출이나
  방 불빛이 바뀐 것이다. 초점이 바뀌면 화면이 2%쯤 커지거나 작아지고 흐려져서 철망이 통째로 옮겨 가고, 붉은 빛이 비친 곳이 깜빡인 것처럼 보인다.
  흔들린 짝이 있으면 덩어리마다 증거를 더 본다(PROOF_MIN, PROOF_SHARE). 불꽃은 계속 깜빡이지만 카메라와 조명은 한두 번 바뀌고 만다.
    흔들리지 않은 짝도 있으면: 그 짝에서도 깜빡여야 한다
    모두 흔들렸으면: 바뀌었다가 되돌아온 점과 처음과 끝이 다른 점이 둘 다 있어야 하고, 기준 사진에 없던 불꽃색(PROOF_NEW)도 있어야 한다
- 새로 생김: 기준 사진(한 시간쯤 전의 평소 모습)에서 불꽃색이 아니던 자리의 불꽃색. 기준 사진이 없거나 조명이 바뀌었으면 이 판단은 쓰지 않는다.
- 조명이 바뀜(light_changed): 기준 사진 대비 전체 밝기가 크게 달라졌거나(LIGHT_RATIO), 빛 색이 크게 달라졌을 때(TINT_RATIO, 빨강/파랑 비율).
  아이폰은 자동 노출로 밝기를 맞춰 버려서 밝기만으로는 모른다. 2026-12-15 22:00 조명(흰 LED)이 꺼지고 실내등(주황)만 남았을 때
  밝기는 0.84배였지만 빨강/파랑 비율은 0.74에서 2.04(2.8배)가 됐고, 철망 대비가 줄어 연기로 잘못 봤다.
- 깜빡이는 점과 새로 생긴 점을 한 덩어리로 묶는다. 불꽃이라고 부르는 조건 (깜빡임은 꼭 있어야 한다. 가만히 있는 것은 절대 울리지 않는다):
    깜빡이는 점 FLICKER_MIN 이상이면서, 새로 생긴 점이 NEW_MIN 이상이거나 깜빡이는 점이 FLICKER_ALONE 이상
- 연기(뿌옇게 흐림): 기준 사진과 마지막 사진을 40점 블록으로 나눠, 블록마다 "지금 = a x 기준 + b"로 맞춰 본다.
  연기는 뒤의 장면 위에 뿌연 빛을 덮어서 대비가 줄고(a < HAZE_A_MAX) 뿌연 빛이 더해진다(b > 0). 이 b를 지금 평균 밝기로 나눈 값(v)은
  카메라 노출이 바뀌어도 변하지 않는다 (노출은 a만 바꾸고 b는 못 바꾼다). 기준 사진과 상관이 높아야 하므로(HAZE_R_MIN) 장면이 달라졌거나
  손·종이가 가린 경우는 빠진다. 평평한 곳(철망도 물체도 없는 벽)은 흐려져도 알 수 없어서 세지 않는다.
  구조가 있는 블록 중 흐려진 블록의 비율이 HAZE_SCORE 이상이면 연기 의심이다. 조명이 꺼진 어두운 사진(기준 또는 지금)은 보지 않는다
  (밤에는 못 본다). 기준 사진이 없어도 못 본다. 전체 밝기가 달라졌다고 건너뛰지는 않는다 (연기가 어두운 화면을 밝히는 것과 구분되지 않는다).
  초록·파랑이 거의 없고 빨강뿐인 화면(조명이 꺼지고 빨강 LED 빛만 남음)도 어두운 것으로 보고 건너뛴다 (노이즈에 흐림 점수가 흔들린다).
  빛 색이 크게 바뀌었으면 건너뛴다 (조명이 바뀐 것이다. 연기는 그 자리의 빛을 흩뜨려서 색을 거의 바꾸지 않는다). 건너뛴 까닭은 haze.skip.
- 진짜 불·연기는 시험할 수 없어서, 합성 불꽃·연기 사진으로 기준을 잡고 오탐은 지난 타임랩스 사진과 실시간 사진으로 맞췄다 (README)
"""

import json
import math
import os
import sys
from itertools import combinations
from operator import mul

LONG_SIDE = 320
STRICT_R = 200
STRICT_SPAN = 100                 # R - B
STRICT_HUE = (0.25, 0.95)         # (G-B)/(R-B): 15~57도
LOOSE_R = 150
LOOSE_SPAN = 60
LOOSE_HUE = (0.05, 1.0)
KNOWN_GROW = 5                    # 기준 사진의 불꽃색을 이만큼(MaxFilter 크기) 넓혀서 "이미 있던 것"으로 본다
MERGE_GROW = 5                    # 깜빡이는 점과 새 점을 한 덩어리로 묶는 크기 (불꽃 가장자리는 듬성듬성하다)
NEW_MIN = 6
FLICKER_MIN = 6
FLICKER_ALONE = 20
FLICKER_RG = 30                   # 깜빡인 점은 두 사진에서 빨강이나 초록이 이만큼(0~255) 다르거나, 파랑이 FLICKER_B만큼 달라야 한다.
FLICKER_B = 80                    # 2026-12-23 23:15 오탐: 조명이 꺼지고 주황 실내등만 켠 밤에 아이폰이 1초 사이 화이트밸런스를 바꿔 (빨강·초록 26 이하, 파랑만 30~60)
                                  # 빨강 LED가 비친 바닥과 철망이 불꽃색 기준을 넘나들었다. 불꽃은 그 자리의 색 자체가 바뀐다
UNSTEADY = 0.015                  # 불꽃색이 아닌 자리에서 전체 변화를 맞춘 뒤에도 색이 다른 점의 비율. 이 이상이면 두 사진 사이에 화면이 흔들린 것.
                                  # 2026-12-24 22:36~22:44 어두운 방에서 아이폰이 초점과 노출을 다시 맞출 때 0.02~0.13이었고(화재 오탐, 조명 잠금),
                                  # 가만히 있는 두 장은 대개 0.001 이하, 어둡고 노이즈가 많을 때도 0.01 이하였다
PROOF_MIN = 3                     # 화면이 흔들린 때 덩어리 안에 있어야 하는 증거 점: 이만큼, 그리고 깜빡인 점의 PROOF_SHARE 이상.
PROOF_SHARE = 0.10                # 흔들리지 않은 짝에서 깜빡인 점의 비율이 오탐은 0.07 이하, 합성 불꽃은 거의 0.28 이상이었다
PROOF_NEW = 20                    # 세 장이 모두 흔들렸으면 새로 생긴 불꽃색도 이만큼 있어야 한다 (기준 사진이 있을 때).
                                  # 그런 실제 사진을 섞은 31묶음에서 불꽃이 없는데 걸린 덩어리는 14점 이하, 합성 불꽃(높이 14점부터)은 85점 이상이었다
FRAME_GAIN = (0.5, 2.0)           # 화면 전체의 밝기·색 변화는 채널마다 이 배수 안에서 맞춘다
CALM_MIN = 0.3                    # 불꽃색이 아닌 자리가 화면의 이 비율보다 적으면 전체 변화를 재지 않는다 (맞추지 않고 그대로 비교)
LIGHT_RATIO = (0.7, 1.4)          # 기준 사진 대비 전체 밝기가 이 범위를 벗어나면 조명이 켜지거나 꺼진 것
TINT_RATIO = 2.0                  # 기준 사진 대비 빨강/파랑 비율이 이 배수 넘게 바뀌면 조명 색이 바뀐 것. 지난 타임랩스(한 시간 간격)에서
                                  # 조명 전환이 아닌 쌍은 1.2배 이하, 조명 전환은 2.4배 이상(12/15 22:00은 4.3배). 합성 연기(뿌연 빛 60%까지)는
                                  # 낮 1.42배, 실내등 밤 1.75배라 그 사이로 잡았다
HAZE_BLOCK = 40                   # 블록 한 변(점). 320점 사진이면 8x6칸 (세로 사진은 6x8칸)
HAZE_STRUCT_STD = 12              # 기준 사진 블록의 밝기 표준편차(0~255)가 이보다 작은 평평한 곳은 보지 않는다
HAZE_A_MAX = 0.85                 # 대비가 이만큼 이하로 남았을 때 (연기 25%면 0.75)
HAZE_V_MIN = 0.10                 # 덧씌운 뿌연 빛이 지금 밝기의 이 비율 이상
HAZE_R_MIN = 0.80                 # 기준 사진과의 상관 (같은 장면)
HAZE_SCORE = 0.30                 # 구조 있는 블록 중 흐려진 비율
HAZE_MIN_BLOCKS = 6               # 구조 있는 블록이 이보다 적으면 판단하지 않는다
ALIGN_REACH = 3                   # 지금 사진을 평소 사진에 맞출 때 이만큼(점)까지 밀어 본다. 웹캠이 조금씩 움직여도 철망 무늬가 어긋나 연기로 보이지 않게
                                  # (2026-12-19 21:45 웹캠: 320점 사진에서 1점만 어긋나도 흐림 점수가 0.0 → 0.31)
HAZE_DARK = 25                    # 전체 평균 밝기(0~255)가 이보다 어두우면 조명이 꺼진 것 (2026-12-30 00:01 luma 14.6 밤 노이즈 오탐으로 12->25 상향)
HAZE_DARK_OTHER = 12              # 초록·파랑 평균 밝기가 이보다 어두우면(빨강 LED 빛만 남은 화면) 어두운 것으로 본다.
                                  # 2026-12-19 06:02 조명이 꺼진 새벽 화면(밝기 14, R 33 G 6 B 8)을 연기로 잘못 봤다. 조명 켠 화면은 G·B가 수십이다
RELIGHT_SHIFT = 0.25              # 블록 평균 밝기가 이만큼(로그 비율, 약 28%) 넘게 밝아지거나 어두워지면 그 블록의 빛이 달라진 것
RELIGHT_CONTRAST_UP = 1.15        # 블록 대비(표준편차)가 이 배수 넘게 커지면 대비가 살아난 것. 연기·흐림은 대비를 키우지 않는다
RELIGHT_CLEAR_MIN = 6             # 흐려지지 않은 구조 블록이 이보다 적으면(화면 대부분이 흐려짐) 조명 재배치로 보지 않는다
RELIGHT_CLEAR_FRAC = 0.50         # 흐려지지 않은 구조 블록 중 밝기가 달라진 비율이 이 이상이고
RELIGHT_SHARPER = 4               # 그중 밝아지면서 대비까지 커진 블록이 이만큼 이상이며
RELIGHT_DARKER = 3                # 구조 블록 중 어두워진 블록이 이만큼 이상이면, 연기가 아니라 방 조명·카메라 처리로 빛 분포가 바뀐 것
                                  # 2026-12-29 22:25 아이폰: 22:16 조도 센서 65→38(방 조명 감소) 뒤 위쪽·화분은 밝아지고 대비가 커졌는데
                                  # 가운데 철망은 어두워지고 대비가 줄어, 흐림 점수 0.458로 연기 오탐·조명 잠금이 났다.
                                  # 전체 밝기비 1.27, 빛 색비 1.11이라 기존 조명 변화·색 변화 걸림돌에 걸리지 않았다.
COMPARE_SIDE = 800                # 비교 사진 한 쪽의 긴 변
MARK_COLOR = (0, 220, 255)        # 불꽃 위에서 눈에 띄도록 청록
MARK_PAD = 0.03


def settings():
    values = {"NEW_MIN": NEW_MIN, "FLICKER_MIN": FLICKER_MIN, "FLICKER_ALONE": FLICKER_ALONE, "HAZE_SCORE": HAZE_SCORE}
    for name in values:
        text = os.environ.get("FARM_FIRE_" + name) or (os.environ.get("FARM_" + name) if name.startswith("HAZE") else None)
        if text:
            values[name] = float(text) if name == "HAZE_SCORE" else int(text)
    return values


def load(path):
    """긴 변 LONG_SIDE로 줄인 RGB 사진. JPEG는 처음부터 작게 풀어 빠르다."""
    from PIL import Image
    image = Image.open(path)
    image.draft("RGB", (LONG_SIDE * 2, LONG_SIDE * 2))
    image = image.convert("RGB")
    scale = LONG_SIDE / max(image.size)
    return image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))


def masks(image):
    """(센 기준 마스크, 느슨한 기준 마스크, 전체 밝기). 마스크는 'L' 사진 (불꽃색이면 255)."""
    from PIL import Image
    pixels = image.getdata()
    strict = bytearray(len(pixels))
    loose = bytearray(len(pixels))
    for index, (r, g, b) in enumerate(pixels):
        if r < LOOSE_R or g > r:
            continue
        span = r - b
        if span < LOOSE_SPAN:
            continue
        hue = (g - b) / span
        if not LOOSE_HUE[0] <= hue <= LOOSE_HUE[1]:
            continue
        loose[index] = 255
        if r >= STRICT_R and span >= STRICT_SPAN and STRICT_HUE[0] <= hue <= STRICT_HUE[1]:
            strict[index] = 255
    size = image.size
    return (Image.frombytes("L", size, bytes(strict)), Image.frombytes("L", size, bytes(loose)),
            sum(image.convert("L").resize((64, 64)).getdata()) / 4096)


def tint(image):
    """빛 색: log(빨강/파랑). 흰 LED는 0 근처(조금 푸름), 주황 실내등은 크다."""
    import math
    from PIL import ImageStat
    r, _, b = ImageStat.Stat(image.convert("RGB").resize((64, 64))).mean[:3]
    return math.log((r + 4) / (b + 4))


def other_light(image):
    """초록·파랑 평균 밝기(0~255). 빨강 LED 빛만 남은 어두운 화면은 이 값이 아주 낮다."""
    from PIL import ImageStat
    _, g, b = ImageStat.Stat(image.convert("RGB").resize((64, 64))).mean[:3]
    return (g + b) / 2


def grow(mask, size):
    from PIL import ImageFilter
    return mask.filter(ImageFilter.MaxFilter(size))


def union(items):
    from PIL import ImageChops
    result = items[0]
    for item in items[1:]:
        result = ImageChops.lighter(result, item)
    return result


def differs(one, other):
    """두 사진에서 색이 뚜렷이 다른 점 (빨강·초록 FLICKER_RG 이상, 또는 파랑 FLICKER_B 이상)."""
    from PIL import ImageChops
    bands = ImageChops.difference(one, other).split()
    return union([band.point([255 if value >= limit else 0 for value in range(256)])
                  for band, limit in zip(bands, (FLICKER_RG, FLICKER_RG, FLICKER_B))])


def match(one, other, calm):
    """one을 other와 같은 밝기·색으로 맞춘 사진. calm(불꽃색이 아닌 자리)의 채널별 평균 비율로 맞춘다."""
    from PIL import ImageStat
    if ImageStat.Stat(calm).mean[0] < 255 * CALM_MIN:
        return one
    table = []
    for before, after in zip(ImageStat.Stat(one, calm).mean, ImageStat.Stat(other, calm).mean):
        gain = min(FRAME_GAIN[1], max(FRAME_GAIN[0], (after + 4) / (before + 4)))
        table += [min(255, round(value * gain)) for value in range(256)]
    return one.point(table)


def flickering(frames, seen):
    """사진을 두 장씩 견준다. 돌려주는 값: ({(앞, 뒤): 깜빡인 점}, {(앞, 뒤): 흔들림}).
    깜빡인 점: 한 장에서는 불꽃색인데 다른 장에서는 느슨하게 봐도 아니고, 화면 전체의 밝기·색 변화를 맞춘 뒤에도 색이 뚜렷이 다른 점.
    흔들림: 불꽃색이 아닌 자리에서 전체 변화를 맞춘 뒤에도 색이 다른 점의 비율(0~1). 그런 자리가 너무 적으면 재지 않는다(0)."""
    from PIL import Image, ImageChops, ImageStat
    pairs, shakes = {}, {}
    for i, j in combinations(range(len(frames)), 2):
        calm = ImageChops.invert(ImageChops.lighter(seen[i][1], seen[j][1]))
        pairs[i, j] = Image.new("L", frames[i].size, 0)
        for one, other in ((i, j), (j, i)):
            points = ImageChops.darker(seen[one][0], ImageChops.invert(seen[other][1]))
            if points.getbbox():
                points = ImageChops.darker(points, differs(frames[one], frames[other]))
            if points.getbbox():
                points = ImageChops.darker(points, differs(match(frames[one], frames[other], calm), frames[other]))
            pairs[i, j] = ImageChops.lighter(pairs[i, j], points)
        measured = ImageStat.Stat(calm).mean[0] >= 255 * CALM_MIN
        shakes[i, j] = ImageStat.Stat(differs(match(frames[i], frames[j], calm), frames[j]), calm).mean[0] / 255 if measured else 0.0
    return pairs, shakes


def proofs(pairs, still, count):
    """화면이 흔들린 때 불꽃이라면 덩어리마다 점이 있어야 하는 마스크들. still: 흔들리지 않은 짝."""
    from PIL import ImageChops
    if still:
        return [union([pairs[pair] for pair in still])]
    returned = [ImageChops.darker(ImageChops.darker(pairs[i, j], pairs[j, k]), ImageChops.invert(pairs[i, k]))
                for i, j, k in combinations(range(count), 3)]
    return [union(returned), pairs[0, count - 1]]


def components(mask):
    """붙어 있는 점들의 (점 목록). 8방향."""
    width, height = mask.size
    data = mask.tobytes()
    seen = bytearray(len(data))
    found = []
    for start in range(len(data)):
        if not data[start] or seen[start]:
            continue
        stack, points = [start], []
        seen[start] = 1
        while stack:
            index = stack.pop()
            points.append(index)
            x, y = index % width, index // width
            for ny in range(max(0, y - 1), min(height, y + 2)):
                for nx in range(max(0, x - 1), min(width, x + 2)):
                    neighbour = ny * width + nx
                    if data[neighbour] and not seen[neighbour]:
                        seen[neighbour] = 1
                        stack.append(neighbour)
        found.append(points)
    return found


def align(now, base, reach=None):
    """now를 base에 가장 잘 겹치는 자리로 가로세로 reach점 안에서 밀어 (사진, (dx, dy))를 돌려준다. 이득이 거의 없거나 reach를 넘게 움직였으면 그대로 둔다."""
    from PIL import ImageChops, ImageStat
    reach = ALIGN_REACH if reach is None else reach
    width, height = base.size
    if reach <= 0 or now.size != base.size or width <= reach * 4 or height <= reach * 4:
        return now, (0, 0)
    box = (reach, reach, width - reach, height - reach)
    ref = base.convert("L").crop(box)
    gray = now.convert("L")
    zero = ImageStat.Stat(ImageChops.difference(ref, gray.crop(box))).mean[0]
    best, best_diff = (0, 0), zero
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            if dx == 0 and dy == 0:
                continue
            diff = ImageStat.Stat(ImageChops.difference(ref, ImageChops.offset(gray, dx, dy).crop(box))).mean[0]
            if diff < best_diff:
                best, best_diff = (dx, dy), diff
    if best == (0, 0) or best_diff > zero * 0.9 or max(abs(best[0]), abs(best[1])) >= reach:
        return now, (0, 0)      # 이득이 없거나, 밀 수 있는 끝까지 가야 맞는다면 더 크게 움직인 것이라 맞추지 않는다
    return ImageChops.offset(now, best[0], best[1]), best


def haze(now, base, limits=None):
    """뿌옇게 흐려진 정도. now, base: 같은 크기의 PIL 사진 (지금, 평소). 블록마다 지금 = a x 평소 + b 로 맞춰 본다."""
    limits = limits or settings()
    width, height = now.size
    cols, rows = width // HAZE_BLOCK, height // HAZE_BLOCK
    result = {"evaluated": cols > 0 and rows > 0, "score": 0.0, "structured": 0, "hazed": 0, "cells": []}
    if not result["evaluated"]:
        return result
    gx, gy = list(base.convert("L").getdata()), list(now.convert("L").getdata())
    count = HAZE_BLOCK * HAZE_BLOCK
    for row in range(rows):
        for col in range(cols):
            sx = sy = sxx = syy = sxy = 0
            for y in range(row * HAZE_BLOCK, (row + 1) * HAZE_BLOCK):
                start = y * width + col * HAZE_BLOCK
                xs, ys = gx[start:start + HAZE_BLOCK], gy[start:start + HAZE_BLOCK]
                sx += sum(xs)
                sy += sum(ys)
                sxx += sum(map(mul, xs, xs))
                syy += sum(map(mul, ys, ys))
                sxy += sum(map(mul, xs, ys))
            mean_x, mean_y = sx / count, sy / count
            var_x, var_y, cov = sxx / count - mean_x ** 2, syy / count - mean_y ** 2, sxy / count - mean_x * mean_y
            if var_x < HAZE_STRUCT_STD ** 2:
                continue
            result["structured"] += 1
            if var_y <= 0 or mean_y <= 0:
                continue
            slope = cov / var_x
            veil = (mean_y - slope * mean_x) / mean_y
            if cov / (var_x * var_y) ** 0.5 >= HAZE_R_MIN and 0 < slope <= HAZE_A_MAX and veil >= HAZE_V_MIN:
                result["hazed"] += 1
                result["cells"].append([col, row])
    if result["structured"] >= HAZE_MIN_BLOCKS:
        result["score"] = round(result["hazed"] / result["structured"], 3)
    result["smoke"] = result["structured"] >= HAZE_MIN_BLOCKS and result["score"] >= limits["HAZE_SCORE"]
    return result


def relit(now, base):
    """연기가 아니라 빛 분포가 바뀐 화면인지.
    연기는 덮인 곳의 대비를 줄이고 어두운 곳을 밝히며, 덮이지 않은 곳은 그대로 두거나 노출만큼 고르게 바뀐다.
    그래서 흐려지지 않은 구조 블록의 밝기가 제각각 크게 달라지고, 밝아지면서 대비까지 커진 블록과 어두워진 블록이 함께 있으면
    방 조명이나 카메라 노출·잡음 제거가 바뀐 것으로 본다. 블록 통계는 haze()와 같은 40점 블록이다."""
    width, height = now.size
    cols, rows = width // HAZE_BLOCK, height // HAZE_BLOCK
    if cols <= 0 or rows <= 0:
        return False
    gx, gy = list(base.convert("L").getdata()), list(now.convert("L").getdata())
    count = HAZE_BLOCK * HAZE_BLOCK
    clear = []
    darker = 0
    for row in range(rows):
        for col in range(cols):
            sx = sy = sxx = syy = sxy = 0
            for y in range(row * HAZE_BLOCK, (row + 1) * HAZE_BLOCK):
                start = y * width + col * HAZE_BLOCK
                xs, ys = gx[start:start + HAZE_BLOCK], gy[start:start + HAZE_BLOCK]
                sx += sum(xs)
                sy += sum(ys)
                sxx += sum(map(mul, xs, xs))
                syy += sum(map(mul, ys, ys))
                sxy += sum(map(mul, xs, ys))
            mean_x, mean_y = sx / count, sy / count
            var_x, var_y, cov = sxx / count - mean_x ** 2, syy / count - mean_y ** 2, sxy / count - mean_x * mean_y
            if var_x < HAZE_STRUCT_STD ** 2:
                continue
            shift = math.log((mean_y + 4) / (mean_x + 4))
            if shift < -RELIGHT_SHIFT:
                darker += 1
            hazed = False
            if var_y > 0 and mean_y > 0:
                slope = cov / var_x
                veil = (mean_y - slope * mean_x) / mean_y
                hazed = cov / (var_x * var_y) ** 0.5 >= HAZE_R_MIN and 0 < slope <= HAZE_A_MAX and veil >= HAZE_V_MIN
            if not hazed:
                contrast = ((max(var_y, 0) ** 0.5) + 1) / ((var_x ** 0.5) + 1)
                clear.append((shift, contrast))
    if len(clear) < RELIGHT_CLEAR_MIN:
        return False
    changed = sum(1 for shift, _ in clear if abs(shift) > RELIGHT_SHIFT)
    sharper = sum(1 for shift, contrast in clear if shift > RELIGHT_SHIFT and contrast > RELIGHT_CONTRAST_UP)
    return (changed / len(clear) >= RELIGHT_CLEAR_FRAC and sharper >= RELIGHT_SHARPER and darker >= RELIGHT_DARKER)


def analyse(frames, baseline=None, limits=None):
    """frames: 같은 카메라의 사진(PIL) 목록. baseline: 평소 모습(PIL) 또는 None."""
    from PIL import ImageChops
    limits = limits or settings()
    seen = [masks(frame) for frame in frames]
    strict_any = union([s for s, _, _ in seen])
    pairs, shakes = flickering(frames, seen)
    flicker = union(list(pairs.values())) if pairs else strict_any.point([0] * 256)      # 사진이 한 장이면 깜빡임은 알 수 없다
    still = [pair for pair, share in shakes.items() if share < UNSTEADY]
    shaken = len(frames) >= 3 and len(still) < len(pairs)       # 두 장뿐이면 한 번 바뀐 것과 불꽃을 가릴 수 없어서 예전처럼 본다
    evidence = [mask.tobytes() for mask in proofs(pairs, still, len(frames))] if shaken else []
    luma = seen[-1][2]

    base_luma, light_changed, color_changed, tint_ratio, fresh, new = None, False, False, None, None, None
    if baseline is not None:
        base_strict, base_loose, base_luma = masks(baseline.resize(frames[0].size))
        ratio = (luma + 4) / (base_luma + 4)
        tint_ratio = math.exp(tint(frames[-1]) - tint(baseline))
        color_changed = not 1 / TINT_RATIO <= tint_ratio <= TINT_RATIO
        light_changed = color_changed or not LIGHT_RATIO[0] <= ratio <= LIGHT_RATIO[1]
        fresh = ImageChops.darker(strict_any, ImageChops.invert(grow(base_loose, KNOWN_GROW)))
        if not light_changed:
            new = fresh
    candidates = flicker if new is None else ImageChops.lighter(flicker, new)

    width, height = candidates.size
    flicker_data, new_data = flicker.tobytes(), (new.tobytes() if new is not None else None)
    # 세 장이 모두 흔들렸으면 새로 생긴 불꽃색도 있어야 한다. 조명이 바뀌어 new를 쓰지 않는 때도, 알림을 거르는 데는 쓴다
    fresh_data = fresh.tobytes() if shaken and not still and fresh is not None else None
    blobs = []
    for points in components(grow(candidates, MERGE_GROW)):
        flicker_px = sum(1 for p in points if flicker_data[p])
        new_px = sum(1 for p in points if new_data and new_data[p])
        if flicker_px < limits["FLICKER_MIN"]:
            continue
        if new_px < limits["NEW_MIN"] and flicker_px < limits["FLICKER_ALONE"]:
            continue
        if any(sum(1 for p in points if proof[p]) < max(PROOF_MIN, PROOF_SHARE * flicker_px) for proof in evidence):
            continue            # 초점·노출·방 불빛이 한두 번 바뀐 것이다
        if fresh_data and sum(1 for p in points if fresh_data[p]) < PROOF_NEW:
            continue
        xs = [p % width for p in points]
        ys = [p // width for p in points]
        blobs.append({"px": len(points), "flicker": flicker_px, "new": new_px,
                      "at": [round(min(xs) / width, 4), round(min(ys) / height, 4),
                             round((max(xs) + 1) / width, 4), round((max(ys) + 1) / height, 4)]})
    blobs.sort(key=lambda blob: -blob["flicker"])
    smoke = {"evaluated": False, "score": 0.0, "structured": 0, "hazed": 0, "smoke": False, "cells": []}
    if baseline is None:
        smoke["skip"] = "no_baseline"
    elif luma < HAZE_DARK or base_luma < HAZE_DARK or min(other_light(frames[-1]), other_light(baseline)) < HAZE_DARK_OTHER:
        smoke["skip"] = "dark"
    elif color_changed:     # 빛 색이 바뀌면 조명이 바뀐 것: 대비가 달라져 흐려 보여도 연기가 아니다
        smoke["skip"] = "color"
    else:                   # 밝기만 바뀐 때는 본다: 연기는 어두운 곳을 밝히지만 노출 변화는 a만 바꾼다
        base_fit = baseline.resize(frames[-1].size)
        steady, moved = align(frames[-1], base_fit)
        smoke = haze(steady, base_fit, limits)
        smoke["shift"] = list(moved)
        if smoke.get("smoke") and relit(steady, base_fit):
            # 흐려 보여도, 덮이지 않은 곳까지 빛이 제각각 바뀌었으면 연기로 세지 않는다
            smoke = dict(smoke, smoke=False, evaluated=False, skip="relight")
    return {"ok": True, "flame": bool(blobs), "smoke": bool(smoke.get("smoke")), "haze": {k: v for k, v in smoke.items() if k != "cells"},
            "light_changed": light_changed, "color_changed": color_changed,
            "tint": round(tint_ratio, 2) if tint_ratio is not None else None, "luma": round(luma, 1),
            "base_luma": round(base_luma, 1) if base_luma is not None else None,
            "new_px": sum(1 for v in new_data if v) if new_data else 0, "flicker_px": sum(1 for v in flicker_data if v),
            "unsteady": round(max(shakes.values()), 3) if shakes else 0.0,
            "blobs": blobs[:5]}


def mark(photo, out, boxes):
    """감지한 자리(0~1 비율 상자)마다 청록 타원을 쳐서 저장한다."""
    from PIL import Image, ImageDraw
    image = Image.open(photo).convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = image.size
    line = max(3, round(max(width, height) / 300))
    for x0, y0, x1, y1 in boxes:
        pad_x, pad_y = MARK_PAD * width, MARK_PAD * height
        draw.ellipse((x0 * width - pad_x, y0 * height - pad_y, x1 * width + pad_x, y1 * height + pad_y),
                     outline=MARK_COLOR, width=line)
    tmp = str(out) + ".tmp"
    image.save(tmp, "JPEG", quality=88)
    os.replace(tmp, out)
    return {"ok": True, "marked": len(boxes)}


def compare(base_path, now_path, out):
    """평소 사진(왼쪽)과 지금 사진(오른쪽)을 나란히 붙여 저장한다. 연기 알림에 붙여 사람이 한눈에 비교하게 한다."""
    from PIL import Image
    pair = []
    for path in (base_path, now_path):
        image = Image.open(path).convert("RGB")
        image.thumbnail((COMPARE_SIDE, COMPARE_SIDE))
        pair.append(image)
    gap = 8
    canvas = Image.new("RGB", (pair[0].width + gap + pair[1].width, max(i.height for i in pair)), (255, 255, 255))
    canvas.paste(pair[0], (0, 0))
    canvas.paste(pair[1], (pair[0].width + gap, 0))
    tmp = str(out) + ".tmp"
    canvas.save(tmp, "JPEG", quality=85)
    os.replace(tmp, out)
    return {"ok": True}


def main(argv):
    if len(argv) == 4 and argv[0] == "--compare":
        return compare(argv[2], argv[3], argv[1])
    if len(argv) >= 4 and argv[0] == "--mark":
        boxes = [tuple(float(v) for v in text.split(",")) for text in argv[3:]]
        return mark(argv[2], argv[1], boxes)
    baseline = None
    if len(argv) >= 2 and argv[0] == "--baseline":
        baseline = load(argv[1])
        argv = argv[2:]
    if len(argv) < 2:
        return {"ok": False, "error": "사진이 2장 이상 필요해요"}
    return analyse([load(path) for path in argv], baseline)


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:]), ensure_ascii=False))
    except Exception as exc:  # 어떤 오류든 게이트웨이가 읽을 수 있게 JSON으로
        print(json.dumps({"ok": False, "error": "{}: {}".format(exc.__class__.__name__, exc)}, ensure_ascii=False))
