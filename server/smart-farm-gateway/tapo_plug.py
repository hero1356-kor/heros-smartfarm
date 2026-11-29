#!/usr/bin/env python3
"""Tapo 플러그를 읽고 켜고 끈다. 게이트웨이(light.py)가 부른다. tapo 라이브러리가 있는 파이썬으로 실행한다.

사용: tapo_plug.py status|on|off
환경 변수:
  FARM_TAPO_HOST   플러그 IP
  FARM_TAPO_ENV    TAPO_EMAIL, TAPO_PASSWORD가 들어 있는 파일 (값은 출력하지 않는다)
  FARM_TAPO_MODEL  p100(기본), p105, p110, p115
출력: JSON 한 줄. {"ok": true, "on": false} 또는 {"ok": false, "error": "..."}
"""

import asyncio
import json
import os
import sys

MODELS = ("p100", "p105", "p110", "p115")


def read_credentials(path):
    values = {}
    with open(path, encoding="utf-8-sig") as handle:
        for line in handle:
            line = line.strip()
            if line.startswith("export "):
                line = line[len("export "):]
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    email, password = values.get("TAPO_EMAIL"), values.get("TAPO_PASSWORD")
    if not email or not password:
        raise ValueError("설정 파일에 TAPO_EMAIL, TAPO_PASSWORD가 없어요")
    return email, password


async def talk(action, host, model, email, password):
    from tapo import ApiClient

    client = ApiClient(email, password, timeout_s=8)
    device = await getattr(client, model)(host)
    if action != "status":
        await getattr(device, action)()
    info = await device.get_device_info()
    return {"ok": True, "on": bool(info.device_on)}


def main():
    secrets = []
    try:
        action = sys.argv[1] if len(sys.argv) == 2 else ""
        if action not in ("status", "on", "off"):
            raise ValueError("사용: tapo_plug.py status|on|off")
        host = os.environ.get("FARM_TAPO_HOST", "")
        model = (os.environ.get("FARM_TAPO_MODEL") or "p100").lower()
        env_file = os.environ.get("FARM_TAPO_ENV", "")
        if not host or model not in MODELS:
            raise ValueError("플러그 주소나 모델 설정이 잘못됐어요")
        if not env_file:
            raise ValueError("Tapo 계정 설정 파일(FARM_TAPO_ENV)을 지정하지 않았어요")
        email, password = read_credentials(env_file)
        secrets = [email, password]
        result = asyncio.run(talk(action, host, model, email, password))
    except Exception as exc:  # 어떤 오류든 한 줄 JSON으로 알린다
        text = "{}: {}".format(exc.__class__.__name__, exc)
        for value in secrets:
            text = text.replace(value, "***")
        if "FORBIDDEN" in text or "Third-Party" in text:
            text = "플러그가 요청을 거부했어요. Tapo 앱의 타사 연동(Third-Party Compatibility)을 껐다가 다시 켜 주세요"
        result = {"ok": False, "error": text[:200]}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
