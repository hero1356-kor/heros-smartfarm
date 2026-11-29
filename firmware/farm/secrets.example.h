// 이 파일을 같은 폴더에 secrets.h 라는 이름으로 복사한 뒤, 따옴표 안을 채운다.
// secrets.h는 직접 만들고 직접 고친다. 채팅이나 다른 곳에 붙여 넣지 않는다.
#pragma once

// 집 Wi-Fi (ESP32는 2.4GHz만 된다. 5GHz 전용 이름이면 연결되지 않는다)
#define WIFI_SSID     "와이파이_이름"
#define WIFI_PASSWORD "와이파이_비밀번호"

// Wi-Fi로 업로드할 때 쓸 비밀번호. 새로 하나 정한다 (Wi-Fi 비밀번호와 다르게).
// 비워 두면("") Wi-Fi 업로드를 쓰지 않는다.
#define OTA_PASSWORD  ""
