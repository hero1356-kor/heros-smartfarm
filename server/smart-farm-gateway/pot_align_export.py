"""저장된 영점 기록으로 타임랩스 사진을 화분 기준으로 맞춰 폴더에 내보낸다. Pillow가 필요하다 (FARM_IMAGE_PYTHON 의 파이썬).
원본(timelapse/)과 영점 기록(state/pot_zero.json)은 읽기만 한다.

사용 예 (게이트웨이 폴더에서):
  /home/choi/slideshow/.venv/bin/python pot_align_export.py --from 20261201 --out ~/pot_aligned
영상으로 묶기 (ffmpeg가 있을 때):
  ffmpeg -framerate 8 -pattern_type glob -i '~/pot_aligned/*.jpg' -c:v libx264 -pix_fmt yuv420p ~/pot_aligned.mp4
"""

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pot_crop  # noqa: E402
import pot_zero  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--frames", default=str(HERE / "timelapse"), help="원본 폴더 (기본: timelapse)")
    parser.add_argument("--state", default=str(HERE / "state" / "pot_zero.json"), help="영점 기록 파일")
    parser.add_argument("--out", required=True, help="맞춘 사진을 둘 폴더 (없으면 만든다)")
    parser.add_argument("--from", dest="first", default="", help="이 날부터 YYYYMMDD")
    parser.add_argument("--to", dest="last", default="", help="이 날까지 YYYYMMDD")
    args = parser.parse_args(argv)
    for value in (args.first, args.last):
        if value and not re.fullmatch(r"\d{8}", value):
            parser.error("날짜는 YYYYMMDD 로 적어 주세요")
    zero = pot_zero.PotZero(Path(args.state))
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    made = skipped = 0
    for src in sorted(Path(args.frames).expanduser().glob("????????-??????.jpg")):
        day = src.name[:8]
        if (args.first and day < args.first) or (args.last and day > args.last) or not pot_zero.FRAME_NAME.match(src.name):
            continue
        dx, dy, ref = zero.place_for_frame(src.name)
        mark = "{},{}".format(dx, dy) + ("" if ref == pot_zero.REF_NAME else "," + ref)
        dst = out / src.name
        stamp = out / (src.name + ".offset")             # 영점이 바뀌면 다시 만들기 위한 표시
        if dst.is_file() and stamp.is_file() and stamp.read_text() == mark:
            skipped += 1
            continue
        pot_crop.crop_file(str(src), str(dst), pot_zero.crop_box(dx, dy, ref=ref))
        stamp.write_text(mark)
        made += 1
    print("만든 사진 {}장, 이미 맞춰 둔 {}장 -> {}".format(made, skipped, out))


if __name__ == "__main__":
    main()
