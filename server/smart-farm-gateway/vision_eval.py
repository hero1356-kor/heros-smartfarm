#!/usr/bin/env python3
"""타임랩스 사진으로 싹·꽃 확인을 평가한다. 알고리즘을 고칠 때마다 돌려서 오탐이 늘지 않았는지 본다.

Pillow가 있는 파이썬으로 실행한다.
사용: vision_eval.py <타임랩스 폴더> [--mode red|green] [--baseline <사진.jpg>] [--every N]
  --mode      red: 꽃 (기본), green: 싹
  --baseline  기준 사진. 없으면 폴더에서 처음 나오는 밝은 사진
  --every     N장마다 하나만 본다 (사진이 많을 때)

- 사진을 시간 순으로 보고, 각 사진의 밝기, 이동량, 새로 잡힌 덩어리를 한 줄씩 보여 준다
- 아직 싹·꽃이 없는 기간의 사진이라면 잡힌 덩어리는 모두 오탐이다
- 영역은 서버와 같다 (FARM_SPROUT_ROI, FARM_BLOOM_ROI 환경 변수를 따른다)
"""

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sprout_check  # noqa: E402

BRIGHT_MIN = 40   # sprout.py와 같다: 조명이 꺼진 사진은 건너뛴다


def main():
    parser = argparse.ArgumentParser(description="타임랩스 사진으로 싹·꽃 확인 평가")
    parser.add_argument("folder")
    parser.add_argument("--mode", choices=("red", "green"), default="red")
    parser.add_argument("--baseline")
    parser.add_argument("--every", type=int, default=1)
    args = parser.parse_args()

    from PIL import Image
    soil = sprout_check.parse_roi(os.environ.get("FARM_SPROUT_ROI", ""))
    if args.mode == "red":
        roi = sprout_check.parse_roi(os.environ["FARM_BLOOM_ROI"]) if os.environ.get("FARM_BLOOM_ROI") else sprout_check.BLOOM_ROI
    else:
        roi = soil
    files = sorted(Path(args.folder).glob("*.jpg"))[::max(1, args.every)]
    if not files:
        sys.exit("사진이 없어요: " + args.folder)

    baseline = None
    if args.baseline:
        baseline = Image.open(args.baseline).convert("RGB")
    total = dark = flagged = 0
    biggest = 0
    for path in files:
        frame = Image.open(path).convert("RGB")
        if baseline is not None and baseline.size != frame.size:
            baseline = baseline.resize(frame.size)
        result = sprout_check.analyse(frame, baseline, roi, args.mode, anchor=soil)
        total += 1
        if result["bright"] < BRIGHT_MIN:
            dark += 1
            print("%s  밝기 %3d  어두워서 건너뜀" % (path.name, result["bright"]))
            continue
        if baseline is None:
            baseline = frame
            print("%s  밝기 %3d  기준 사진" % (path.name, result["bright"]))
            continue
        blobs = result["blobs"]
        if blobs:
            flagged += 1
            biggest = max(biggest, max(b["px"] for b in blobs))
        print("%s  밝기 %3d  이동 %s  색 점 %5d  새 덩어리 %s" % (
            path.name, result["bright"], result["shift"], result["hit_px"],
            ", ".join("%s %d" % (b["zone"], b["px"]) for b in blobs) or "없음"))
    print("요약: %d장, 어두움 %d장, 덩어리가 잡힌 사진 %d장 (가장 큰 덩어리 %d점, 최소 기준 %d점)" % (
        total, dark, flagged, biggest, sprout_check.BLOB_MIN[args.mode]))


if __name__ == "__main__":
    main()
