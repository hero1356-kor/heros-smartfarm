// 급수 판단 규칙 시험 (Mac에서): c++ -std=c++17 -Wall -o /tmp/test_rules firmware/tests/test_rules.cpp && /tmp/test_rules
#include <cstdio>
#include <cstring>
#include "../farm/rules.h"

static int failures = 0;

static void expect(const char *name, const FarmVerdict &v, Decision d, const char *code) {
  bool ok = v.decision == d && std::strcmp(v.code, code) == 0;
  std::printf("%s %-34s -> %-12s %s\n", ok ? "ok  " : "FAIL", name, v.code, v.reason);
  if (!ok) failures++;
}

int main() {
  const FarmSettings s = {2800, 1300, 35, 4, 15, 30, 10};
  // 기본: 켜진 지 1시간, 시각 있음, 물 충분, 흙 마름(2500 → 20%), 오늘 0mL, 기록 없음
  const FarmInputs base = {3600, true, false, 2500, 0, -1, false};
  FarmInputs in;

  expect("마른 흙이면 급수", decide(s, base), Decision::Water, "dry");

  in = base; in.locked = true;
  expect("잠겨 있으면 멈춤", decide(s, in), Decision::Stop, "locked");

  in = base; in.waterLow = true;
  expect("물통 물 부족이면 멈춤", decide(s, in), Decision::Stop, "water_low");

  in = base; in.soilRaw = 40;   // 센서를 안 꽂았을 때 나온 값
  expect("센서 없음(값 40)이면 멈춤", decide(s, in), Decision::Stop, "soil_invalid");

  in = base; in.soilRaw = 4095;
  expect("센서 끊김(4095)이면 멈춤", decide(s, in), Decision::Stop, "soil_invalid");

  in = base; in.uptimeS = 300;
  expect("켜진 지 5분이면 기다림", decide(s, in), Decision::Wait, "boot_wait");

  in = base; in.timeReady = false;
  expect("시각 모르면 기다림", decide(s, in), Decision::Wait, "no_time");

  in = base; in.soilRaw = 1900;  // 60%
  expect("촉촉하면 기다림", decide(s, in), Decision::Wait, "moist");

  in = base; in.soilRaw = 2275;  // 정확히 35%
  expect("건조 기준과 같으면 기다림", decide(s, in), Decision::Wait, "moist");

  in = base; in.secondsSinceLastWater = 20 * 60;
  expect("20분 전에 줬으면 기다림", decide(s, in), Decision::Wait, "interval");

  in = base; in.secondsSinceLastWater = 31 * 60;
  expect("31분 전에 줬으면 급수", decide(s, in), Decision::Water, "dry");

  in = base; in.dailyMl = 12;
  expect("오늘 12mL면 (12+4>15) 기다림", decide(s, in), Decision::Wait, "daily_cap");

  in = base; in.dailyMl = 11;
  expect("오늘 11mL면 (11+4=15) 급수", decide(s, in), Decision::Water, "dry");

  in = base; in.waterLow = true; in.locked = true;
  expect("잠김이 물 부족보다 먼저", decide(s, in), Decision::Stop, "locked");

  // 물 부족 해제: 한 번 튄 값으로는 안 풀리고, 60초 이어져야 풀린다
  {
    WaterClear c = {false, 0};
    bool low = false;
    auto step = [&](const char *name, int value, uint32_t ms, bool want) {
      low = nextWaterLow(low, c, value, ms, 900, 1000, 60000);
      std::printf("%s %-34s -> %s\n", low == want ? "ok  " : "FAIL", name, low ? "low" : "ok");
      if (low != want) failures++;
    };
    step("처음 마른 센서면 바로 부족", 30, 0, true);
    step("한 번 튄 값으로는 안 풀림", 1880, 30000, true);
    step("다시 낮으면 부족 유지", 31, 60000, true);
    step("채운 직후에는 아직 부족", 1300, 90000, true);
    step("30초 이어져도 아직 부족", 1300, 120000, true);
    step("경계값(950)이 끼면 다시 셈", 950, 130000, true);
    step("다시 세기 시작", 1300, 150000, true);
    step("59.9초는 아직", 1300, 209900, true);
    step("60초 이어지면 해제", 1300, 210000, false);
    step("해제 뒤 950은 정상 유지", 950, 240000, false);
    step("900 아래면 바로 부족", 850, 270000, true);
    step("시계가 한 바퀴 돌기 직전", 1300, 0xFFFFF000u, true);
    step("한 바퀴 돌아도 60초로 셈", 1300, 0xFFFFF000u + 60000u, false);
  }

  // 온습도 수신: 센서(60초 측정, 75초 지나면 새 값 없음)를 한 번 놓쳐도 끊김이 아니어야 한다
  {
    auto want = [&](const char *name, bool ok) {
      std::printf("%s %s\n", ok ? "ok  " : "FAIL", name);
      if (!ok) failures++;
    };
    ClimateLink c = {false, 0, 0, 0, 0};
    want("받은 적 없으면 값 없음", !climateUsable(c, 1000, 180000));
    climateGot(c, 1000);
    want("받은 직후는 사용", climateUsable(c, 1000, 180000));
    want("평소에는 60초 간격", climateWaitMs(c, 60000, 10000, 12) == 60000);
    climateMissed(c, true);                                   // 보드는 답했지만 새 값 없음
    want("한 번 못 받아도 마지막 값 유지", climateUsable(c, 61000, 180000));
    want("못 받으면 10초 뒤 다시", climateWaitMs(c, 60000, 10000, 12) == 10000);
    want("답한 경우는 주소를 버리지 않음", !climateForgetAddress(c, 3));
    for (int i = 0; i < 4; i++) climateMissed(c, true);
    want("답이 계속 와도 주소 유지", !climateForgetAddress(c, 3));
    want("179.9초까지는 사용", climateUsable(c, 180900, 180000));
    want("180초 새 값 없으면 끊김", !climateUsable(c, 181000, 180000));
    climateGot(c, 182000);
    want("다시 받으면 복구", climateUsable(c, 182000, 180000) && c.failStreak == 0 && c.failTotal == 5);
    climateMissed(c, false); climateMissed(c, false);
    want("연결 실패 두 번은 주소 유지", !climateForgetAddress(c, 3));
    climateMissed(c, false);
    want("연결 실패 세 번이면 다시 찾음", climateForgetAddress(c, 3));
    for (int i = 0; i < 20; i++) climateMissed(c, false);
    want("오래 못 받으면 60초 간격으로", climateWaitMs(c, 60000, 10000, 12) == 60000);
    climateGot(c, 0xFFFFF000u);
    want("시계가 한 바퀴 돌아도 나이를 셈",
         climateUsable(c, 0xFFFFF000u + 179000u, 180000) && !climateUsable(c, 0xFFFFF000u + 180000u, 180000));
  }

  std::printf("soilPercent 2800->%d 1300->%d 2050->%d 40->%d\n",
              soilPercent(s, 2800), soilPercent(s, 1300), soilPercent(s, 2050), soilPercent(s, 40));
  if (soilPercent(s, 2800) != 0 || soilPercent(s, 1300) != 100 || soilPercent(s, 2050) != 50 || soilPercent(s, 40) != -1) failures++;

  std::printf(failures ? "\n%d개 실패\n" : "\n모두 통과\n", failures);
  return failures ? 1 : 0;
}
