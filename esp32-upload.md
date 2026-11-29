# 이 ESP32 업로드 방법

2026-11-28에 같은 보드로 확인했다. 아두이노 IDE 업로드 버튼은 쓰지 않는다.

## 보드

- ESP32-D0WD rev 1.0
- 4MB 플래시, DIO, 40MHz, PSRAM 없음
- USB 시리얼은 CP2102, 포트 `/dev/cu.usbserial-0001`
- 앱 시리얼 모니터는 115200
- 지금 올라가 있는 코드는 [bringup_test](firmware/bringup_test/bringup_test.ino)의 Wi-Fi 판이다 (2026-11-29 10:34, 앱 약 1.14MB를 21조각으로, 모두 성공). 3단계 v2([firmware/farm](firmware/farm/farm.ino))는 아직 올리지 않았다. LCD 판(8조각)과 첫 판(2026-11-28, 8조각, 272초)도 같은 방법으로 올렸다.
- 빌드는 이제 [firmware/build.sh](firmware/build.sh)(arduino-cli)로 한다. Wi-Fi 라이브러리까지 함께 컴파일된다.

온습도 보드(ESP32-C3, `climate-monitor.local`)는 다른 장치다. `/dev/cu.usbmodem*` 를 열지 않는다. 그 포트를 열면 그 보드가 리셋된다.

## 왜 IDE 업로드가 안 되나

이 CP2102 경로에서 보통 크기의 쓰기 블록은 약 64바이트마다 비트 7이 뒤집힌 채 플래시에 들어간다. 검사는 통과한 것처럼 보이다가 MD5가 어긋난다. stub 플래셔는 시작하지 않는다. 그래서 IDE 기본값(stub, 높은 baud)은 플래시를 망가뜨린다.

되는 조건은 이것이다.

- baud 57600
- `--no-stub`
- `--no-compress`
- 쓰기 블록 16바이트 (`ESP32ROM.FLASH_WRITE_SIZE = 16`)
- 한 번에 오래 쓰지 않고 64KB마다 esptool을 새로 띄운다. 길면 `No more data to read from the serial port` 로 끊긴다. 조각마다 최대 3번 다시 시도한다.
- 속도는 약 11kbit/s다. 64KB에 약 47초. 270KB 스케치는 수 분이다.

읽기는 신뢰할 수 있다. 각 조각은 `Hash of data verified` 가 나와야 성공이다.

## 컴파일

FQBN:

```text
esp32:esp32:esp32:FlashMode=dio,FlashFreq=40,FlashSize=4M,PSRAM=disabled,CPUFreq=240
```

도구:

- arduino-cli: `/tmp/arduino-cli` (1.6.0)
- 코어: Arduino ESP32 3.3.12
- 데이터 디렉터리: `~/Library/Arduino15`

`/tmp`에 있는 도구(`arduino-cli`, `esptool-venv`, `esptool.cfg`)는 재부팅하면 지워질 수 있다.

빌드 스크립트: [firmware/build.sh](firmware/build.sh). 업로드용 파일 4개를 `firmware/build/<스케치>/`에 모은다 (`boot_app0.bin` 포함, `merged.bin`은 지움). 기본 스케치는 v2인 `firmware/farm`이다 (2026-11-29부터). 예전 시험 스케치 `firmware/bringup_test`는 참고용으로 남겨 두었고, `secrets.h`가 `farm`으로 옮겨져 그대로는 컴파일되지 않는다.

```bash
firmware/build.sh
```

Wi-Fi가 들어간 판은 `firmware/farm/secrets.h`가 있어야 컴파일된다 (비밀번호는 `firmware/set_wifi_password.sh`로 넣는다). `secrets.example.h`를 복사해 사용자가 직접 채운다. 앱 크기는 약 1.15MB로, 시리얼 업로드에 18조각(약 15분)이 걸린다.

## Wi-Fi 업로드 (OTA)

`secrets.h`에 `OTA_PASSWORD`를 적고 한 번 시리얼로 올리면, 그다음부터는 같은 Wi-Fi에서 올릴 수 있다. 불안정한 USB 경로를 거치지 않아 빠르다.

```bash
python3 ~/Library/Arduino15/packages/esp32/hardware/esp32/3.3.12/tools/espota.py -i smart-farm.local -p 3232 --auth=<OTA 비밀번호> -f firmware/build/farm/farm.ino.bin
```

- 비밀번호는 명령에 직접 쓰지 말고 터미널에서 본인이 입력한다
- 올리는 동안 펌프는 멈추고 LCD에 `Wi-Fi upload`가 나온다
- 새 판에 실수로 Wi-Fi 설정을 빼면 다시 시리얼 업로드로 돌아가야 한다

`merged.bin` 은 올리지 않는다. `--erase-all` 도 하지 않는다.

올라가는 파일과 주소:

| 파일 | 주소 |
|---|---|
| `*.bootloader.bin` | `0x1000` |
| `*.partitions.bin` | `0x8000` |
| `boot_app0.bin` | `0xE000` |
| `*.ino.bin` | `0x10000` 부터 64KB씩 |

## 쓰기

펌프가 연결돼 있으면 업로드 전에 L9110 VCC 선을 뺀다. 업로드하는 몇 분 동안 GPIO25, 26이 정해지지 않은 상태라 펌프가 돌 수 있다.

펌프 시험 페이지([pump-test.html](pump-test.html))가 보드에 연결돼 있으면 먼저 '연결 끊기'를 누른다. 연결된 동안에는 페이지 서버가 포트를 혼자 쓴다.

스크립트: [firmware/flash_esp32.py](firmware/flash_esp32.py)

```bash
export ESPTOOL_CFGFILE=/tmp/esptool.cfg
export PYTHONPATH=/tmp/esptool-venv/lib/python3.12/site-packages
~/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none/bin/python3.12 -u firmware/flash_esp32.py /절대경로/빌드폴더
```

파이썬은 위의 3.12를 쓴다. venv의 `bin/python` 은 시스템 3.9를 가리켜서 쓰면 안 된다.

마지막 조각만 보드를 리셋한다. 그 앞 조각은 부트로더에 머문다.

2026-11-28 시험: `Documents/Arduino/esp32_upload_test` 271764바이트를 8조각으로 올렸다. 두 조각은 통신이 끊겨 재시도 후 해시가 맞았다. 리셋 뒤 시리얼에 `UPLOAD OK` 와 `alive` 가 나왔다.
