# smart-farm-gateway (samsung 서버)

스마트팜 ESP32의 `http://smart-farm.local/api/data`를 1분마다 읽어 기록하고, 문제가 생기면 Telegram으로 알린다. 계획은 [../../smart-farm-plan.md](../../smart-farm-plan.md) 2단계.

- 저장: `state/farm.db` (SQLite, 1분에 한 줄)
- 웹: `http://<LISTEN_HOST>:8795/` 온도, 습도, 밝기, 물높이 그래프와 알림 기록
- JSON: `/api/latest`, `/api/history?hours=24`, `/api/events?limit=20`
- 웹 이름은 "Hero's SmartFarm". 키우는 식물은 웹의 "식물 바꾸기"로 바꾼다 (봉선화, 바질, 상추, 방울토마토, 직접 입력). 며칠째인지, 자라는 단계, 빛과 온도 기준을 보여 준다
- 식물 카드의 큰 칸은 아이폰 카메라 사진이다 (10초마다 새로 고침, 누르면 원본을 크게). 카메라가 끊기면 식물 그림이 대신 나온다. 작은 그림은 식물 이름 옆에 늘 있다
  - 필름 보정이 기본으로 켜져 있다. 기존 온습도·카메라 모니터(8080)의 아이폰 보정과 같은 값: `sepia(.28) saturate(1.4) hue-rotate(-2deg) contrast(1.08) brightness(.96)` + 가장자리 어둡게(비네트). 화면에서만 입히고 사진 파일은 바꾸지 않는다
  - 사진은 같은 서버의 `camera-gateway`(아이폰이 Safari로 보내는 사진)에서 가져온다: `FARM_CAMERA_SNAPSHOT_URL`(기본 `http://127.0.0.1:8789/camera/phone/snapshot.jpg`), `FARM_CAMERA_STATUS_URL`(기본 `.../camera/phone/status`). camera-gateway는 건드리지 않는다
  - `GET /api/camera.jpg`, `GET /api/camera/status`
- 화면은 어두운 테마가 기본이다. 오른쪽 위 버튼으로 밝게 바꿀 수 있다
- 식물 정보는 `state/plant.json`에 저장한다. `GET /api/plant`, `POST /api/plant` (JSON: `preset`, `name`, `started_on`, `note`)
- 알림 (상태가 2번 연속 바뀔 때만): 물 부족과 해제, 온습도 수신 끊김과 복구, 보드 10분 무응답과 복구, 자동 급수 잠김과 해제
- 자동 급수 (보드 v2의 `auto` 값): 식물 카드에 판단(급수, 기다림, 멈춤)과 이유, 오늘 양을 보여 준다. 보드가 급수하면 알림을 남긴다. 시험 모드(`mode: dry_run`)의 급수 판단은 기록에만 남기고 Telegram으로는 보내지 않는다
- 토양 수분 %를 `soil_pct` 열에 저장하고 그래프로 보여 준다 (건조 기준을 점선으로). 예전 기록은 빈칸
- 표준 라이브러리만 쓴다. 기존 `climate-gateway`와 같은 구조(systemd)

## 보드 주소

서버는 `.local` 이름을 찾지 못한다 (mDNS 없음). 그래서 서버의 `.env`에는 보드의 IP를 적는다: `FARM_URL=http://<보드 IP>/api/data`. 공유기가 IP를 바꾸면 보드가 무응답으로 보이니, 공유기(TP-Link) 설정에서 보드에 고정 IP(주소 예약)를 주는 게 좋다. 보드의 IP는 시험 페이지에서 `w` 명령으로도 볼 수 있다.

## 서버에 설치

파일은 `~/Server/smart-farm-gateway`에 둔다 (2026-11-29 복사함). `.env`에는 `LISTEN_HOST`(서버의 Tailscale 주소), `FARM_URL`(보드 IP), Telegram 값(기존 `climate-gateway`의 봇 설정을 복사)이 들어 있다. `.env.example`을 다시 복사하면 이 설정이 지워지니 하지 않는다.

**사용자 서비스**로 돈다 (2026-11-29). 비밀번호(sudo) 없이 다시 켤 수 있다. 서버 계정에 linger가 켜져 있어 재부팅하면 저절로 켜진다.

- 서비스 파일: `~/.config/systemd/user/smart-farm-gateway.service` (원본 [smart-farm-gateway.user.service](smart-farm-gateway.user.service))
- 다시 켜기: `systemctl --user restart smart-farm-gateway` (`gateway.py`나 `.env`를 바꾼 뒤)
- 상태: `systemctl --user status smart-farm-gateway --no-pager`
- 로그: `journalctl --user -u smart-farm-gateway -f`
- `dashboard.html`은 요청마다 새로 읽어서, 화면만 고칠 때는 다시 켤 필요가 없다

처음에는 시스템 서비스(`/etc/systemd/system`, [smart-farm-gateway.service](smart-farm-gateway.service))로 설치했다가, 재시작할 때마다 비밀번호를 묻지 않도록 사용자 서비스로 옮겼다.

## 시험

Mac에서 가짜 보드로 확인했다 (2026-11-29): 저장, 물 부족 알림과 해제, 온습도 끊김과 복구, 무응답과 복구, 웹 페이지, 잘못된 입력 400. Telegram 전송은 토큰을 넣은 뒤 실제로 확인해야 한다.
