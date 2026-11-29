#!/bin/bash
# 스케치를 컴파일해 업로드용 파일 4개를 한 폴더에 모은다.
# 사용: firmware/build.sh [스케치 폴더] [출력 폴더]
#   기본값: firmware/farm → firmware/build/farm
# 업로드는 ../esp32-upload.md 의 방법(flash_esp32.py)으로 한다.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SKETCH="$(cd "${1:-$HERE/farm}" && pwd)"
NAME="$(basename "$SKETCH")"
OUT="${2:-$HERE/build/$NAME}"
CLI="${ARDUINO_CLI:-/tmp/arduino-cli}"
FQBN="esp32:esp32:esp32:FlashMode=dio,FlashFreq=40,FlashSize=4M,PSRAM=disabled,CPUFreq=240"
CORE="$HOME/Library/Arduino15/packages/esp32/hardware/esp32/3.3.12"

if [ ! -x "$CLI" ]; then
  echo "arduino-cli가 없습니다: $CLI (재부팅하면 /tmp에서 지워질 수 있다)"
  exit 1
fi
if grep -q '#include "secrets.h"' "$SKETCH/$NAME.ino" && [ ! -f "$SKETCH/secrets.h" ]; then
  echo "secrets.h가 없습니다. $SKETCH/secrets.example.h 를 secrets.h로 복사하고 채우세요."
  exit 1
fi

rm -rf "$OUT"
mkdir -p "$OUT"
"$CLI" compile --fqbn "$FQBN" --output-dir "$OUT" "$SKETCH"
cp "$CORE/tools/partitions/boot_app0.bin" "$OUT/"
# merged.bin은 올리지 않는다. 헷갈리지 않게 지운다.
rm -f "$OUT"/*.merged.bin "$OUT"/*.elf "$OUT"/*.map
echo "업로드용 파일:"
ls -l "$OUT"
