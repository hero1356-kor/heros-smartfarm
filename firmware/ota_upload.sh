#!/bin/bash
# Wi-Fi로 펌웨어를 올린다 (OTA). 비밀번호는 farm/secrets.h에서 읽고 화면에 쓰지 않는다.
# 먼저 firmware/build.sh 로 빌드한다.
# 사용: firmware/ota_upload.sh [보드 주소]      기본: smart-farm.local
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SECRETS="$HERE/farm/secrets.h"
BIN="$HERE/build/farm/farm.ino.bin"
HOST="${1:-smart-farm.local}"
ESPOTA="$HOME/Library/Arduino15/packages/esp32/hardware/esp32/3.3.12/tools/espota.py"

PW="$(sed -n 's/^#define OTA_PASSWORD *"\(.*\)"/\1/p' "$SECRETS")"
[ -n "$PW" ] || { echo "OTA 비밀번호가 없어요. firmware/set_ota_password.sh 를 먼저 실행하세요."; exit 1; }
[ -f "$BIN" ] || { echo "빌드 파일이 없어요. firmware/build.sh 를 먼저 실행하세요."; exit 1; }
[ -f "$ESPOTA" ] || { echo "espota.py가 없어요: $ESPOTA"; exit 1; }

echo "Wi-Fi 업로드: $HOST <- $(basename "$BIN") ($(stat -f %z "$BIN") bytes)"
/usr/bin/python3 -I "$ESPOTA" -i "$HOST" -p 3232 --auth="$PW" -f "$BIN" -r
