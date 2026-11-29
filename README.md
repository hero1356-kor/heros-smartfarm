# Hero's SmartFarm

작은 화분 하나를 키우는 DIY 스마트팜. 첫 식물은 봉선화이고, 키우는 식물은 모니터링 웹에서 바꿀 수 있다.

```
[온습도 보드 ESP32-C3] ── Wi-Fi ──▶ [스마트팜 ESP32] ──▶ [samsung 서버: 기록·웹·Telegram]
                                     ├ 입력: 토양 수분, 조도(CdS), 물높이
                                     └ 출력: 펌프(L9110S), RGB LED, LCD 1602
[아이폰 6] ── camera-gateway ──▶ 모니터링 웹의 카메라 사진
```

## 문서

| 문서 | 내용 |
|---|---|
| [smart-farm-plan.md](smart-farm-plan.md) | 계획, 급수 규칙, 작업 단계와 진행 상황 |
| [wiring.md](wiring.md) | 핀 배치(38핀 ESP32), 브레드보드 배치, 전원 |
| [esp32-upload.md](esp32-upload.md) | 빌드와 업로드 (USB, Wi-Fi OTA) |
| [pump-test.md](pump-test.md) | 펌프 시험과 흙 파임 대책. 시험 페이지는 `python3 pump_bridge.py` → `http://localhost:8765` |
| [server/smart-farm-gateway/README.md](server/smart-farm-gateway/README.md) | 서버의 기록, 모니터링 웹, 알림 |

## 폴더

- `firmware/farm/` 스마트팜 펌웨어 v2 (급수 판단은 `rules.h`)
- `firmware/tests/` 급수 판단 규칙 시험 (Mac에서 `c++`로 실행)
- `firmware/bringup_test/` 1, 2단계 시험 스케치 (참고용)
- `firmware/*.sh`, `firmware/flash_esp32.py` 빌드, 업로드, 비밀번호 입력 스크립트
- `server/smart-farm-gateway/` samsung 서버의 기록 프로그램과 모니터링 웹
- `pump-test.html`, `pump_bridge.py` 펌프 시험 페이지와 시리얼 중계 서버

## 비밀값

Wi-Fi 비밀번호, OTA 비밀번호, Telegram 토큰은 저장소에 넣지 않는다 (`.gitignore`).

- `firmware/farm/secrets.h`: `secrets.example.h`를 복사해 만들고, `firmware/set_wifi_password.sh`, `firmware/set_ota_password.sh`로 채운다
- 서버의 `server/smart-farm-gateway/.env`: `.env.example` 참고
