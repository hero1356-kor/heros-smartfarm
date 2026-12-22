"""타임랩스 사진에서 화분마다 초록색이 차지하는 면적(%)을 재서 성장 그래프의 자료로 쓴다.

- Pillow가 필요하므로 게이트웨이가 FARM_IMAGE_PYTHON 으로 따로 실행한다 (fire_check.py와 같은 방식).
- 하루 네 번(12·14·16·18시 정각) 사진만 본다. 조명이 꺼져 어두운 사진은 건너뛴다.
- 한 번 잰 사진은 캐시 파일에 적어 두고 다시 재지 않는다. 새 사진만 처리하므로 두 번째부터는 빠르다.
- 화분 영역은 사진 크기에 대한 비율 x,y,w,h 이고, 여러 개는 ';' 로 잇는다 (왼쪽 화분부터).
실행: python growth_check.py 사진폴더 캐시파일 "x,y,w,h;x,y,w,h"  → JSON 한 줄을 출력한다.
"""

import json
import os
import re
import statistics
import sys
from pathlib import Path

FRAME = re.compile(r"^(\d{8})-(\d{2})(\d{2})(\d{2})\.jpg$")
HOURS = (12, 14, 16, 18)     # 이 시각 정각 사진만 잰다
LIT_MIN = 25                 # 화분 영역 평균 밝기가 이보다 낮으면 조명이 꺼진 것으로 본다 (sprout.py BRIGHT_MIN과 같은 기준)
SCALE = 2                    # 가로세로를 이만큼 줄여서 센다 (비율이라 결과는 같다)
# 잎은 밝기가 아니라 색 비율로 고른다. 밝기 차이로 고르면 잎이 짙어지거나 조명이 바뀔 때 다 자란 잎도 빠진다
# (12/17~12/21 왼쪽 화분: 잎은 약 2배가 됐는데 예전 기준으로는 0.12%에 머물렀다)
GREEN_RED = 1.10             # 초록이 빨강의 이 배수보다 커야 한다
GREEN_BLUE = 1.15            # 초록이 파랑의 이 배수보다 커야 한다
GREEN_MIN = 40               # 이보다 어두운 점은 색을 믿을 수 없어 뺀다
CAST_MAX = 1.25              # 흙의 파랑/빨강이 이보다 크면 화면 전체가 푸른 것 (12/20 18시 1.38). 넘는 만큼 파랑을 줄여서 본다
CAST_FIX_MIN = 0.88          # 파랑을 이 아래로는 줄이지 않는다 (더 줄이면 싹이 나기 전 흙도 초록으로 센다, 12/13 사진)
METHOD = "ratio1"            # 재는 방법이 바뀌면 이 값도 바꾼다. 캐시를 버리고 지난 사진을 모두 다시 잰다


def parse_rois(text):
    rois = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        x, y, w, h = (float(v) for v in part.split(","))
        if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
            raise ValueError("영역 값이 이상해요: " + part)
        rois.append((x, y, w, h))
    return rois


def wanted(name):
    """이 사진 이름이 재는 대상인지 (정각, 정해진 시각)."""
    m = FRAME.match(name)
    return bool(m) and int(m.group(2)) in HOURS and m.group(3) == "00"


def green_share(image, roi):
    """영역 안에서 초록으로 보이는 픽셀의 비율(%)과 평균 밝기."""
    w, h = image.size
    x, y, rw, rh = roi
    box = (int(x * w), int(y * h), int((x + rw) * w), int((y + rh) * h))
    crop = image.crop(box)
    crop = crop.resize((max(1, crop.width // SCALE), max(1, crop.height // SCALE)))
    pixels = list(crop.getdata())
    if not pixels:
        return 0.0, 0.0
    cast = statistics.median(p[2] for p in pixels) / max(1, statistics.median(p[0] for p in pixels))
    blue = GREEN_BLUE * (max(CAST_FIX_MIN, CAST_MAX / cast) if cast > CAST_MAX else 1.0)
    green = sum(1 for r, g, b in pixels if g > GREEN_MIN and g > GREEN_RED * r and g > blue * b)
    luma = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pixels) / len(pixels)
    return 100.0 * green / len(pixels), luma


def measure(path, rois):
    """사진 한 장 → 화분별 초록 면적(%). 어두우면 None."""
    from PIL import Image
    with Image.open(path) as im:
        image = im.convert("RGB")
    values = [green_share(image, roi) for roi in rois]
    if min(luma for _, luma in values) < LIT_MIN:
        return None
    return [round(share, 3) for share, _ in values]


def load_cache(path, key):
    try:
        data = json.loads(Path(path).read_text())
        if data.get("key") == key and isinstance(data.get("frames"), dict):
            return data["frames"]
    except (OSError, ValueError):
        pass
    return {}


def save_cache(path, key, frames):
    tmp = str(path) + ".tmp"
    Path(tmp).write_text(json.dumps({"key": key, "frames": frames}, ensure_ascii=False))
    os.replace(tmp, path)


def run(directory, cache_path, roi_text):
    rois = parse_rois(roi_text)
    if not rois:
        raise ValueError("화분 영역이 없어요")
    key = ";".join("%.4f,%.4f,%.4f,%.4f" % r for r in rois) + "|" + ",".join(str(h) for h in HOURS) + "|" + METHOD   # 영역이나 재는 방법이 바뀌면 처음부터 다시 잰다
    frames = load_cache(cache_path, key)
    names = sorted(p.name for p in Path(directory).iterdir() if p.is_file() and wanted(p.name))
    changed = False
    for name in names:
        if name in frames:
            continue
        try:
            frames[name] = measure(Path(directory) / name, rois)   # None은 "어두워서 건너뜀"으로 같이 기억한다
        except Exception:
            continue                                                # 아직 쓰는 중이거나 깨진 사진은 다음에 다시 본다
        changed = True
    if changed:
        save_cache(cache_path, key, frames)
    points = []
    for name in names:
        values = frames.get(name)
        if not values:
            continue
        m = FRAME.match(name)
        points.append({"name": name, "day": m.group(1), "time": "%s:%s" % (m.group(2), m.group(3)), "pots": values})
    return {"rois": [list(r) for r in rois], "points": points}


def main():
    if len(sys.argv) != 4:
        print(json.dumps({"error": "사용법: growth_check.py 폴더 캐시 영역"}, ensure_ascii=False))
        return 2
    try:
        print(json.dumps(run(sys.argv[1], sys.argv[2], sys.argv[3]), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
