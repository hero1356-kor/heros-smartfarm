"""위에서 내려다보는 사진에서 화분의 흙 타원을 스스로 찾는다. Pillow만 쓴다.

웹캠을 옮겨도 감지 영역을 다시 맞추기 위한 것이다. 화분은 "밝은 테두리 안에 어두운 흙"으로 보인다.
- 긴 변 200px로 줄인 흑백 사진에서, 여러 크기와 납작한 정도의 타원을 훑는다
- 점수 = (타원 둘레에서 바깥이 안보다 뚜렷이 밝은 비율)^2 x (타원 안이 어두운 비율) x (사진 안에 보이는 비율) x 크기 가중
- 화분이 사진 가장자리에 걸쳐도 둘레의 절반 넘게 보이면 찾는다. 격자 철망처럼 일부만 맞는 모양은 떨어진다
- 옆에서 비스듬히 보는 카메라(아이폰)에서는 자주 틀리므로 쓰지 않는다. 조준 화면에서 직접 지정한다

결과 영역은 (가운데x, 가운데y, 가로반지름, 세로반지름)이고 사진 크기에 대한 비율이다. 세로 값은 높이 기준이다.
"""

import math

WORK = 200                       # 줄인 사진의 긴 변
ASPECTS = (0.72, 0.82, 0.91, 1.0, 1.1)   # 세로/가로 (px). 위에서 보면 원에 가깝고 기울어 보면 조금 납작하다
MIN_RX, MAX_RX = 0.10, 0.52      # 가로 반지름 범위 (긴 변 대비)
CONTRAST = 0.16                  # 둘레 바깥이 안보다 이만큼 밝아야 테두리 (밝기 범위 대비)
DARK_LEVEL = 0.38                # 이보다 어두우면 흙 (밝기 범위 대비)
MIN_VISIBLE = 0.55               # 둘레 중 사진 안에 있어야 하는 비율
MIN_EDGE = 0.62                  # 이 비율보다 테두리가 끊기면 화분이 아니다
MIN_DARK = 0.55
STONE_LEVEL = 0.72                # 이보다 밝으면 흰 돌이나 아주 밝은 면
MAX_STONE = 0.25                  # 둘레에서 흰 돌로 넘길 수 있는 최대 비율
MIN_SCORE = 0.47                 # 이보다 낮으면 "화분을 찾지 못함" (화분 없는 장면은 0.36~0.44였다)
SHRINK = 0.97                    # 테두리를 살짝 안쪽으로


def _prepare(image):
    from PIL import Image
    width, height = image.size
    scale = WORK / max(width, height)
    small = image.convert("L").resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.BOX)
    data = list(small.getdata())
    ordered = sorted(data)
    low, high = ordered[len(ordered) // 50], ordered[len(ordered) * 49 // 50]
    return data, small.size, low, max(1, high - low)


def _ring(rx, ry, count):
    """둘레 점의 (안쪽, 바깥 가까이, 바깥 멀리) 위치 차이."""
    points = []
    for k in range(count):
        a = 2 * math.pi * k / count
        c, s = math.cos(a), math.sin(a)
        points.append((round(rx * 0.90 * c), round(ry * 0.90 * s), round(rx * c), round(ry * s),
                       round((rx * 1.07 + 0.5) * c), round((ry * 1.07 + 0.5) * s),
                       round((rx * 1.14 + 1) * c), round((ry * 1.14 + 1) * s)))
    return points


def _inside(rx, ry):
    points = [(0, 0)]
    for radius, count in ((0.28, 6), (0.52, 10), (0.74, 16)):
        for k in range(count):
            a = 2 * math.pi * (k + 0.5) / count
            points.append((round(rx * radius * math.cos(a)), round(ry * radius * math.sin(a))))
    return points


def _score(data, w, h, cx, cy, ring, inside, dark_max, contrast, size_weight, quick=False, stone_level=999):
    dark = seen = 0
    for dx, dy in inside:
        x, y = cx + dx, cy + dy
        if 0 <= x < w and 0 <= y < h:
            seen += 1
            if data[y * w + x] < dark_max:
                dark += 1
    if seen < len(inside) * 0.45 or dark < seen * MIN_DARK:
        return 0.0
    edge = visible = stone = 0
    step = 3 if quick else 1
    sample = ring[::step]
    for ix, iy, _, _, ox, oy, fx, fy in sample:
        x, y, u, v = cx + ix, cy + iy, cx + ox, cy + oy
        if not (0 <= x < w and 0 <= y < h and 0 <= u < w and 0 <= v < h):
            continue
        outer = data[v * w + u]
        p, q = cx + fx, cy + fy
        if 0 <= p < w and 0 <= q < h and data[q * w + p] > outer:
            outer = data[q * w + p]
        inner = data[y * w + x]
        if inner > stone_level and outer > stone_level:   # 테두리에 닿은 흰 돌: 맞다고도 틀리다고도 하지 않는다
            stone += 1
            continue
        visible += 1
        if outer - inner > contrast:
            edge += 1
    if (visible + stone < len(sample) * MIN_VISIBLE or stone > len(sample) * MAX_STONE
            or edge < visible * (MIN_EDGE - (0.12 if quick else 0))):
        return 0.0
    return (edge / visible) ** 2 * (dark / seen) * math.sqrt((visible + stone * 0.5) / len(sample)) * size_weight


def locate(image):
    """흙 타원을 찾는다. 돌려주는 값: {"roi": (4개 비율), "score": 점수, "clipped": [잘린 쪽]} 또는 None."""
    data, (w, h), low, span = _prepare(image)
    dark_max = low + DARK_LEVEL * span
    contrast = CONTRAST * span
    stone_level = low + STONE_LEVEL * span
    long_side = max(w, h)
    candidates = []
    rx = MIN_RX * long_side
    radii = []
    while rx <= min(MAX_RX * long_side, w * 0.62):
        radii.append(rx)
        rx *= 1.09
    for rx in radii:
        weight = (rx / (MAX_RX * long_side)) ** 0.35          # 비슷하면 큰 타원 (흙 속 돌멩이 같은 작은 원은 뒤로)
        for aspect in ASPECTS:
            ry = rx * aspect
            if ry < 6 or ry > h * 0.62:
                continue
            ring, inside = _ring(rx, ry, 48), _inside(rx, ry)
            step = max(2, int(min(rx, ry) / 6))
            for cy in range(int(-ry * 0.35), int(h + ry * 0.35) + 1, step):
                for cx in range(int(rx * 0.45), int(w - rx * 0.45) + 1, step):
                    score = _score(data, w, h, cx, cy, ring, inside, dark_max, contrast, weight, True, stone_level)
                    if score > 0.2:
                        candidates.append((score, cx, cy, rx, aspect, step))
    candidates.sort(reverse=True)
    best = None
    for _, cx, cy, rx, aspect, step in candidates[:60]:          # 좋은 후보 둘레를 촘촘히 다시
        for r in (rx * 0.95, rx, rx * 1.045):
            for a in (aspect * 0.93, aspect, aspect * 1.07):
                ry = r * a
                ring, inside = _ring(r, ry, 64), _inside(r, ry)
                weight = (r / (MAX_RX * long_side)) ** 0.35
                for y in range(cy - step + 1, cy + step, 2 if step > 3 else 1):
                    for x in range(cx - step + 1, cx + step, 2 if step > 3 else 1):
                        score = _score(data, w, h, x, y, ring, inside, dark_max, contrast, weight, False, stone_level)
                        if score and (best is None or score > best[0]):
                            best = (score, x, y, r, ry)
    if best is None or best[0] < MIN_SCORE:
        return None
    score, cx, cy, rx, ry = best
    clipped = [name for name, out in (("위", cy - ry < 0), ("아래", cy + ry > h - 1),
                                      ("왼쪽", cx - rx < 0), ("오른쪽", cx + rx > w - 1)) if out]
    roi = (cx / w, cy / h, rx * SHRINK / w, ry * SHRINK / h)
    return {"roi": tuple(round(v, 4) for v in roi), "score": round(score, 3), "clipped": clipped}
