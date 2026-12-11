"""사진 한 장을 창대로 잘라 JPEG로 저장한다. Pillow만 쓴다.

사용: pot_crop.py <원본.jpg> <저장.jpg> <왼> <위> <오른> <아래>
창은 1080x1920 기준이고 사진 크기에 맞게 늘린다. 사진 밖은 검게 둔다. 원본은 건드리지 않는다.
"""

import sys

FRAME = (1080, 1920)
QUALITY = 92


def crop_file(src, dst, box):
    from PIL import Image
    with Image.open(src) as image:
        image = image.convert("RGB")
        sx, sy = image.width / FRAME[0], image.height / FRAME[1]
        left, top, right, bottom = box
        window = (round(left * sx), round(top * sy), round(right * sx), round(bottom * sy))
        if window[2] <= window[0] or window[3] <= window[1] or (window[2] - window[0]) * (window[3] - window[1]) > 4_000_000:
            raise ValueError("창이 이상해요")
        image.crop(window).save(dst, "JPEG", quality=QUALITY, subsampling=0)


if __name__ == "__main__":
    try:
        if len(sys.argv) != 7:
            raise ValueError("인자 6개가 필요해요")
        crop_file(sys.argv[1], sys.argv[2], tuple(int(v) for v in sys.argv[3:7]))
    except Exception as exc:
        print("실패:", exc, file=sys.stderr)
        sys.exit(1)
