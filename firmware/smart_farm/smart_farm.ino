// [v1 폐기] 업로드하지 마세요.
// 급수 상한이 화분 크기에 비해 과다하고, 조도센서(BH1750 가정)가 실제 부품(CdS)과 다릅니다.
// 자세한 내용은 smart-farm-plan.md (v2)를 보세요.
#error "v1 초안은 업로드 금지입니다. smart-farm-plan.md (v2)를 확인하세요."

/*
 * Hero's SmartFarm - ESP32 펌웨어 초안
 *
 * 기능
 *  - 토양습도 측정 (정전식 아날로그 센서, GPIO 34)
 *  - 조도 측정 (BH1750, I2C)
 *  - 점적 급수 (L9110, IA=GPIO25, IB=GPIO26)
 *  - 시리얼로 CSV 기록 출력
 *
 * 안전 제한
 *  - 1회 펌프 작동 최대 시간 (MAX_PULSE_MS)
 *  - 최소 급수 간격 (MIN_WATER_INTERVAL_MS)
 *  - 하루 최대 급수 시간 (DAILY_MAX_PUMP_MS)
 *  - 급수 후 토양습도가 반응하지 않으면 연속 급수를 막고 오류 상태로 전환 (건조 운전/누수 의심)
 *
 * 주의: ML_PER_SEC 과 SOIL_* 값은 실측 후 반드시 수정하세요.
 * 라이브러리: BH1750 (By Christopher Laws) - Arduino Library Manager에서 설치
 */

#include <Wire.h>
#include <BH1750.h>

// ---------- 핀 ----------
const int PIN_PUMP_IA = 25;
const int PIN_PUMP_IB = 26;
const int PIN_SOIL    = 34;

// ---------- 실측 보정값 (수정 필요) ----------
const float ML_PER_SEC = 20.0;      // 실제 펌프 토출량 (mL/s), 10초 실측 후 입력
const int   SOIL_DRY   = 3000;      // 건조 상태 ADC 값 (공기 중 측정)
const int   SOIL_WET   = 1500;      // 충분히 젖은 상태 ADC 값 (물에 담근 상태 등으로 측정)
const int   SOIL_TARGET_PCT = 45;   // 목표 토양습도 (%)
const int   SOIL_DRY_PCT    = 30;   // 이 값보다 건조하면 급수 시작 (%)

// ---------- 안전 제한 ----------
const unsigned long PULSE_MS            = 500;        // 1회 펌프 작동 시간
const unsigned long MAX_PULSE_MS        = 2000;       // 1회 최대 작동 시간 상한 (코드 상한)
const unsigned long SOAK_MS             = 10UL * 60UL * 1000UL; // 급수 후 대기 (10분)
const unsigned long MIN_WATER_INTERVAL_MS = 60UL * 60UL * 1000UL; // 최소 급수 간격 (1시간)
const unsigned long DAILY_MAX_PUMP_MS   = 3000;       // 하루 최대 펌프 작동 시간 (ms)
const unsigned long MEASURE_INTERVAL_MS = 60UL * 1000UL; // 측정 주기 (1분)
const int MAX_NO_RESPONSE_PULSES = 3;                 // 반응 없는 급수 허용 횟수

BH1750 lightMeter;

unsigned long lastMeasure = 0;
unsigned long lastWatering = 0;
unsigned long dailyPumpMs = 0;
unsigned long dayStartMs = 0;
int noResponseCount = 0;
bool faultState = false;
bool hasWatered = false;
int prePct = 0;               // 급수 직전 토양습도 (%)
bool checkPending = false;    // 급수 후 반응 확인 대기 여부

// ---------- 유틸 ----------
int readSoilRaw() {
  // ADC 평균값으로 노이즈 감소
  long sum = 0;
  for (int i = 0; i < 16; i++) {
    sum += analogRead(PIN_SOIL);
    delay(2);
  }
  return sum / 16;
}

int soilPercent(int raw) {
  // 건조(큰 값) -> 0%, 젖음(작은 값) -> 100%
  long pct = map(raw, SOIL_DRY, SOIL_WET, 0, 100);
  if (pct < 0) pct = 0;
  if (pct > 100) pct = 100;
  return (int)pct;
}

void pumpOn()  { digitalWrite(PIN_PUMP_IA, HIGH); digitalWrite(PIN_PUMP_IB, LOW); }
void pumpOff() { digitalWrite(PIN_PUMP_IA, LOW);  digitalWrite(PIN_PUMP_IB, LOW); }

void resetDailyIfNeeded(unsigned long now) {
  if (now - dayStartMs >= 24UL * 60UL * 60UL * 1000UL) {
    dayStartMs = now;
    dailyPumpMs = 0;
  }
}

// 1회 급수: 짧게 작동 후 흙에 스며들 시간 기다림
bool waterPulse(unsigned long now) {
  unsigned long pulse = PULSE_MS;
  if (pulse > MAX_PULSE_MS) pulse = MAX_PULSE_MS;        // 상한 강제
  if (dailyPumpMs + pulse > DAILY_MAX_PUMP_MS) {
    Serial.println("# SKIP: daily pump limit reached");
    return false;
  }

  int before = soilPercent(readSoilRaw());
  pumpOn();
  delay(pulse);
  pumpOff();

  dailyPumpMs += pulse;
  lastWatering = now;
  hasWatered = true;

  float estMl = ML_PER_SEC * (pulse / 1000.0);
  Serial.print("# WATER pulse_ms="); Serial.print(pulse);
  Serial.print(" est_ml="); Serial.print(estMl, 1);
  Serial.print(" before_pct="); Serial.println(before);
  return true;
}

// ---------- 초기화 ----------
void setup() {
  Serial.begin(115200);
  pinMode(PIN_PUMP_IA, OUTPUT);
  pinMode(PIN_PUMP_IB, OUTPUT);
  pumpOff();

  analogReadResolution(12);     // 0~4095
  Wire.begin(21, 22);
  lightMeter.begin(BH1750::CONTINUOUS_HIGH_RES_MODE);

  dayStartMs = millis();
  Serial.println("timestamp_ms,light_lux,soil_raw,soil_pct,pump_daily_ms,fault");
}

// ---------- 메인 루프 ----------
void loop() {
  unsigned long now = millis();
  resetDailyIfNeeded(now);

  if (now - lastMeasure >= MEASURE_INTERVAL_MS || lastMeasure == 0) {
    lastMeasure = now;

    int raw = readSoilRaw();
    int pct = soilPercent(raw);
    float lux = lightMeter.readLightLevel();

    Serial.print(now); Serial.print(",");
    Serial.print(lux, 1); Serial.print(",");
    Serial.print(raw); Serial.print(",");
    Serial.print(pct); Serial.print(",");
    Serial.print(dailyPumpMs); Serial.print(",");
    Serial.println(faultState ? 1 : 0);

    // 급수 판단
    bool intervalOk = !hasWatered || (now - lastWatering >= MIN_WATER_INTERVAL_MS);
    if (!faultState && pct < SOIL_DRY_PCT && intervalOk) {
      if (waterPulse(now)) {
        prePct = pct;
        checkPending = true;
      }
    }

    // 반응 없음 감시: 급수 후 SOAK_MS가 지나도 수분이 오르지 않으면 카운트
    if (checkPending && now - lastWatering >= SOAK_MS) {
      checkPending = false;
      if (pct <= prePct) {
        noResponseCount++;
        Serial.println("# WARN: soil did not respond after watering");
        if (noResponseCount >= MAX_NO_RESPONSE_PULSES) {
          faultState = true;
          pumpOff();
          Serial.println("# FAULT: watering stopped (check pump, water level, sensor)");
        }
      } else {
        noResponseCount = 0;
      }
    }
  }
}
