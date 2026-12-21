"""화분마다 새싹이 난 자리를 세고, 새 자리가 생기면 알린다 (싹 카운터).

- 타임랩스 사진(아이폰)에서 화분 영역의 초록 덩어리를 찾는다. Pillow가 필요하므로 게이트웨이가 FARM_IMAGE_PYTHON 으로 따로 실행한다.
- 가까운 덩어리(MERGE칸 이내, 원본 약 8점)는 한 자리로 본다. 한 포기의 떡잎 두 장, 자라서 번지는 잎이 새 싹으로 세지지 않게 한다.
  그래서 숫자는 "싹이 난 자리(무리)" 수이고, 바싹 붙어 난 싹은 따로 세지 못한다.
- 이미 센 자리와 이어지지 않은 덩어리가 CONFIRM장 연속으로 같은 곳에 보이면 새 자리로 센다 (손·그림자처럼 잠깐 보이는 것을 거른다).
- 조명이 꺼져 어두운 사진, 초록 덩어리가 너무 많은 사진(손이나 물건이 들어온 것)은 건너뛴다.
- 사진은 이름 순서대로 한 번씩만 본다. 처음 실행하면 FROM 날짜부터 쌓인 사진을 조용히 훑어 지금까지의 숫자를 만들고,
  live_after(초) 이후에 찍힌 사진에서 새로 생긴 자리만 events 로 돌려준다 (알림은 게이트웨이가 보낸다).
실행: python sprout_count.py 사진폴더 상태파일 "x,y,w,h;x,y,w,h" 시작날짜(YYYYMMDD) live_after(epoch초) 알림사진폴더
      → JSON 한 줄 {"pots": [...], "events": [...], "processed": 마지막 사진 이름}
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
FRAME = re.compile(r"^(\d{8})-(\d{2})(\d{2})(\d{2})\.jpg$")
STEP = 4                  # 원본 몇 점을 한 칸으로 볼지
MIN_CELLS = 5             # 새 자리로 세려면 이만큼의 칸이 필요하다 (원본 약 80점²)
MERGE = 2                 # 이 칸 수 안에서 이어지면 같은 자리 (원본 약 8점). 5칸일 때는 바로 옆에 난 두 포기가 한 자리로 합쳐졌다 (12/21 왼쪽 화분: 실제 2포기)
CONFIRM = 3               # 같은 곳에서 연속으로 몇 장 보여야 새 자리인지
MATCH = 6                 # 연속 확인에서 같은 덩어리로 보는 중심 거리(칸)
LIT_MIN = 25              # 화분 영역 평균 밝기가 이보다 낮으면 조명이 꺼진 것
MAX_COMPONENTS = 12       # 한 화분에서 덩어리가 이보다 많으면 손이나 물건이 들어온 것으로 보고 건너뛴다
GREEN_GAP = 20
GREEN_MIN = 60


def parse_rois(text):
    rois = []
    for part in (text or "").split(";"):
        part = part.strip()
        if part:
            x, y, w, h = (float(v) for v in part.split(","))
            if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
                raise ValueError("영역 값이 이상해요: " + part)
            rois.append((x, y, w, h))
    return rois


def frame_time(name):
    m = FRAME.match(name)
    day, hh, mm, ss = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))
    return datetime(int(day[:4]), int(day[4:6]), int(day[6:]), hh, mm, ss, tzinfo=KST).timestamp()


def components(mask, width, height):
    """8방향으로 이어진 칸 덩어리 목록. 각 덩어리는 (x, y) 칸의 목록."""
    seen = bytearray(len(mask))
    found = []
    for start in range(len(mask)):
        if not mask[start] or seen[start]:
            continue
        seen[start] = 1
        stack, cells = [start], []
        while stack:
            index = stack.pop()
            x, y = index % width, index // width
            cells.append((x, y))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < width and 0 <= ny < height:
                        n = ny * width + nx
                        if mask[n] and not seen[n]:
                            seen[n] = 1
                            stack.append(n)
        found.append(cells)
    return found


def spread(cells, width, height, radius):
    """cells 둘레 radius칸까지 넓힌 칸의 집합."""
    out = set()
    for x, y in cells:
        for ny in range(max(0, y - radius), min(height, y + radius + 1)):
            for nx in range(max(0, x - radius), min(width, x + radius + 1)):
                out.add((nx, ny))
    return out


def group(comps, known, width, height):
    """가까운 덩어리를 한 무리로 묶는다. known(이미 센 자리의 칸)도 하나의 덩어리로 같이 묶는다.
    돌려주는 값: [(무리의 칸 목록, 이미 센 자리와 이어졌는지)]"""
    items = [(list(c), False) for c in comps]
    if known:
        items.append((list(known), True))
    reach = [spread(cells, width, height, MERGE) for cells, _ in items]
    parent = list(range(len(items)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(len(items)):
        cells_i = set(items[i][0])
        for j in range(i + 1, len(items)):
            if not reach[j].isdisjoint(cells_i):
                parent[root(j)] = root(i)
    merged = {}
    for i, (cells, is_known) in enumerate(items):
        slot = merged.setdefault(root(i), [[], False])
        slot[0].extend(cells)
        slot[1] = slot[1] or is_known
    return [(cells, is_known) for cells, is_known in merged.values()]


def centroid(cells):
    return sum(x for x, _ in cells) / len(cells), sum(y for _, y in cells) / len(cells)


class Pot:
    """화분 하나의 기록: 센 자리, 이미 센 칸, 확인 중인 후보."""

    def __init__(self, data=None):
        data = data or {}
        self.sites = data.get("sites", [])
        self.known = {tuple(c) for c in data.get("known", [])}
        self.pending = data.get("pending", [])

    def dump(self):
        return {"sites": self.sites, "known": sorted(self.known), "pending": self.pending}

    def update(self, mask, width, height, name):
        """사진 한 장(초록 칸 mask)을 반영한다. 새로 센 자리 목록을 돌려준다. 건너뛴 사진이면 None."""
        comps = components(mask, width, height)
        if len(comps) > MAX_COMPONENTS:
            return None
        known_part = self.known
        candidates = []
        for cells, is_known in group(comps, known_part, width, height):
            if is_known:
                self.known |= set(cells)                 # 이미 센 자리와 이어진 덩어리: 자란 것으로 보고 칸을 늘린다
            elif len(cells) >= MIN_CELLS:
                candidates.append(cells)
        previous, self.pending = self.pending, []
        born = []
        for cells in candidates:
            cx, cy = centroid(cells)
            streak = 1
            for old in previous:
                if (old["x"] - cx) ** 2 + (old["y"] - cy) ** 2 <= MATCH ** 2:
                    streak = old["streak"] + 1
                    break
            if streak >= CONFIRM:
                site = {"id": len(self.sites) + 1, "first": name, "x": round(cx / width, 4), "y": round(cy / height, 4), "cells": len(cells)}
                self.sites.append(site)
                self.known |= set(cells)
                born.append(site)
            else:
                self.pending.append({"x": cx, "y": cy, "streak": streak})
        return born


def green_mask(image, roi, step=STEP):
    """영역을 step점 한 칸으로 줄여 초록인 칸을 1로 한 목록과 (가로, 세로 칸 수, 평균 밝기)."""
    w, h = image.size
    x, y, rw, rh = roi
    crop = image.crop((int(x * w), int(y * h), int((x + rw) * w), int((y + rh) * h)))
    crop = crop.resize((max(1, crop.width // step), max(1, crop.height // step)))
    pixels = list(crop.getdata())
    mask = bytearray(1 if (g > r + GREEN_GAP and g > b + GREEN_GAP and g > GREEN_MIN) else 0 for r, g, b in pixels)
    luma = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in pixels) / max(1, len(pixels))
    return mask, crop.width, crop.height, luma


def load_state(path, key):
    try:
        data = json.loads(Path(path).read_text())
        if data.get("key") == key:
            return data
    except (OSError, ValueError):
        pass
    return {"key": key, "processed": None, "pots": []}


def save_state(path, data):
    tmp = str(path) + ".tmp"
    Path(tmp).write_text(json.dumps(data, ensure_ascii=False))
    os.replace(tmp, path)


def mark_new(image, roi, site, out):
    """새로 센 자리에 원을 친 화분 사진을 저장한다 (알림에 붙인다)."""
    from PIL import ImageDraw
    w, h = image.size
    x, y, rw, rh = roi
    box = (int(x * w), int(y * h), int((x + rw) * w), int((y + rh) * h))
    crop = image.crop(box).copy()
    draw = ImageDraw.Draw(crop)
    cx, cy = site["x"] * crop.width, site["y"] * crop.height
    radius = max(24, crop.width // 12)
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(0, 220, 255), width=max(3, crop.width // 200))
    tmp = str(out) + ".tmp"
    crop.save(tmp, "JPEG", quality=88)
    os.replace(tmp, out)


def run(directory, state_path, roi_text, from_day, live_after, out_dir):
    from PIL import Image
    rois = parse_rois(roi_text)
    if not rois:
        raise ValueError("화분 영역이 없어요")
    key = ";".join("%.4f,%.4f,%.4f,%.4f" % r for r in rois) + "|%d,%d,%d,%d,%d" % (STEP, MIN_CELLS, MERGE, CONFIRM, MATCH) + "|" + from_day
    state = load_state(state_path, key)
    pots = [Pot(p) for p in state.get("pots", [])]
    while len(pots) < len(rois):
        pots.append(Pot())
    names = sorted(p.name for p in Path(directory).iterdir() if p.is_file() and FRAME.match(p.name) and p.name[:8] >= from_day)
    last = state.get("processed")
    events = []
    changed = False
    for name in names:
        if last and name <= last:
            continue
        try:
            image = Image.open(Path(directory) / name)
            image.draft("RGB", None)
            image = image.convert("RGB")
        except Exception:
            break                                          # 아직 쓰는 중인 사진: 다음에 다시 본다
        masks = [green_mask(image, roi) for roi in rois]
        last = name
        changed = True
        if min(m[3] for m in masks) < LIT_MIN:
            continue
        for index, (mask, width, height, _) in enumerate(masks):
            born = pots[index].update(mask, width, height, name)
            for site in born or []:
                event = {"pot": index + 1, "site": site["id"], "count": len(pots[index].sites), "name": name,
                         "live": frame_time(name) >= live_after}
                if event["live"]:
                    mark_new(image, rois[index], site, Path(out_dir) / ("sprout_count_pot%d.jpg" % (index + 1)))
                events.append(event)
    if changed:
        state.update(processed=last, pots=[p.dump() for p in pots])
        save_state(state_path, state)
    return {"pots": [{"count": len(p.sites), "sites": p.sites} for p in pots], "events": events,
            "processed": state.get("processed")}


def main():
    if len(sys.argv) != 7:
        print(json.dumps({"error": "사용법: sprout_count.py 폴더 상태 영역 시작날짜 live_after 알림사진폴더"}, ensure_ascii=False))
        return 2
    try:
        Path(sys.argv[6]).mkdir(parents=True, exist_ok=True)
        print(json.dumps(run(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5]), sys.argv[6]), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
