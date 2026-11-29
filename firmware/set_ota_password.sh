#!/bin/bash
# Wi-Fi 업로드(OTA) 비밀번호를 무작위로 만들어 farm/secrets.h에 넣는다. 값은 화면에 보이지 않는다.
# 사용: firmware/set_ota_password.sh          (이미 있으면 그대로 둔다)
#       firmware/set_ota_password.sh --new    (새로 만든다. 보드에는 USB로 다시 올려야 바뀐다)
set -euo pipefail

FILE="$(cd "$(dirname "$0")" && pwd)/farm/secrets.h"
[ -f "$FILE" ] || { echo "secrets.h가 없어요: $FILE"; exit 1; }

if grep -qE '^#define OTA_PASSWORD +"[^"]+"' "$FILE" && [ "${1:-}" != "--new" ]; then
  echo "OTA 비밀번호가 이미 있어요. 새로 만들려면 --new 를 붙이세요."
  exit 0
fi

PW="$(/usr/bin/python3 -I -c 'import secrets, string; print("".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(24)))')"
PW="$PW" /usr/bin/python3 -I - "$FILE" <<'EOF'
import os, re, sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
text, count = re.subn(r'#define OTA_PASSWORD\s+".*"', lambda m: '#define OTA_PASSWORD  "' + os.environ["PW"] + '"', text)
if count != 1:
    sys.exit("OTA_PASSWORD 줄을 찾지 못했어요.")
open(path, "w", encoding="utf-8").write(text)
EOF
chmod 600 "$FILE"
unset PW
echo "OTA 비밀번호를 만들어 secrets.h에 넣었어요. 이 펌웨어를 한 번 USB로 올리면 그다음부터 Wi-Fi로 올릴 수 있어요."
