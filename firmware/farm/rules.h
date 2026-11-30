// Hero's SmartFarm 급수 판단 규칙 (smart-farm-plan.md 4번).
// 아두이노 함수에 의존하지 않아 Mac에서도 시험할 수 있다 (test_rules.cpp).
#pragma once
#include <stdint.h>

struct FarmSettings {
  int soilDryRaw;      // 마른 흙(공기 중) 토양 센서 값
  int soilWetRaw;      // 젖은 흙(물) 토양 센서 값. 정전용량 센서는 젖을수록 값이 작다
  int dryBelowPct;     // 토양 수분이 이 %보다 낮으면 급수
  int doseMl;          // 1회 급수량 (펌프 시험 6단계에서 정한다)
  int dailyCapMl;      // 하루 상한
  int minIntervalMin;  // 급수 사이 최소 간격
  int bootWaitMin;     // 부팅 후 기다리는 시간
};

struct FarmInputs {
  uint32_t uptimeS;             // 부팅 후 지난 시간
  bool timeReady;               // NTP 시각을 받았는지 (하루 누적을 세려면 필요)
  bool waterLow;                // 물통 물 부족
  int soilRaw;                  // 토양 센서 값
  int dailyMl;                  // 오늘 준 양
  int32_t secondsSinceLastWater;  // 마지막 급수 후 지난 초. 기록이 없으면 -1
  bool locked;                  // 오류로 잠김 (사람이 풀어야 한다)
};

enum class Decision : uint8_t { Water, Wait, Stop };

struct FarmVerdict {
  Decision decision;
  const char *code;     // 기계용 짧은 이름
  const char *reason;   // 사람이 읽는 이유
  int soilPct;          // 토양 수분 %, 센서 값이 이상하면 -1
};

// 물통 물 부족 판정. 부족은 한 번만 낮게 읽혀도 바로 알리고,
// 해제는 해제 기준을 넘는 값이 clearMs 동안 이어져야 한다 (센서를 빼거나 만질 때 한 번 튀는 값에 풀리지 않게).
struct WaterClear {
  bool counting;     // 해제 기준을 넘는 값이 이어지는 중
  uint32_t sinceMs;  // 이어지기 시작한 때
};

static inline bool nextWaterLow(bool low, WaterClear &c, int value, uint32_t nowMs,
                                int lowBelow, int okAbove, uint32_t clearMs) {
  if (value < lowBelow) low = true;
  if (!low || value <= okAbove) {
    c.counting = false;
    return low;
  }
  if (!c.counting) {
    c.counting = true;
    c.sinceMs = nowMs;
  }
  if (nowMs - c.sinceMs < clearMs) return true;
  c.counting = false;
  return false;
}

// 온습도 수신 판정. 온습도 보드는 60초마다 새로 재고, 한 번 놓치면 75초 뒤부터 다음 성공까지
// "새 값 없음"으로 답한다. 그래서 몇 번 못 받아도 마지막 값을 쓰고, 정해 둔 시간 동안 한 번도
// 못 받을 때만 끊김으로 본다 (기존 온습도 알림과 같은 180초).
struct ClimateLink {
  bool has;             // 새 값을 한 번이라도 받았는지
  uint32_t okAtMs;      // 마지막으로 새 값을 받은 때
  uint32_t failStreak;  // 새 값을 연달아 못 받은 횟수
  uint32_t netStreak;   // 그중 연결 자체가 연달아 안 된 횟수
  uint32_t failTotal;   // 부팅 후 못 받은 횟수
};

static inline void climateGot(ClimateLink &c, uint32_t nowMs) {
  c.has = true;
  c.okAtMs = nowMs;
  c.failStreak = 0;
  c.netStreak = 0;
}

// connected: 온습도 보드가 답은 했는지 (답했지만 새 값이 없는 경우)
static inline void climateMissed(ClimateLink &c, bool connected) {
  c.failStreak++;
  c.failTotal++;
  c.netStreak = connected ? 0 : c.netStreak + 1;
}

static inline bool climateUsable(const ClimateLink &c, uint32_t nowMs, uint32_t staleMs) {
  return c.has && nowMs - c.okAtMs < staleMs;
}

// 다음에 받으러 갈 때까지의 시간. 못 받으면 잠깐 자주 다시 보고, 오래 이어지면 평소 간격으로 돌아간다
// (이름 검색과 접속 시도는 그동안 다른 일을 멈추게 하므로)
static inline uint32_t climateWaitMs(const ClimateLink &c, uint32_t intervalMs, uint32_t retryMs,
                                     uint32_t quickTries) {
  return (c.failStreak > 0 && c.failStreak <= quickTries) ? retryMs : intervalMs;
}

// 저장해 둔 주소를 버리고 이름으로 다시 찾을지
static inline bool climateForgetAddress(const ClimateLink &c, uint32_t after) {
  return c.netStreak >= after;
}

// 센서 값이 보정 범위 근처인지. 범위를 크게 벗어나면 빠졌거나 끊긴 것으로 본다
static inline bool soilValid(const FarmSettings &s, int raw) {
  int lo = (s.soilWetRaw < s.soilDryRaw ? s.soilWetRaw : s.soilDryRaw) - 400;
  int hi = (s.soilWetRaw < s.soilDryRaw ? s.soilDryRaw : s.soilWetRaw) + 400;
  return raw >= lo && raw <= hi && s.soilDryRaw != s.soilWetRaw;
}

static inline int soilPercent(const FarmSettings &s, int raw) {
  if (!soilValid(s, raw)) return -1;
  long pct = (long)(s.soilDryRaw - raw) * 100 / (s.soilDryRaw - s.soilWetRaw);
  if (pct < 0) pct = 0;
  if (pct > 100) pct = 100;
  return (int)pct;
}

// 멈춤(Stop) 조건을 먼저 보고, 그다음 기다림(Wait), 모두 통과하면 급수(Water).
static inline FarmVerdict decide(const FarmSettings &s, const FarmInputs &in) {
  int pct = soilPercent(s, in.soilRaw);
  if (in.locked)
    return {Decision::Stop, "locked", "멈춤: 오류를 확인하고 x로 풀어 주세요", pct};
  if (in.waterLow)
    return {Decision::Stop, "water_low", "멈춤: 물통 물이 부족해요", pct};
  if (pct < 0)
    return {Decision::Stop, "soil_invalid", "멈춤: 토양 센서가 없거나 값이 이상해요", pct};
  if (in.uptimeS < (uint32_t)s.bootWaitMin * 60)
    return {Decision::Wait, "boot_wait", "기다림: 켜진 지 얼마 안 됐어요", pct};
  if (!in.timeReady)
    return {Decision::Wait, "no_time", "기다림: 시각을 아직 몰라요 (Wi-Fi 확인)", pct};
  if (pct >= s.dryBelowPct)
    return {Decision::Wait, "moist", "기다림: 흙이 아직 촉촉해요", pct};
  if (in.secondsSinceLastWater >= 0 && in.secondsSinceLastWater < s.minIntervalMin * 60)
    return {Decision::Wait, "interval", "기다림: 마지막 급수 후 시간이 덜 지났어요", pct};
  if (in.dailyMl + s.doseMl > s.dailyCapMl)
    return {Decision::Wait, "daily_cap", "기다림: 오늘 줄 양을 다 줬어요", pct};
  return {Decision::Water, "dry", "급수: 흙이 말랐어요", pct};
}
