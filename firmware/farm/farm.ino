/*
 * Hero's SmartFarm - 스마트팜 펌웨어 v2 (3단계: 물 안 주는 모드)
 *
 * 1분마다 급수 규칙(smart-farm-plan.md 4번, rules.h)으로 판단한다.
 * PUMP_ENABLED가 false인 동안은 펌프를 켜지 않고 "지금이면 급수함"을 기록만 한다.
 * 급수 기록(오늘 양, 횟수, 마지막 시각, 잠김)은 플래시에 저장해 재부팅해도 남는다.
 * 1, 2단계 시험 명령(r, l, p, t, d ...)도 그대로 있다. 펌프 시험 페이지에서 쓴다.
 *
 * 자동 급수 명령
 *   a        자동 급수 상태 (판단과 이유, 토양 %, 오늘 양)
 *   f 2500   가짜 토양 값으로 시험 (토양 센서가 오기 전). f 0 이면 끔. 저장하지 않는다
 *   e 35     건조 기준 %: 토양 수분이 이보다 낮으면 급수
 *   k d      지금 토양 값을 "마른 흙" 기준으로 저장 (공기 중이나 마른 흙)
 *   k w      지금 토양 값을 "젖은 흙" 기준으로 저장 (물에 표시선까지)
 *   x        잠김 해제 (오류를 확인한 뒤)
 *
 * 보드: ESP32 Dev Module (ESP32-WROOM-32) / 시리얼 모니터: 115200
 * 업로드: IDE 버튼 금지. ../../esp32-upload.md 와 ../flash_esp32.py 만 사용한다.
 * 배선: ../../wiring.md
 *
 * 명령
 *   h        도움말
 *   r        센서 값 한 번 읽기
 *   m        1초마다 읽기 켜기/끄기
 *   l        RGB LED 시험
 *   p 500    펌프를 500ms 한 번 작동
 *   t 1000   1000ms 펄스를 10번 반복 (토출량 측정)
 *   d 200    펌프 속도(PWM) 0~255, d만 입력하면 현재 값
 *   s        작동 중 즉시 정지
 *   c        LCD 시험 화면 3초
 *   w        Wi-Fi, 시간, 온습도 상태
 *
 * 네트워크 (2단계):
 *   - Wi-Fi 이름과 비밀번호는 secrets.h에 적는다 (secrets.example.h를 복사해서 만든다)
 *   - 같은 Wi-Fi에서 http://smart-farm.local/api/data 로 지금 값을 JSON으로 내보낸다
 *   - 온습도는 기존 보드(climate-monitor.local)의 /api/data에서 1분마다 받는다 (보드의 측정 주기와 같다).
 *     못 받으면 10초 뒤 다시 보고, 3분 동안 새 값이 없을 때만 끊김으로 본다
 *   - secrets.h에 OTA_PASSWORD를 적으면 다음 업로드부터 Wi-Fi로 올릴 수 있다
 *
 * LCD(1602, 4비트 연결)에는 2초마다 온습도, 밝기, 토양 % 두 개(바질 1/바질 2), 상태(OK, LOW 물 부족, ERR 잠김), 시각을 보여 준다.
 * RGB LED: 초록 정상, 노랑 판단 못 함 (토양 센서 없음, 시각 모름), 빨강 물 부족, 잠김, 흙 마름, 파랑 급수.
 * LCD 라이브러리 없이 직접 구동한다 (라이브러리 설치가 필요 없게).
 *
 * 주의: 펌프는 물에 잠긴 상태에서만 작동시키고, 노즐은 빈 컵을 향하게 한다.
 */

#include <WiFi.h>
#include <driver/gpio.h>
#include <ESPmDNS.h>
#include <WebServer.h>
#include <HTTPClient.h>
#include <ArduinoOTA.h>
#include <Update.h>
#include <Preferences.h>
#include <time.h>
#include "rules.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "secrets.h가 없습니다. secrets.example.h를 secrets.h로 복사하고 Wi-Fi 이름과 비밀번호를 적으세요."
#endif

// ---------- 핀 (wiring.md와 동일) ----------
const int PIN_SOIL        = 34;
// 두 번째 화분(바질) 토양 센서. 보드의 SN 핀 = GPIO39 (ADC1, 입력 전용, 부팅 핀 아님). 자동 급수는 첫 화분(PIN_SOIL)만 본다
const int PIN_SOIL2       = 39;
const int PIN_LIGHT       = 35;
const int PIN_WATER_SIG   = 32;
const int PIN_WATER_POWER = 27;
const int PIN_PUMP_IA     = 25;
const int PIN_PUMP_IB     = 26;
const int PIN_LED_R       = 18;
const int PIN_LED_G       = 19;
const int PIN_LED_B       = 23;
// 상태 LED 밝기 (0~255). 켤 때 이 세기로 PWM을 낸다. 1은 약 0.4%로 거의 꺼진 것처럼 보인다.
// 케이지 조명(조도 센서 값)에 따라 바꾼다: 조명이 켜져 있으면(낮) 묻히지 않게 밝게, 꺼지면(밤) 거의 안 보이게 약하게.
// 조도 센서 raw는 조명 켬 약 2100, 끔 0이다 (2026-12-07 실측, 2026-12-16 켬 2160). 오르내리는 값이 흔들려도 깜빡이지 않게 두 기준을 둔다.
const int LED_LEVEL_DAY   = 16;
const int LED_LEVEL_NIGHT = 1;
const int LIGHT_ON_RAW    = 1200;   // 이 이상이면 조명이 켜진 것
const int LIGHT_OFF_RAW   = 400;    // 이 이하로 내려와야 꺼진 것
// LCD 1602 (RW는 GND에 연결)
const int PIN_LCD_RS      = 13;
const int PIN_LCD_E       = 14;
const int PIN_LCD_D4      = 16;
const int PIN_LCD_D5      = 17;
const int PIN_LCD_D6      = 4;
const int PIN_LCD_D7      = 33;

// ---------- 설정 ----------
const unsigned long MAX_PULSE_MS        = 5000;   // 1회 작동 상한
const unsigned long DRAIN_GAP_MS        = 20000;  // 펄스 사이에 호스의 물이 빠지는 시간
const unsigned long MONITOR_INTERVAL_MS = 1000;
const int           PULSE_COUNT         = 10;     // t 명령의 반복 횟수
const unsigned long LCD_INTERVAL_MS     = 2000;   // LCD 갱신 (밝기)
const unsigned long LCD_SYNC_INTERVAL_MS = 10000; // LCD 4비트 동기 다시 맞추기
const unsigned long WATER_INTERVAL_MS   = 30000;  // 물높이 읽기 (부식을 줄이려고 드물게)
// 물높이는 양을 재지 않고 센서가 물에 닿는지만 본다. 11/29 실측(풀다운 켬): 물 밖 0~45, 담그면 200~330
const int           WATER_LOW_BELOW     = 100;    // 이 값보다 낮으면 센서가 물 밖: 물 보충
const int           WATER_OK_ABOVE      = 150;    // 이 값보다 높아야 물 부족 해제
const unsigned long WATER_CLEAR_MS      = 60000;  // 해제 기준을 이만큼 이어서 넘어야 해제

int pumpDuty = 255;
bool monitorOn = false;
unsigned long lastMonitor = 0;
unsigned long lastLcd = 0;
unsigned long lastWaterRead = 0;
int lastLight = 0;
int ledLevel = LED_LEVEL_NIGHT;   // 지금 쓰는 LED 밝기 (updateLedLevel이 조도에 따라 바꾼다)
int lastWater = 0;
bool waterLow = false;
WaterClear waterClear = {false, 0};

// ---------- 네트워크 설정 ----------
const char *DEVICE_NAME  = "smart-farm";        // smart-farm.local
const char *CLIMATE_HOST = "climate-monitor";   // 온습도 보드 (climate-monitor.local)
const unsigned long CLIMATE_INTERVAL_MS = 60000;   // 온습도 보드가 새로 재는 주기
const unsigned long CLIMATE_STALE_MS = 180000;     // 이 시간 동안 새 값이 없으면 끊김
const unsigned long CLIMATE_RETRY_MS = 10000;      // 못 받으면 다시 보는 간격
const uint32_t CLIMATE_QUICK_TRIES = 12;           // 이만큼 연달아 못 받으면 다시 평소 간격
const uint32_t CLIMATE_FORGET_AFTER = 3;           // 연결이 이만큼 연달아 안 되면 주소를 다시 찾는다
const unsigned long WIFI_RETRY_MS       = 30000;

// ---------- 자동 급수 ----------
// false면 펌프를 켜지 않고 "지금이면 급수함"을 기록만 한다. 새 펌프 시험(4단계)이 끝나면 true로 바꾼다.
const bool PUMP_ENABLED = false;
const unsigned long CONTROL_INTERVAL_MS = 60000;            // 1분마다 판단
const unsigned long RESPONSE_CHECK_MS   = 10UL * 60 * 1000;  // 급수 10분 뒤 흙이 젖었는지 본다
const int RESPONSE_MIN_RISE_PCT = 3;    // 토양 수분이 이만큼 이상 올라야 "젖었다"
const int NO_RESPONSE_LIMIT     = 3;    // 연속 이 횟수만큼 반응이 없으면 잠근다
const unsigned long AUTO_PULSE_MS = 1000;  // 1회 펌프 작동 시간 (4단계 펌프 시험에서 정한다)

// 바질(두 번째 화분) 토양 보정. 센서를 달기 전까지는 첫 화분과 같은 값을 임시로 쓴다.
// TODO: 센서를 달고 마른 공기 값(SOIL2_DRY_RAW)과 물 컵에 담근 값(SOIL2_WET_RAW)을 실측해서 바꾼다 (wiring.md 참고)
const int SOIL2_DRY_RAW = 2490;
const int SOIL2_WET_RAW = 950;

// 마른 값, 젖은 값은 토양 센서가 오면 k d, k w로 다시 잰다. 1회 4mL, 하루 15mL는 시작값
FarmSettings farm = {2490, 950, 35, 4, 15, 30, 10};   // 토양 보정 11/29 화분 실측: 물 주기 전 2490, 준 뒤 950
Preferences prefs;
uint32_t dayKey = 0;          // 오늘 날짜 YYYYMMDD (하루 누적을 넘길 때 쓴다)
int dailyMl = 0;
int wateringsToday = 0;
uint32_t lastWaterEpoch = 0;  // 마지막 급수 시각 (UNIX 초), 없으면 0
int noResponseCount = 0;
bool locked = false;
String lockReason = "";
int fakeSoil = 0;             // 0이 아니면 이 값을 토양 값으로 쓴다 (시험용, 저장 안 함)
int lastSoilRaw = 0;
int lastSoil2Raw = 0;         // 바질 화분 토양 값. 기록과 표시용이고 급수 판단에는 쓰지 않는다
FarmVerdict lastVerdict = {Decision::Wait, "starting", "준비 중", -1};
unsigned long lastControl = 0;
bool responsePending = false;
int soilPctBeforeWater = -1;
unsigned long wateredAtMs = 0;

WebServer web(80);
bool netStarted = false;
unsigned long lastWifiTry = 0;
unsigned long lastClimate = 0;
IPAddress climateIp;
float climateTemp = 0;
float climateHum = 0;
ClimateLink climateLink = {false, 0, 0, 0, 0};
char climateFail[16] = "";   // 마지막으로 못 받은 이유: not_found, http_<번호>, stale, bad_body

bool otaEnabled() { return strlen(OTA_PASSWORD) > 0; }
bool timeReady() { return time(nullptr) > 1700000000; }   // NTP로 시각을 받았는지

void formatTime(char *out, size_t n, const char *fmt) {
  time_t now = time(nullptr);
  struct tm t;
  localtime_r(&now, &t);
  strftime(out, n, fmt, &t);
}

bool climateFresh() {
  return climateUsable(climateLink, millis(), CLIMATE_STALE_MS);
}

// ---------- 출력 ----------
// 밝기는 analogWrite(PWM)로 낮춘다. digitalWrite는 켜짐/꺼짐뿐이라 너무 밝다
void setLed(bool r, bool g, bool b) {
  analogWrite(PIN_LED_R, r ? ledLevel : 0);
  analogWrite(PIN_LED_G, g ? ledLevel : 0);
  analogWrite(PIN_LED_B, b ? ledLevel : 0);
}

// 조도 센서로 LED 밝기를 정한다. 바뀌었으면 true (그때 LED를 다시 켜야 새 밝기가 적용된다)
bool updateLedLevel() {
  int next = ledLevel;
  if (lastLight >= LIGHT_ON_RAW) next = LED_LEVEL_DAY;
  else if (lastLight <= LIGHT_OFF_RAW) next = LED_LEVEL_NIGHT;
  if (next == ledLevel) return false;
  ledLevel = next;
  return true;
}

void showStatusLed() {
  if (locked || waterLow) setLed(true, false, false);               // 빨강: 잠김, 물 부족
  else if (lastVerdict.decision == Decision::Stop || !timeReady())
    setLed(true, true, false);                                       // 노랑: 판단 못 함
  else if (lastVerdict.decision == Decision::Water) setLed(true, false, false);  // 빨강: 흙이 말라 물을 줘야 함
  else setLed(false, true, false);                                   // 초록: 정상
}

// ---------- LCD (HD44780, 4비트) ----------
void lcdPulse() {
  digitalWrite(PIN_LCD_E, LOW);  delayMicroseconds(1);
  digitalWrite(PIN_LCD_E, HIGH); delayMicroseconds(1);
  digitalWrite(PIN_LCD_E, LOW);  delayMicroseconds(100);
}

void lcdWrite4(uint8_t nibble) {
  digitalWrite(PIN_LCD_D4, (nibble >> 0) & 1);
  digitalWrite(PIN_LCD_D5, (nibble >> 1) & 1);
  digitalWrite(PIN_LCD_D6, (nibble >> 2) & 1);
  digitalWrite(PIN_LCD_D7, (nibble >> 3) & 1);
  lcdPulse();
}

void lcdSend(uint8_t value, bool isData) {
  digitalWrite(PIN_LCD_RS, isData ? HIGH : LOW);
  lcdWrite4(value >> 4);
  lcdWrite4(value & 0x0F);
}

void lcdCommand(uint8_t value) {
  lcdSend(value, false);
  if (value <= 0x03) delay(2);   // 지우기, 처음으로는 오래 걸린다
}

// 4비트 연결은 신호가 한 번 튀면 글자의 앞뒤 절반이 어긋나 계속 깨져 보인다.
// 이 순서는 화면을 지우지 않고 어긋난 상태에서 되돌린다.
void lcdSync() {
  digitalWrite(PIN_LCD_RS, LOW);
  lcdWrite4(0x03); delay(5);       // 데이터시트의 4비트 초기화 순서
  lcdWrite4(0x03); delay(5);
  lcdWrite4(0x03); delayMicroseconds(150);
  lcdWrite4(0x02); delayMicroseconds(150);
  lcdCommand(0x28);                // 4비트, 2줄, 5x8
  lcdCommand(0x0C);                // 화면 켬, 커서 끔
  lcdCommand(0x06);                // 글자를 쓰면 오른쪽으로
}

void lcdBegin() {
  const int pins[] = {PIN_LCD_RS, PIN_LCD_E, PIN_LCD_D4, PIN_LCD_D5, PIN_LCD_D6, PIN_LCD_D7};
  for (int p : pins) { pinMode(p, OUTPUT); digitalWrite(p, LOW); }
  delay(50);                       // LCD 전원이 안정될 때까지
  lcdSync();
  lcdCommand(0x01);                // 지우기
}

// row 줄에 16칸을 채워 쓴다 (남는 칸은 공백). 영문, 숫자만 표시된다.
void lcdLine(int row, const char *text) {
  lcdCommand(0x80 | (row ? 0x40 : 0x00));
  int i = 0;
  for (; i < 16 && text[i]; i++) lcdSend((uint8_t)text[i], true);
  for (; i < 16; i++) lcdSend(' ', true);
}

void updateWaterState(int water) {
  lastWater = water;
  waterLow = nextWaterLow(waterLow, waterClear, water, millis(),
                          WATER_LOW_BELOW, WATER_OK_ABOVE, WATER_CLEAR_MS);
}

// 윗줄: T온도 H습도 L밝기   아랫줄: S토양1/토양2 상태 시:분 (상태: OK, LOW 물 부족, ERR 잠김, 토양 %는 2칸이라 100은 99, 못 읽으면 --)
void lcdShowStatus() {
  char row0[17];
  char row1[17];
  char clock[6] = "--:--";
  char soil[8] = "--/--";
  if (timeReady()) formatTime(clock, sizeof(clock), "%H:%M");
  if (climateFresh()) {
    snprintf(row0, sizeof(row0), "T%4.1f H%2d L%4d", climateTemp, (int)(climateHum + 0.5f), lastLight);
  } else {
    snprintf(row0, sizeof(row0), "T --.- H-- L%4d", lastLight);
  }
  int soil2Pct = soil2Percent(lastSoil2Raw);   // 바질 2 (soil2)
  if (lastVerdict.soilPct >= 0 || soil2Pct >= 0) {
    char first[4] = "--", second[4] = "--";
    if (lastVerdict.soilPct >= 0) snprintf(first, sizeof(first), "%02d", min(lastVerdict.soilPct, 99));
    if (soil2Pct >= 0) snprintf(second, sizeof(second), "%02d", min(soil2Pct, 99));
    snprintf(soil, sizeof(soil), "%s/%s", first, second);
  }
  const char *state = locked ? "ERR" : (waterLow ? "LOW" : "OK");
  snprintf(row1, sizeof(row1), "S%s %-3s %5s", soil, state, clock);   // 예: S42/38 LOW 22:35 (16칸)
  static unsigned long lastSync = 0;
  if (millis() - lastSync >= LCD_SYNC_INTERVAL_MS) {   // 깨졌어도 곧 돌아오게 한다
    lastSync = millis();
    lcdSync();
  }
  lcdLine(0, row0);
  lcdLine(1, row1);
}

void testLcd() {
  Serial.println("LCD 시험");
  lcdSync();
  lcdLine(0, "0123456789ABCDEF");
  lcdLine(1, "LCD OK  ESP32");
  delay(3000);
  lcdShowStatus();
  Serial.println("LCD 끝");
}

// IA는 analogWrite로만 제어한다. ESP32 코어 3.x에서는 PWM이 연결된 핀에
// digitalWrite를 써도 적용되지 않아, 펌프가 멈추지 않을 수 있다.
void pumpStart() { analogWrite(PIN_PUMP_IA, pumpDuty); }
void pumpStop()  { analogWrite(PIN_PUMP_IA, 0); }

// ---------- 센서 ----------
int readAveraged(int pin) {
  long sum = 0;
  for (int i = 0; i < 16; i++) {
    sum += analogRead(pin);
    delay(2);
  }
  return sum / 16;
}

int readWater() {
  digitalWrite(PIN_WATER_POWER, HIGH);   // 부식을 줄이려고 읽을 때만 전원 공급
  analogRead(PIN_WATER_SIG);             // 핀을 아날로그로 잡은 뒤에 풀다운을 켜야 유지된다
  gpio_pulldown_en((gpio_num_t)PIN_WATER_SIG);   // 센서 선이 빠지면 값이 떠다니지 않고 0 근처가 되게
  delay(50);
  int value = readAveraged(PIN_WATER_SIG);
  gpio_pulldown_dis((gpio_num_t)PIN_WATER_SIG);
  digitalWrite(PIN_WATER_POWER, LOW);
  return value;
}

// 토양 값. 가짜 값(f 명령)이 있으면 그것을 쓴다
int readSoil() {
  lastSoilRaw = fakeSoil > 0 ? fakeSoil : readAveraged(PIN_SOIL);
  return lastSoilRaw;
}

// 바질 토양 값. 급수 판단에는 쓰지 않는다
int readSoil2() {
  lastSoil2Raw = readAveraged(PIN_SOIL2);
  return lastSoil2Raw;
}

// 바질 토양 %. 보정 범위에서 크게 벗어나면(센서 없음, 선 빠짐) -1
int soil2Percent(int raw) {
  FarmSettings s = farm;
  s.soilDryRaw = SOIL2_DRY_RAW;
  s.soilWetRaw = SOIL2_WET_RAW;
  return soilPercent(s, raw);
}

void printSensors() {
  int soil  = readSoil();
  int soil2 = readSoil2();
  int light = readAveraged(PIN_LIGHT);
  int water = readWater();
  lastLight = light;
  updateWaterState(water);
  lastWaterRead = millis();
  Serial.print("soil=");   Serial.print(soil);
  Serial.print(" soil2=");  Serial.print(soil2);
  Serial.print(" light="); Serial.print(light);
  Serial.print(" water="); Serial.println(water);
}

// ---------- 시간과 정지 ----------
bool stopRequested() {
  while (Serial.available() > 0) {
    int c = Serial.read();
    if (c == 's' || c == 'S') return true;
  }
  return false;
}

// ms 동안 기다린다. 그 사이 s가 입력되면 false를 돌려준다.
bool waitOrStop(unsigned long ms) {
  unsigned long start = millis();
  while (millis() - start < ms) {
    if (stopRequested()) return false;
    delay(1);
  }
  return true;
}

// ---------- 펌프 시험 ----------
bool pumpPulse(unsigned long ms) {
  setLed(false, false, true);            // 파랑 = 급수 중
  pumpStart();
  bool completed = waitOrStop(ms);
  pumpStop();
  showStatusLed();
  return completed;
}

void singlePulse(unsigned long ms) {
  Serial.print("펌프 "); Serial.print(ms);
  Serial.print("ms, 속도 "); Serial.println(pumpDuty);
  bool completed = pumpPulse(ms);
  Serial.println(completed ? "완료" : "정지");
}

void pulseSeries(unsigned long ms) {
  Serial.println("호스가 빈 상태에서 시작합니다. 정지: s");
  for (int i = 1; i <= PULSE_COUNT; i++) {
    Serial.print("펄스 "); Serial.print(i);
    Serial.print("/"); Serial.println(PULSE_COUNT);
    bool ok = pumpPulse(ms);
    if (ok && i < PULSE_COUNT) ok = waitOrStop(DRAIN_GAP_MS);
    if (!ok) {
      Serial.println("정지. 이번 측정값은 쓰지 마세요.");
      return;
    }
  }
  Serial.print("완료. 나온 물의 무게(g)를 ");
  Serial.print(PULSE_COUNT);
  Serial.println("으로 나누면 1회 토출량(mL)입니다.");
}

// ---------- 네트워크 ----------
bool useFallbackWifi = false;

void wifiBegin() {
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(DEVICE_NAME);
  useFallbackWifi = false;
  WiFi.begin(WIFI_PRIMARY_SSID, WIFI_PRIMARY_PASSWORD);
  lastWifiTry = millis();
}

// JSON 본문에서 "key": 뒤의 숫자를 읽는다 (라이브러리 없이 필요한 값만).
bool jsonNumber(const String &body, const char *key, float &out) {
  String pattern = String("\"") + key + "\":";
  int at = body.indexOf(pattern);
  if (at < 0) return false;
  String rest = body.substring(at + pattern.length());
  rest.trim();
  if (rest.length() == 0 || !(isDigit(rest.charAt(0)) || rest.charAt(0) == '-')) return false;
  out = rest.toFloat();
  return true;
}

bool jsonTrue(const String &body, const char *key) {
  return body.indexOf(String("\"") + key + "\":true") >= 0;
}

void climateFailed(const char *why, bool connected) {
  snprintf(climateFail, sizeof(climateFail), "%s", why);
  climateMissed(climateLink, connected);
  if (climateForgetAddress(climateLink, CLIMATE_FORGET_AFTER)) climateIp = IPAddress();   // 주소가 바뀌었을 수 있다
}

void fetchClimate() {
  if (climateIp == IPAddress()) climateIp = MDNS.queryHost(CLIMATE_HOST, 2000);
  if (climateIp == IPAddress() && WiFi.localIP()[2] == 50) climateIp = IPAddress(192, 168, 50, 35);
  if (climateIp == IPAddress()) {
    climateFailed("not_found", false);
    Serial.println("온습도 보드를 찾지 못했어요");
    return;
  }
  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(3000);
  if (!http.begin("http://" + climateIp.toString() + "/api/data")) {
    climateFailed("bad_url", false);
    return;
  }
  int code = http.GET();
  if (code == 200) {
    String body = http.getString();
    float t, h;
    if (!jsonTrue(body, "valid") || !jsonTrue(body, "fresh")) {
      climateFailed("stale", true);       // 보드는 답했지만 센서의 새 값이 아직 없다
    } else if (jsonNumber(body, "temperature", t) && jsonNumber(body, "humidity", h)) {
      climateTemp = t;
      climateHum = h;
      climateGot(climateLink, millis());
    } else {
      climateFailed("bad_body", true);
    }
  } else {
    char why[16];
    snprintf(why, sizeof(why), "http_%d", code);
    climateFailed(why, false);
  }
  http.end();
}

// ---------- 자동 급수 ----------
uint32_t todayKey() {
  if (!timeReady()) return 0;
  time_t now = time(nullptr);
  struct tm t;
  localtime_r(&now, &t);
  return (t.tm_year + 1900) * 10000 + (t.tm_mon + 1) * 100 + t.tm_mday;
}

void loadFarm() {
  prefs.begin("farm", false);
  farm.soilDryRaw  = prefs.getInt("sdry", farm.soilDryRaw);
  farm.soilWetRaw  = prefs.getInt("swet", farm.soilWetRaw);
  farm.dryBelowPct = prefs.getInt("dryp", farm.dryBelowPct);
  dayKey          = prefs.getUInt("day", 0);
  dailyMl         = prefs.getInt("dml", 0);
  wateringsToday  = prefs.getInt("cnt", 0);
  lastWaterEpoch  = prefs.getUInt("last", 0);
  noResponseCount = prefs.getInt("nores", 0);
  locked          = prefs.getBool("lock", false);
  lockReason      = prefs.getString("lockwhy", "");
}

void saveRecord() {
  prefs.putUInt("day", dayKey);
  prefs.putInt("dml", dailyMl);
  prefs.putInt("cnt", wateringsToday);
  prefs.putUInt("last", lastWaterEpoch);
  prefs.putInt("nores", noResponseCount);
  prefs.putBool("lock", locked);
  prefs.putString("lockwhy", lockReason);
}

void lockFarm(const String &why) {
  locked = true;
  lockReason = why;
  saveRecord();
  Serial.print("자동 급수 잠김: ");
  Serial.println(why);
}

// 날짜가 바뀌면 오늘 급수량을 0으로
void rollDay() {
  uint32_t key = todayKey();
  if (key && key != dayKey) {
    dayKey = key;
    dailyMl = 0;
    wateringsToday = 0;
    saveRecord();
    Serial.println("새 날: 오늘 급수량을 0으로 했어요");
  }
}

// 급수 뒤 RESPONSE_CHECK_MS가 지나면 흙이 젖었는지 본다. 연속으로 그대로면 잠근다
void checkResponse(int soilPct) {
  if (!responsePending || millis() - wateredAtMs < RESPONSE_CHECK_MS) return;
  responsePending = false;
  if (soilPct >= 0 && soilPctBeforeWater >= 0 && soilPct - soilPctBeforeWater >= RESPONSE_MIN_RISE_PCT) {
    noResponseCount = 0;
  } else {
    noResponseCount++;
    Serial.print("급수 뒤 흙 수분 변화 없음 ");
    Serial.print(noResponseCount);
    Serial.print("/");
    Serial.println(NO_RESPONSE_LIMIT);
    if (noResponseCount >= NO_RESPONSE_LIMIT) {
      lockFarm(PUMP_ENABLED ? "물을 3번 줘도 흙이 젖지 않아요. 펌프, 호스, 센서를 확인해 주세요"
                            : "시험 모드: 급수 판단 3번 뒤에도 흙 수분이 그대로예요. 손으로 물을 줬다면 x로 풀어 주세요");
    }
  }
  saveRecord();
}

void waterOnce(int soilPct) {
  // 펌프를 켜기 전에 기록부터 저장한다 (작동 중에 리셋돼도 횟수에 들어가게)
  dailyMl += farm.doseMl;
  wateringsToday++;
  lastWaterEpoch = (uint32_t)time(nullptr);
  saveRecord();
  soilPctBeforeWater = soilPct;
  wateredAtMs = millis();
  responsePending = true;
  Serial.print(PUMP_ENABLED ? "급수: " : "급수 판단(시험 모드, 펌프 안 켬): ");
  Serial.print(farm.doseMl);
  Serial.print("mL, 오늘 ");
  Serial.print(dailyMl);
  Serial.print("/");
  Serial.print(farm.dailyCapMl);
  Serial.println("mL");
  if (PUMP_ENABLED) {
    pumpPulse(AUTO_PULSE_MS);   // MAX_PULSE_MS 아래, s로 멈출 수 있다
  } else {
    setLed(false, false, true);  // 시험 모드: 파랑을 잠깐 켜서 "줬을 때"를 보여 준다
    delay(800);
  }
}

void controlLoop() {
  if (millis() - lastControl < CONTROL_INTERVAL_MS) return;
  lastControl = millis();
  rollDay();
  int raw = readSoil();
  readSoil2();   // 바질 값도 1분마다 갱신 (판단에는 안 씀)
  checkResponse(soilPercent(farm, raw));
  FarmInputs in;
  in.uptimeS = millis() / 1000;
  in.timeReady = timeReady();
  in.waterLow = waterLow;
  in.soilRaw = raw;
  in.dailyMl = dailyMl;
  in.secondsSinceLastWater = (lastWaterEpoch && timeReady()) ? (int32_t)((uint32_t)time(nullptr) - lastWaterEpoch) : -1;
  in.locked = locked;
  lastVerdict = decide(farm, in);
  if (lastVerdict.decision == Decision::Water) waterOnce(lastVerdict.soilPct);
  showStatusLed();
}

void formatEpoch(uint32_t epoch, char *out, size_t n, const char *fmt) {
  time_t t = epoch;
  struct tm tmv;
  localtime_r(&t, &tmv);
  strftime(out, n, fmt, &tmv);
}

String jsonText(const String &s) {
  String out = "\"";
  for (unsigned i = 0; i < s.length(); i++) {
    char c = s.charAt(i);
    if (c == '"' || c == '\\') out += '\\';
    out += c;
  }
  return out + "\"";
}

String autoJson() {
  const char *decision = lastVerdict.decision == Decision::Water ? "water"
                       : lastVerdict.decision == Decision::Wait ? "wait" : "stop";
  String j = String("{\"mode\":\"") + (PUMP_ENABLED ? "on" : "dry_run") + "\"";
  j += String(",\"decision\":\"") + decision + "\"";
  j += String(",\"code\":\"") + lastVerdict.code + "\"";
  j += ",\"reason\":" + jsonText(lastVerdict.reason);
  j += ",\"daily_ml\":" + String(dailyMl);
  j += ",\"daily_cap_ml\":" + String(farm.dailyCapMl);
  j += ",\"dose_ml\":" + String(farm.doseMl);
  j += ",\"waterings_today\":" + String(wateringsToday);
  j += ",\"dry_below_pct\":" + String(farm.dryBelowPct);
  j += ",\"soil_dry_raw\":" + String(farm.soilDryRaw);
  j += ",\"soil_wet_raw\":" + String(farm.soilWetRaw);
  if (lastWaterEpoch) {
    char stamp[24];
    formatEpoch(lastWaterEpoch, stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S");
    j += ",\"last_water\":" + jsonText(stamp);
  } else {
    j += ",\"last_water\":null";
  }
  j += String(",\"locked\":") + (locked ? "true" : "false");
  j += ",\"lock_reason\":" + (locked ? jsonText(lockReason) : String("null"));
  return j + "}";
}

void printAuto() {
  Serial.print(PUMP_ENABLED ? "자동 급수: 켜짐" : "자동 급수: 시험 모드(펌프 안 켬)");
  Serial.print(" | ");
  Serial.print(lastVerdict.reason);
  Serial.print(" | 토양 ");
  if (lastVerdict.soilPct >= 0) { Serial.print(lastVerdict.soilPct); Serial.print("%"); }
  else Serial.print("--");
  Serial.print(" (값 ");
  Serial.print(lastSoilRaw);
  if (fakeSoil) Serial.print(", 가짜");
  Serial.print(") | 건조 기준 ");
  Serial.print(farm.dryBelowPct);
  Serial.print("% (마름 ");
  Serial.print(farm.soilDryRaw);
  Serial.print(", 젖음 ");
  Serial.print(farm.soilWetRaw);
  Serial.print(") | 오늘 ");
  Serial.print(dailyMl);
  Serial.print("/");
  Serial.print(farm.dailyCapMl);
  Serial.print("mL ");
  Serial.print(wateringsToday);
  Serial.print("회 | 마지막 ");
  if (lastWaterEpoch) {
    char stamp[16];
    formatEpoch(lastWaterEpoch, stamp, sizeof(stamp), "%m-%d %H:%M");
    Serial.print(stamp);
  } else {
    Serial.print("없음");
  }
  if (locked) { Serial.print(" | 잠김: "); Serial.print(lockReason); }
  Serial.println();
}

void handleApiData() {
  char stamp[24];
  bool fresh = climateFresh();
  String j = "{\"device\":\"smart-farm\"";
  if (timeReady()) {
    formatTime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S");
    j += ",\"time\":\"" + String(stamp) + "\"";
  } else {
    j += ",\"time\":null";
  }
  j += ",\"uptime_s\":" + String(millis() / 1000);
  j += ",\"fw\":\"" __DATE__ " " __TIME__ "\"";   // 빌드 시각: OTA 업로드가 반영됐는지 확인용
  j += ",\"rssi\":" + String(WiFi.RSSI());
  j += ",\"light_raw\":" + String(lastLight);
  j += ",\"water_raw\":" + String(lastWater);
  j += String(",\"water_low\":") + (waterLow ? "true" : "false");
  bool soilOk = lastVerdict.soilPct >= 0;
  j += ",\"soil_raw\":" + String(lastSoilRaw);
  j += ",\"soil_pct\":" + (soilOk ? String(lastVerdict.soilPct) : String("null"));
  j += String(",\"soil_ok\":") + (soilOk ? "true" : "false");
  j += String(",\"soil_simulated\":") + (fakeSoil ? "true" : "false");
  int soil2Pct = soil2Percent(lastSoil2Raw);   // 바질(두 번째 화분). 첫 화분과 따로 보정한다
  j += ",\"soil2_raw\":" + String(lastSoil2Raw);
  j += ",\"soil2_pct\":" + (soil2Pct >= 0 ? String(soil2Pct) : String("null"));
  j += String(",\"soil2_ok\":") + (soil2Pct >= 0 ? "true" : "false");
  j += ",\"temp_c\":" + (fresh ? String(climateTemp, 1) : String("null"));
  j += ",\"humidity_pct\":" + (fresh ? String(climateHum, 1) : String("null"));
  j += String(",\"climate_ok\":") + (fresh ? "true" : "false");
  j += ",\"climate_age_s\":" + (climateLink.has ? String((millis() - climateLink.okAtMs) / 1000) : String("null"));
  j += ",\"climate_fails\":" + String(climateLink.failTotal);
  j += ",\"climate_last_fail\":" + (climateFail[0] ? "\"" + String(climateFail) + "\"" : String("null"));
  j += ",\"pump_today_ml\":" + String(dailyMl);
  j += ",\"auto\":" + autoJson();
  j += "}";
  web.sendHeader("Cache-Control", "no-store");
  web.send(200, "application/json; charset=utf-8", j);
}

void handleRoot() {
  web.send(200, "text/plain; charset=utf-8", "Hero's SmartFarm 보드 (v2). 지금 값: /api/data\n");
}

// ---------- Wi-Fi 웹 업로드 (POST /update) ----------
// 서버에서 펌웨어(.ino.bin)를 HTTP로 올린다. 공유기 임시 규칙 없이 이미 열린 80번으로 된다.
// 인증: Basic 사용자 "ota" + OTA_PASSWORD(ArduinoOTA와 같은 비밀번호), 그리고
// X-Requested-With: farm-ota 헤더(다른 웹페이지가 브라우저 로그인을 빌려 올리지 못하게).
// 이미지 첫 바이트(0xE9)와 칩 ID(ESP32 = 0)를 확인하고, 부트로더가 한 번 더 검사한다.
// 올리는 동안 펌프를 끄고 LCD에 표시한다. GET /update 는 빌드 시각만 알려 준다.
const char WEB_OTA_USER[] = "ota";
const char WEB_OTA_HDR[] = "X-Requested-With";
const char WEB_OTA_HDR_VALUE[] = "farm-ota";
const uint16_t WEB_OTA_CHIP_ID = 0;   // ESP32 (ESP32-D0WD)

bool webOtaAuthOk = false;
bool webOtaHeaderChecked = false;
bool webOtaImageOk = false;
String webOtaError;

bool webOtaAuthorized() {
  return otaEnabled()
      && web.header(WEB_OTA_HDR) == WEB_OTA_HDR_VALUE
      && web.authenticate(WEB_OTA_USER, OTA_PASSWORD);
}

void webOtaFail(const String& why) {
  if (webOtaError.length() == 0) webOtaError = why;
  Update.abort();
}

void handleWebOtaInfo() {
  web.send(200, "text/plain", "web-ota ready, built " __DATE__ " " __TIME__ "\n");
}

void handleWebOtaDone() {
  const bool authed = webOtaAuthOk && webOtaAuthorized();
  const bool ok = authed && webOtaImageOk && webOtaError.length() == 0;
  const String why = webOtaError.length() ? webOtaError : String("no image");
  webOtaAuthOk = false;
  webOtaHeaderChecked = false;
  webOtaImageOk = false;
  webOtaError = "";

  if (!authed) {
    web.requestAuthentication();
    return;
  }
  web.sendHeader("Connection", "close");
  if (!ok) {
    web.send(500, "text/plain", "FAIL: " + why + "\n");
    lcdLine(0, "Upload failed");
    return;
  }
  web.send(200, "text/plain", "OK, rebooting\n");
  Serial.println("웹 업로드 완료, 다시 시작");
  delay(500);
  ESP.restart();
}

void handleWebOtaUpload() {
  HTTPUpload& up = web.upload();

  if (up.status == UPLOAD_FILE_START) {
    webOtaHeaderChecked = false;
    webOtaImageOk = false;
    webOtaError = "";
    webOtaAuthOk = webOtaAuthorized();
    if (!webOtaAuthOk) {
      webOtaError = "auth";
      Serial.println("웹 업로드 인증 실패");
      return;
    }
    pumpStop();
    lcdLine(0, "Wi-Fi upload");
    lcdLine(1, "do not unplug");
    Serial.printf("웹 업로드 시작 %s\n", up.filename.c_str());
    if (!Update.begin(UPDATE_SIZE_UNKNOWN))
      webOtaError = String("begin: ") + Update.errorString();
    return;
  }

  if (!webOtaAuthOk) return;

  if (up.status == UPLOAD_FILE_WRITE) {
    if (webOtaError.length()) return;
    if (!webOtaHeaderChecked) {
      webOtaHeaderChecked = true;
      if (up.currentSize < 16 || up.buf[0] != 0xE9) {
        webOtaFail("not an app image");
        return;
      }
      const uint16_t chip = up.buf[12] | (uint16_t(up.buf[13]) << 8);
      if (chip != WEB_OTA_CHIP_ID) {
        webOtaFail("wrong chip id " + String(chip));
        return;
      }
    }
    if (Update.write(up.buf, up.currentSize) != up.currentSize)
      webOtaFail(String("write: ") + Update.errorString());
    return;
  }

  if (up.status == UPLOAD_FILE_END) {
    if (webOtaError.length()) return;
    if (Update.end(true)) {
      webOtaImageOk = true;
      Serial.printf("웹 업로드 %u 바이트 OK\n", (unsigned)up.totalSize);
    } else {
      webOtaError = String("end: ") + Update.errorString();
    }
    return;
  }

  if (up.status == UPLOAD_FILE_ABORTED) {
    webOtaFail("aborted");
    Serial.println("웹 업로드 중단");
  }
}

void startNetServices() {
  MDNS.begin(DEVICE_NAME);
  web.on("/", handleRoot);
  web.on("/api/data", handleApiData);
  {
    const char* otaHeaders[] = { WEB_OTA_HDR };
    web.collectHeaders(otaHeaders, 1);
  }
  web.on("/update", HTTP_GET, handleWebOtaInfo);
  web.on("/update", HTTP_POST, handleWebOtaDone, handleWebOtaUpload);
  web.begin();
  MDNS.addService("http", "tcp", 80);
  configTzTime("KST-9", "pool.ntp.org", "time.google.com");
  if (otaEnabled()) {
    ArduinoOTA.setHostname(DEVICE_NAME);
    ArduinoOTA.setPassword(OTA_PASSWORD);
    ArduinoOTA.setMdnsEnabled(false);   // mDNS는 위에서 이미 켰다
    ArduinoOTA.onStart([]() {
      pumpStop();
      lcdLine(0, "Wi-Fi upload");
      lcdLine(1, "do not unplug");
    });
    ArduinoOTA.begin();
  }
  netStarted = true;
  Serial.print("Wi-Fi 연결됨: ");
  Serial.print(WiFi.localIP());
  Serial.println(" (smart-farm.local)");
}

void networkLoop() {
  if (WiFi.status() == WL_CONNECTED) {
    if (!netStarted) {
      startNetServices();
      lastClimate = millis() - CLIMATE_INTERVAL_MS;   // 바로 한 번 받는다
    }
    web.handleClient();
    if (otaEnabled()) ArduinoOTA.handle();
    if (millis() - lastClimate >= climateWaitMs(climateLink, CLIMATE_INTERVAL_MS, CLIMATE_RETRY_MS, CLIMATE_QUICK_TRIES)) {
      lastClimate = millis();
      fetchClimate();
    }
  } else if (millis() - lastWifiTry >= WIFI_RETRY_MS) {
    WiFi.disconnect();
    useFallbackWifi = !useFallbackWifi;
    if (useFallbackWifi) WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    else WiFi.begin(WIFI_PRIMARY_SSID, WIFI_PRIMARY_PASSWORD);
    lastWifiTry = millis();
  }
}

void printNet() {
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("wifi=연결 ip=");
    Serial.print(WiFi.localIP());
    Serial.print(" rssi=");
    Serial.print(WiFi.RSSI());
  } else {
    Serial.print("wifi=연결 안 됨 (상태 ");
    Serial.print((int)WiFi.status());
    Serial.print(")");
  }
  Serial.print(" 시각=");
  if (timeReady()) {
    char stamp[16];
    formatTime(stamp, sizeof(stamp), "%m-%d %H:%M");
    Serial.print(stamp);
  } else {
    Serial.print("없음");
  }
  Serial.print(" 온습도=");
  if (climateFresh()) {
    Serial.print(climateTemp, 1);
    Serial.print("C ");
    Serial.print(climateHum, 1);
    Serial.print("% (");
    Serial.print((millis() - climateLink.okAtMs) / 1000);
    Serial.println("초 전)");
  } else {
    Serial.println("없음");
  }
}

// ---------- 명령 처리 ----------
void printHelp() {
  Serial.println("h 도움말 | r 읽기 | m 연속 읽기 | l LED | p <ms> 1회 | t <ms> 10회 | d <0~255> 속도 | s 정지 | c LCD | w 네트워크 | a 자동 급수 | f <값> 가짜 토양 | e <%> 건조 기준 | k d/w 토양 보정 | x 잠김 해제");
}

void testLed() {
  Serial.println("빨강"); setLed(true, false, false); delay(700);
  Serial.println("노랑"); setLed(true, true, false); delay(700);
  Serial.println("초록"); setLed(false, true, false); delay(700);
  Serial.println("파랑"); setLed(false, false, true); delay(700);
  showStatusLed();
}

void decideSoon() { lastControl = millis() - CONTROL_INTERVAL_MS; }   // 다음 loop에서 바로 판단

void handleCommand(String line) {
  line.trim();
  if (line.length() == 0) return;

  char cmd = line.charAt(0);
  String arg = line.substring(1);
  arg.trim();
  long value = arg.toInt();

  if (cmd == 'r') {
    printSensors();
  } else if (cmd == 'm') {
    monitorOn = !monitorOn;
    Serial.println(monitorOn ? "연속 읽기 켬" : "연속 읽기 끔");
  } else if (cmd == 'l') {
    testLed();
  } else if (cmd == 'c') {
    testLcd();
  } else if (cmd == 'w') {
    printNet();
  } else if (cmd == 'a') {
    printAuto();
  } else if (cmd == 'f') {
    fakeSoil = constrain(value, 0L, 4095L);
    Serial.print("가짜 토양 값: ");
    Serial.println(fakeSoil ? String(fakeSoil) : String("끔 (센서 값 사용)"));
    decideSoon();
  } else if (cmd == 'e') {
    if (value < 5 || value > 90) {
      Serial.println("건조 기준은 5~90(%)로 적어 주세요. 예: e 35");
      return;
    }
    farm.dryBelowPct = value;
    prefs.putInt("dryp", farm.dryBelowPct);
    Serial.print("건조 기준 = ");
    Serial.print(farm.dryBelowPct);
    Serial.println("%");
    decideSoon();
  } else if (cmd == 'k') {
    char which = arg.length() ? arg.charAt(0) : ' ';
    if (which != 'd' && which != 'w') {
      Serial.println("k d (마른 흙) 또는 k w (젖은 흙)으로 적어 주세요");
      return;
    }
    int raw = readAveraged(PIN_SOIL);   // 가짜 값이 아니라 실제 센서 값
    if (which == 'd') { farm.soilDryRaw = raw; prefs.putInt("sdry", raw); }
    else              { farm.soilWetRaw = raw; prefs.putInt("swet", raw); }
    Serial.print(which == 'd' ? "마른 흙 기준 = " : "젖은 흙 기준 = ");
    Serial.println(raw);
    decideSoon();
  } else if (cmd == 'x') {
    locked = false;
    lockReason = "";
    noResponseCount = 0;
    responsePending = false;
    saveRecord();
    Serial.println("잠김을 풀었어요");
    decideSoon();
  } else if (cmd == 'd') {
    if (arg.length() > 0) pumpDuty = constrain(value, 0L, 255L);
    Serial.print("속도 = "); Serial.println(pumpDuty);
  } else if (cmd == 'p' || cmd == 't') {
    if (value <= 0) {
      Serial.println("작동 시간을 ms로 입력하세요. 예: p 500");
      return;
    }
    unsigned long ms = value;
    if (ms > MAX_PULSE_MS) {
      ms = MAX_PULSE_MS;
      Serial.print("상한 적용: "); Serial.println(ms);
    }
    if (cmd == 'p') singlePulse(ms);
    else pulseSeries(ms);
  } else if (cmd == 's') {
    pumpStop();
    Serial.println("정지");
  } else {
    printHelp();
  }
}

// ---------- 시작 ----------
void setup() {
  // 펌프부터 끈다
  pinMode(PIN_PUMP_IB, OUTPUT);
  digitalWrite(PIN_PUMP_IB, LOW);
  pinMode(PIN_PUMP_IA, OUTPUT);
  pumpStop();

  pinMode(PIN_WATER_POWER, OUTPUT);
  digitalWrite(PIN_WATER_POWER, LOW);
  pinMode(PIN_LED_R, OUTPUT);
  pinMode(PIN_LED_G, OUTPUT);
  pinMode(PIN_LED_B, OUTPUT);
  setLed(false, false, false);

  analogReadResolution(12);              // 0~4095

  lcdBegin();
  lcdLine(0, "Hero's SmartFarm");
  lcdLine(1, "starting...");

  Serial.begin(115200);
  delay(500);
  Serial.println();
  // "스마트팜 시험 스케치"는 펌프 시험 페이지가 재시작을 알아보는 글자라 그대로 둔다
  Serial.println(PUMP_ENABLED ? "스마트팜 시험 스케치 (v2 자동 급수 켜짐). 펌프는 물에 잠긴 상태에서만 작동하세요."
                              : "스마트팜 시험 스케치 (v2 자동 판단, 시험 모드). 펌프는 물에 잠긴 상태에서만 작동하세요.");
  printHelp();
  loadFarm();
  if (locked) { Serial.print("자동 급수 잠김 상태로 시작: "); Serial.println(lockReason); }
  wifiBegin();

  lastLight = readAveraged(PIN_LIGHT);
  updateLedLevel();
  readSoil();
  readSoil2();
  lastVerdict.soilPct = soilPercent(farm, lastSoilRaw);
  updateWaterState(readWater());
  lastWaterRead = millis();
  showStatusLed();
  lcdShowStatus();
  lastLcd = millis();
  lastControl = millis();
}

void loop() {
  if (Serial.available() > 0) {
    handleCommand(Serial.readStringUntil('\n'));
  }
  if (monitorOn && millis() - lastMonitor >= MONITOR_INTERVAL_MS) {
    lastMonitor = millis();
    printSensors();
  }
  if (millis() - lastWaterRead >= WATER_INTERVAL_MS) {
    lastWaterRead = millis();
    updateWaterState(readWater());
    showStatusLed();
  }
  if (millis() - lastLcd >= LCD_INTERVAL_MS) {
    lastLcd = millis();
    lastLight = readAveraged(PIN_LIGHT);
    if (updateLedLevel()) showStatusLed();
    lcdShowStatus();
  }
  controlLoop();
  networkLoop();
}
