# smart-farm-gateway (samsung 서버)

스마트팜 ESP32의 `http://smart-farm.local/api/data`를 1분마다 읽어 기록하고, 문제가 생기면 Telegram으로 알린다. 계획은 [../../smart-farm-plan.md](../../smart-farm-plan.md) 2단계.

- 저장: `state/farm.db` (SQLite, 1분에 한 줄)
- 웹: `http://<LISTEN_HOST>:8795/` 기온, 공기 습도(상대습도), 토양 수분, 밝기, 물통 그래프와 알림 기록. 눈금 간격은 온습도 모니터와 같다. 공기 습도와 토양 수분은 흐름에서 각각 그린다
- JSON: `/api/latest`, `/api/history?hours=24`, `/api/events?limit=20`
- 웹 이름은 "Hero's SmartFarm". 키우는 식물은 웹의 "식물 바꾸기"로 바꾼다 (봉선화, 바질, 상추, 방울토마토, 직접 입력). 며칠째인지, 자라는 단계, 빛과 온도 기준을 보여 준다. 봉선화는 재배세트 화분 모양의 전용 그림과 포장지 기준(발아 20~25°C, 15°C 이하 경고, 빛 5~12시간)을 쓴다
- 식물 카드의 큰 칸은 아이폰 카메라 사진이다 (10초마다 새로 고침, 누르면 원본을 크게). 카메라가 끊기면 식물 그림이 대신 나온다. 작은 그림은 식물 이름 옆에 늘 있다
  - 사진은 원본 그대로 보여 준다. 타임랩스를 나중에 후보정할 수 있게 필름 보정은 뺐다 (2026-11-29)
  - 사진은 같은 서버의 `camera-gateway`(아이폰이 Safari로 보내는 사진)에서 가져온다: `FARM_CAMERA_SNAPSHOT_URL`(기본 `http://127.0.0.1:8789/camera/phone/snapshot.jpg`), `FARM_CAMERA_STATUS_URL`(기본 `.../camera/phone/status`). camera-gateway는 건드리지 않는다
  - `GET /api/camera.jpg`, `GET /api/camera/status`
  - 타임랩스는 15분마다(`FARM_TIMELAPSE_MINUTES`, 매시 0·15·30·45분) 원본 JPEG를 `timelapse/`에 한 장 저장한다. 밤에도 남긴다. 카메라가 끊긴 칸은 비운다. `GET /api/timelapse`는 마지막 파일 이름과 오늘 장수. 사진을 다시 인코딩하지 않는다
- 화면은 어두운 테마가 기본이다. 오른쪽 위 버튼으로 밝게 바꿀 수 있다
- 식물 정보는 `state/plant.json`에 저장한다. `GET /api/plant`, `POST /api/plant` (JSON: `preset`, `name`, `started_on`, `note`)
- 알림 (상태가 2번 연속 바뀔 때만): 물 부족과 해제, 온습도 수신 끊김과 복구, 보드 10분 무응답과 복구, 자동 급수 잠김과 해제, 마른 흙과 회복
- 마른 흙 알림: 펌프를 끈 동안 직접 물을 주라고 알린다. 토양 수분이 기준(`FARM_SOIL_ALERT_PCT`, 비우면 보드의 건조 기준) 아래면 한 번 알리고, 기준보다 5%p 이상 올라와야 "다시 촉촉"을 알린다. 센서 값이 이상하거나 가짜 값이면 판단하지 않는다. 보드의 토양 보정이 맞아야 정확하다
- 싹 감지 알림: 5분마다 카메라 사진을 받아 화분 흙 영역(타원)에서 초록 점(G가 R, B보다 10 이상 큼)을 찾는다. 시작일 뒤 처음 받은 밝은 사진을 기준으로 두고, 기준보다 새로 초록이 된 덩어리(1/3 축소 기준 4점 이상)가 3번 연속 보이면 "싹이 난 것 같아요 (사진 기준 중앙, 왼쪽 위 …)"를 한 번 보낸다. 확인은 사람이 한다. 조명이 꺼진 어두운 사진은 건너뛴다. 화분이나 카메라가 조금(가로 약 ±9%) 움직여도, 화분 테두리를 기준 사진과 맞춰 본 뒤 그만큼 영역을 옮겨서 판단한다. 사진 분석은 Pillow가 필요해 `sprout_check.py`를 `FARM_IMAGE_PYTHON`으로 따로 실행한다. 상태: `GET /api/sprout`, 처음부터 다시: 시작일을 바꾸거나 `POST /api/sprout/reset` `{"confirm": true}`
- 자동 급수 (보드 v2의 `auto` 값): 식물 카드에 판단(급수, 기다림, 멈춤)과 이유, 오늘 양을 보여 준다. 보드가 급수하면 알림을 남긴다. 시험 모드(`mode: dry_run`)의 급수 판단은 기록에만 남기고 Telegram으로는 보내지 않는다
- 토양 수분 %를 `soil_pct` 열에 저장하고 그래프로 보여 준다 (건조 기준을 점선으로). 예전 기록은 빈칸
- 표준 라이브러리만 쓴다. 기존 `climate-gateway`와 같은 구조(systemd)

## 조명 예약 (Tapo 플러그)

- 웹의 "조명" 카드에서 켜는 시각, 끄는 시각, 요일(일~토 버튼)을 정한다. 끄는 시각이 더 이르면 자정을 넘긴다. 요일은 켜지는 날 기준이라 다음 날 새벽까지 이어진다. 고르지 않은 요일은 꺼 둔다. 처음에는 "예약 사용"이 꺼져 있다
- 명령은 켜야 하는지 꺼야 하는지가 바뀔 때(예약 시각, 예약 저장, 서비스 시작)에만 보낸다. 직접 켜거나 끈 상태는 다음 예약 시각까지 유지한다
- 예약 명령이 실패하면 처음 5분은 1분마다, 그 뒤로는 5분마다 다시 보내고, 5분 넘게 안 되면 Telegram으로 알린다. 상태 확인은 5분마다 한다. 직접 누른 명령은 다시 보내지 않는다. 평소의 켜고 끔은 알림 기록에만 남는다
- 플러그는 `tapo_plug.py`가 `tapo` 라이브러리로 다룬다. 계정 정보는 이 프로그램만 읽고 출력하지 않는다
- 설정(`.env`): `FARM_TAPO_HOST`(플러그 IP), `FARM_TAPO_MODEL=p100`, `FARM_TAPO_ENV`(TAPO_EMAIL, TAPO_PASSWORD가 든 파일), `FARM_PLUG_PYTHON`(tapo가 설치된 파이썬)
- Tapo 앱에서 타사 연동(Me > Third-Party Services)을 켜야 한다. 플러그에 Tapo 앱 예약은 만들지 않는다
- `GET /api/light`, `POST /api/light/schedule` (`enabled`, `on`, `off`, `days`: 0 일 ~ 6 토, 없으면 매일), `POST /api/light/switch` (`on`)
- 시험: `python3 -m unittest discover -s server/smart-farm-gateway/tests`

## 접속 주소 (Tailscale 안에서만)

- HTTPS: `https://<서버 이름>.<tailnet>.ts.net:9445/` (Tailscale Serve, 2026-11-29). 끄기: `tailscale serve --https=9445 off`
- HTTP: `http://<서버의 Tailscale 이름 또는 IP>:8795/`
- 공개 인터넷에는 열지 않는다 (`tailscale funnel`을 쓰지 않는다). 웹에 로그인이 없다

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
