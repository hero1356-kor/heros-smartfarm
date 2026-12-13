# smart-farm-gateway (samsung 서버)

스마트팜 ESP32의 `http://smart-farm.local/api/data`를 1분마다 읽어 기록하고, 문제가 생기면 Telegram으로 알린다. 계획은 [../../smart-farm-plan.md](../../smart-farm-plan.md) 2단계.

- 저장: `state/farm.db` (SQLite, 1분에 한 줄)
- 웹: `http://<LISTEN_HOST>:8795/` 기온, 공기 습도(상대습도), 토양 수분, 밝기, 물통 그래프와 알림 기록. 눈금 간격은 온습도 모니터와 같다. 공기 습도와 토양 수분은 흐름에서 각각 그린다
- JSON: `/api/latest`, `/api/history?hours=24`, `/api/events?limit=20`
- 웹 이름은 "Hero's SmartFarm". 키우는 식물은 웹의 "식물 바꾸기"로 바꾼다 (봉선화, 바질, 상추, 방울토마토, 직접 입력). 며칠째인지, 자라는 단계, 빛과 온도 기준을 보여 준다. 봉선화는 재배세트 화분 모양의 전용 그림과 포장지 기준(발아 20~25°C, 15°C 이하 경고, 빛 5~12시간)을 쓴다
- 식물 카드의 큰 칸은 아이폰 카메라 사진이다 (10초마다 새로 고침, 누르면 원본을 크게). 카메라가 끊기면 식물 그림이 대신 나온다. 작은 그림은 식물 이름 옆에 늘 있다
  - 사진은 원본 그대로 보여 준다. 타임랩스를 나중에 후보정할 수 있게 필름 보정은 뺐다 (2026-11-29)
  - 사진은 같은 서버의 `camera-gateway`(아이폰이 Safari로 보내는 사진)에서 가져온다: `FARM_CAMERA_SNAPSHOT_URL`(기본 `http://127.0.0.1:8789/camera/phone/snapshot.jpg`), `FARM_CAMERA_STATUS_URL`(기본 `.../camera/phone/status`). camera-gateway는 건드리지 않는다
  - `GET /api/camera.jpg`, `GET /api/camera/status`. 맨 아래 위쪽 웹캠 실시간은 `GET /api/webcam.mjpg` (camera-gateway `/camera/stream` 을 그대로 잇는다)
  - 타임랩스는 15분마다(`FARM_TIMELAPSE_MINUTES`, 매시 0·15·30·45분) 원본 JPEG를 `timelapse/`에 한 장 저장한다. 밤에도 남긴다. 카메라가 끊긴 칸은 비운다. `GET /api/timelapse`는 마지막 파일 이름과 오늘 장수. `GET /timelapse`에서 저장된 원본을 본다. 목록은 `GET /api/timelapse/frames`, 파일은 `GET /api/timelapse/file/이름.jpg`. 사진을 다시 인코딩하지 않는다. 위쪽 웹캠도 같은 시각에 원본을 `timelapse-webcam/`에 남긴다. 목록은 `GET /api/timelapse/webcam/frames`, 파일은 `GET /api/timelapse/webcam/file/이름.jpg`. 보기 화면에서 웹캠을 고른다. 웹캠 주소를 비우면 저장하지 않는다
  - 타임랩스 화면은 구간을 나눠 보여 준다 (`timelapse.html`의 `RUNS`). 바질은 2026-12-13 14:00 사진부터고, 그 전 사진은 지우지 않고 "이전 기록"에서 본다. 새로 심으면 `RUNS`에 시작 사진 이름을 한 줄 더한다
- 화면은 어두운 테마가 기본이다. 오른쪽 위 버튼으로 밝게 바꿀 수 있다
- 식물 정보는 `state/plant.json`에 저장한다. `GET /api/plant`, `POST /api/plant` (JSON: `preset`, `name`, `started_on`, `note`)
- 알림 (상태가 2번 연속 바뀔 때만): 물 부족과 해제, 온습도 수신 끊김과 복구, 보드 10분 무응답과 복구, 자동 급수 잠김과 해제, 마른 흙과 회복, 토양 센서 이상과 복구
- 토양 센서 이상 알림: 보드의 `soil_ok`가 false면 알린다 (가짜 값이면 제외). 시험 모드에서도 Telegram으로 보내고, 게이트웨이를 켠 때 이미 이상해도 알린다
- 급수 상한 알림: 보드의 `auto.code`가 `daily_cap`(흙이 말랐는데 하루 상한 때문에 못 줌)으로 바뀌면 하루에 한 번 알린다. 시험 모드에서는 기록에만 남긴다
- 마른 흙 알림: 펌프를 끈 동안 직접 물을 주라고 알린다. 토양 수분이 기준(`FARM_SOIL_ALERT_PCT`, 비우면 보드의 건조 기준) 아래면 한 번 알리고, 기준보다 5%p 이상 올라와야 "다시 촉촉"을 알린다. 센서 값이 이상하거나 가짜 값이면 판단하지 않는다. 보드의 토양 보정이 맞아야 정확하다
- 싹 감지 알림: 5분마다 카메라 사진을 받아 화분 흙 영역(타원)에서 초록 점(G가 R, B보다 10 이상 큼)을 찾는다. 시작일 뒤 처음 받은 밝은 사진을 기준으로 두고, 기준보다 새로 초록이 된 덩어리(1/3 축소 기준 4점 이상)가 3번 연속 보이면 "왼쪽 화분(바질 1)에 싹이 난 것 같아요 (사진 기준 중앙, 왼쪽 위 …)"를 한 번 보낸다. 확인은 사람이 한다. 조명이 꺼진 어두운 사진은 건너뛴다. 화분이나 카메라가 조금(가로 약 ±9%) 움직여도, 화분 테두리를 기준 사진과 맞춰 본 뒤 그만큼 영역을 옮겨서 판단한다. 사진 분석은 Pillow가 필요해 `sprout_check.py`를 `FARM_IMAGE_PYTHON`으로 따로 실행한다. 상태: `GET /api/sprout`, 처음부터 다시: 시작일을 바꾸거나 `POST /api/sprout/reset` `{"confirm": true}`
- 꽃 예상일 알림 (날짜 기준, 대략적): 봉선화는 시작일 + 55일을 예상일로 둔다. 일주일 전과 예상일 당일에 Telegram으로 한 번씩 알린다. 국내 품종의 개화 기준은 확인하지 못했으므로 며칠에서 몇 주까지 차이 날 수 있다. 상태: `GET /api/bloom`
- 싹 감지 (위쪽 웹캠): 아이폰과 따로, 화분을 내려다보는 ESP-CAM 사진으로도 `FARM_SPROUT_MINUTES`마다 본다. 어두운 웹캠이라 1.5초 간격 사진 8장(서로 다른 것 6장 이상)을 합쳐 밝힌 뒤(`sprout_check.py --stack`) 같은 기준으로 확인한다. 싹으로 칠 최소 점 수는 화분이 찍힌 크기에 비례한다(지금 위치에서 12점). 자동 색 보정이 흔들리므로 화분 영역 평균이 회색이 되게 색을 맞춘다. 기준 사진에 짝이 없는 가장자리 점은 세지 않는다. 11/30 아침 평가: 싹이 없는 11세트에서 한 장씩 보면 모두 오탐, 8장을 합치면 오탐 0(최소 8점), 사진에 그려 넣은 작은 싹은 모두 잡음. 07:16~07:46의 서로 다른 시각을 기준으로 비교하면 39번 중 1번 한 덩어리(알림은 3번 연속이어야 한다). 낮과 저녁의 빛 변화는 아직 평가하지 못했다. 상태는 `state/sprout_cam/`, `GET /api/sprout`의 `webcam`. 알림은 "위쪽 웹캠: 왼쪽 화분(바질 1)에 싹이 난 것 같아 보여요". 카메라를 옮기면 조준 화면에서 영역을 다시 지정한다
- 화분 2개: 두 카메라가 각각 왼쪽(바질 1, 토양 센서 soil)과 오른쪽(바질 2, soil2) 화분을 모두 본다. 감지기는 카메라와 화분의 짝마다 하나씩 4개이고, 흙 영역·기준 사진·연속 횟수·알림이 서로 따로다. 알림에는 화분 이름이 붙는다. 상태 폴더는 왼쪽이 `state/`, `state/sprout_cam/`이고 오른쪽은 그 안의 `pot2/`다. `GET /api/sprout`의 `pots`와 `webcam.pots`에 화분별 상태가 있고, 맨 위 값은 싹이 확인된 화분(없으면 왼쪽)이다. 다른 화분의 흙은 물을 주면 색이 크게 바뀌므로 카메라가 옮겨졌는지 볼 때 뺀다(`FARM_OTHER_ROI`). 위치 알림은 카메라마다 10분에 한 번만 보낸다. 꽃 확인은 왼쪽 화분만 한다
- 카메라를 옮기면: 화분 밖 장면(철망 등)이 기준 사진과 달라지거나 화분 이동이 맞춰 볼 범위(±8.5%) 끝까지 가면 감지를 멈춘다. 화분만 살짝 밀린 것은 계속 따라간다. 원래 자리로 돌아오면 그대로 이어 간다
  - 화분이 2개라 웹캠의 자동 찾기(`pot_locate.py`, 화분 하나용)는 쓰지 않는다. 두 카메라 모두 조준 화면에서 화분마다 직접 지정한다
  - 아이폰(옆에서 봄)은 자동 찾기가 자주 틀려서 쓰지 않는다. 두 번 움직임이 보이면 직접 지정을 부탁한다. 꽃을 찾는 영역은 지정한 흙 영역에서 따라 만든다
  - 조준 화면 `/aim`: 지금 사진(웹캠은 밝혀서)을 2.5초마다 보여 주고 선명도·밝기를 알려 준다. `직접 지정`은 흙의 왼쪽 끝, 오른쪽 끝, 아래쪽 끝을 차례로 누르고 `저장`. 화분은 화면 위 단추로 고른다. API: `GET /api/aim?camera=webcam|webcam2|iphone|iphone2` (2가 오른쪽 화분), `/api/aim/frame.jpg`, `/api/aim/measure`, `POST /api/aim` (`camera`, `roi`)
  - 영역을 바꾸면 기준 사진을 새로 찍으므로, 이미 난 싹은 더 자라야 잡힌다
  - 평가(11/30): 카메라가 그대로인 실제 사진은 움직임 판정 0, 옮기거나 돌리거나 확대·축소한 사진은 모두 판정. 웹캠 화분 찾기는 옮긴 상황 24가지에서 겹침 0.6 이상 21가지(점수 기준을 올린 뒤 일부는 직접 지정으로 넘어간다)
- 꽃 확인 (사진): `FARM_FLOWER_MINUTES`(기본 10분)마다 화분 위 식물 전체 영역에서 꽃 색 덩어리를 찾는다 (`sprout_check.py --red`). 꽃 색은 빨강~분홍~자홍(색상 290~360°, 0~6°, 채도 40% 이상, 밝기 30% 이상)이고, 갈색 흙과 붉은빛 줄기는 빠진다. 흰 꽃과 보라 꽃은 아직 못 찾는다. 기준 사진에서 이미 자홍~빨강 계열이던 자리(포스터, 그 가장자리, 붉은 전선)와 그 둘레는 보지 않는다. 그래서 분홍 포스터 바로 앞에 핀 꽃은 못 찾는다. 덩어리는 1/3 크기 기준 20점 이상만 센다. 3번 연속 보이면 확인이다. 기준 사진은 알림 기간(예상일 2주 전) 전까지 하루마다 새로 바꾼다. 알림과 웹 그림의 "꽃"은 알림 기간에 확인된 것만 쓴다. 상태: `GET /api/observed`
- 같은 자리 연속: 싹·꽃은 같은 자리(상자가 사진 크기의 1.2% 안에서 닿음)의 덩어리가 3번 이어져야 확인한다. 다른 자리로 옮겨 가면 1부터 다시 센다
- 학습 자료 수집 (`dataset.py`, `FARM_DATASET=0`이면 끔): 감지·알림과 무관하게 `state/dataset/`에 모은다. `index.jsonl`에 한 장당 한 줄(파일, 시각, 카메라, 종류, 화분 영역, 기준 시각, 토양값, 후보 위치)
  - `full` 타임랩스 원본(복사하지 않고 경로만), `stack` 웹캠 합친 사진(15분마다, 싹 확인 뒤에도), `cand` 색 비교가 후보를 본 사진(`blobs[].box`가 그 사진의 상자 px)
  - 파일: `state/dataset/<카메라>/<날짜>/<YYYYMMDD-HHMMSS>_<카메라>_<종류>_<번호>.jpg`, 카메라·종류마다 하루 300장까지
  - 라벨은 `labels.csv`(file,label)에 따로 적고 `index.jsonl`은 고치지 않는다
  - 확인: `tail -n 3 state/dataset/index.jsonl`, `find state/dataset -name '*.jpg' | wc -l`
- 평가: `vision_eval.py <타임랩스 폴더> [--mode red|green]` 으로 알고리즘을 고칠 때마다 타임랩스 사진 전체에서 오탐을 잰다. 싹·꽃이 없는 기간의 사진에서 잡힌 덩어리는 모두 오탐이다. 11/29 사진 8장(밝은 것): 꽃 오탐 0, 싹 오탐 0, 사진 위에 그린 분홍·자홍 꽃은 모두 잡음
- 자동 급수 (보드 v2의 `auto` 값): 식물 카드에 판단(급수, 기다림, 멈춤)과 이유, 오늘 양을 보여 준다. 보드가 급수하면 알림을 남긴다. 시험 모드(`mode: dry_run`)의 급수 판단은 기록에만 남기고 Telegram으로는 보내지 않는다
- 토양 수분 %를 `soil_pct` 열에 저장하고 그래프로 보여 준다 (건조 기준을 점선으로). 예전 기록은 빈칸
- 표준 라이브러리만 쓴다. 기존 `climate-gateway`와 같은 구조(systemd)

## 조명 예약 (Tapo 플러그)

- 웹의 "조명" 카드에서 요일을 누르면 그 요일 하나의 켜는·끄는 시각을 따로 정한다 (예: 평일 06:00, 주말 08:00, 연차·공휴일에는 그 요일만 바꾸거나 `○요일 끄기`). 화면을 열면 오늘 요일이 선택된다. 시각은 막대의 손잡이를 끌거나(30분 단위) 시각 칸에 넣는다. `저장`을 눌러야 반영되고, 같은 시각인 요일끼리 묶어 저장한다. 끄는 시각이 더 이르면 자정을 넘긴다. 요일은 켜지는 날 기준이라 다음 날 새벽까지 이어진다. 예약은 늘 켜져 있다 (화면에서 저장하면 켜진 상태로 저장한다)
- 명령은 켜야 하는지 꺼야 하는지가 바뀔 때(예약 시각, 예약 저장, 서비스 시작)에만 보낸다. 직접 켜거나 끈 상태는 다음 예약 시각까지 유지한다
- 켜져 있던 예약을 API로 끄면(`enabled` false) 그때 한 번 플러그를 끄고, 실패하면 성공할 때까지 다시 보낸다. 직접 켜거나 예약을 다시 켜면 버린다. 서비스를 다시 시작하면 이어서 보내지 않는다
- 예약 명령이 실패하면 처음 5분은 1분마다, 그 뒤로는 5분마다 다시 보내고, 5분 넘게 안 되면 Telegram으로 알린다. 상태 확인은 5분마다 한다. 직접 누른 명령은 다시 보내지 않는다. 평소의 켜고 끔은 알림 기록에만 남는다
- 플러그는 `tapo_plug.py`가 `tapo` 라이브러리로 다룬다. 계정 정보는 이 프로그램만 읽고 출력하지 않는다
- 설정(`.env`): `FARM_TAPO_HOST`(플러그 IP), `FARM_TAPO_MODEL=p100`, `FARM_TAPO_ENV`(TAPO_EMAIL, TAPO_PASSWORD가 든 파일), `FARM_PLUG_PYTHON`(tapo가 설치된 파이썬)
- Tapo 앱에서 타사 연동(Me > Third-Party Services)을 켜야 한다. 플러그에 Tapo 앱 예약은 만들지 않는다
- `GET /api/light`, `POST /api/light/schedule` (`enabled`, `rules`: `[{"days": [1,2,3,4,5], "on": "06:00", "off": "22:00"}, ...]`, 요일은 0 일 ~ 6 토. `rules` 대신 `on`, `off`, `days` 하나도 받는다), `POST /api/light/switch` (`on`)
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

## 화분 영점 (서버에 저장)

- 대시보드의 "위치" → "영점"을 누르면 화분 2개의 위치를 따로(`pots`, 왼쪽부터) 서버(`state/pot_zero.json`)에 저장한다. 값은 기준 사진(`20261213-133000.jpg`) 대비 이동이고, 사진을 1080x1920으로 본 px다. `dx`, `dy`는 두 화분의 가운데 값이며 사진을 맞춰 자를 때 쓴다. 다른 화면에서 열어도 같은 영점이 나오고, 서버를 못 읽으면 이 브라우저에 남은 값을 쓴다
- 영점을 새로 잡을 때마다 기록(history)에 한 줄이 쌓인다. 옛 사진은 그 시각에 적용됐던 영점으로 맞춘다. 기록이 없는 시기는 (0, 0)이다
- `GET /api/pot-zero` (`?at=20261207-201500.jpg` 를 주면 그 사진 시각의 영점도), `POST /api/pot-zero` (JSON: `dx`, `dy`, 선택 `effective_from` 예 `"2026-12-07 20:00"`, 선택 `ref` 기준 사진, 선택 `pots`). 옮긴 뒤 한참 지나 눌렀다면 `effective_from` 으로 옮긴 시각을 적어 둔다
- `GET /api/timelapse/aligned/<사진 이름>.jpg`: 영점대로 화분이 늘 같은 자리에 오게 자른 사진. 자를 자리는 기준 사진마다 다르다 (`pot_zero.py`의 `BOXES`: 화분 1개 때 660x420, 2개 때 두 화분 전체 1344x845). 화분 구성이나 사진 비율이 바뀌면 기준 사진과 `BOXES`, 대시보드의 `GUIDE_REF`·`POT_BOXES`·안내선 그림을 함께 바꾼다. `GET /api/pot-zero/live.jpg`: 지금 사진을 지금 영점으로 자른 것. 타임랩스 화면의 "화분 맞춤" 버튼으로 볼 수 있다
- 자르기는 `pot_crop.py` (Pillow, `FARM_IMAGE_PYTHON`). 맞춘 사진은 `state/pot_zero_aligned/` 에 저장해 두고 같은 영점이면 다시 쓴다. 원본 사진은 건드리지 않는다
- 폴더로 내보내기: `pot_align_export.py --from 20261201 --out ~/pot_aligned`
- 읽기 전용 프록시(`smart-farm-readonly-proxy`)는 허용 목록 방식이라 이 주소들은 지나가지 않는다

## 시험

Mac에서 가짜 보드로 확인했다 (2026-11-29): 저장, 물 부족 알림과 해제, 온습도 끊김과 복구, 무응답과 복구, 웹 페이지, 잘못된 입력 400. Telegram 전송은 토큰을 넣은 뒤 실제로 확인해야 한다.
