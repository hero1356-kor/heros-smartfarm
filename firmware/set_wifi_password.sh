#!/bin/bash
# 스마트팜 보드의 Wi-Fi 비밀번호를 secrets.h에 넣는다. 입력한 글자는 화면에 보이지 않는다.
set -euo pipefail

FILE="$(cd "$(dirname "$0")" && pwd)/farm/secrets.h"
[ -f "$FILE" ] || { echo "secrets.h가 없어요: $FILE"; exit 1; }

SSID=$(sed -n 's/^#define WIFI_SSID *"\(.*\)"/\1/p' "$FILE")
echo "Wi-Fi 이름: $SSID"
read -r -s -p "비밀번호 (화면에 안 보여요): " PW; echo
read -r -s -p "한 번 더 입력: " PW2; echo
if [ "$PW" != "$PW2" ]; then
  echo "두 번 입력한 값이 달라요. 다시 실행해 주세요."
  exit 1
fi
if [ -z "$PW" ]; then
  echo "비어 있어요. 다시 실행해 주세요."
  exit 1
fi

PW="$PW" /usr/bin/python3 -I - "$FILE" <<'EOF'
import os, re, sys
path = sys.argv[1]
escaped = os.environ["PW"].replace("\\", "\\\\").replace('"', '\\"')
text = open(path, encoding="utf-8").read()
text, count = re.subn(r'#define WIFI_PASSWORD\s+".*"', lambda m: '#define WIFI_PASSWORD "' + escaped + '"', text)
if count != 1:
    sys.exit("WIFI_PASSWORD 줄을 찾지 못했어요.")
open(path, "w", encoding="utf-8").write(text)
EOF
chmod 600 "$FILE"
unset PW PW2
echo "저장했어요. 이제 Claude에게 '비번 넣었어'라고 알려 주세요."
