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

  std::printf("soilPercent 2800->%d 1300->%d 2050->%d 40->%d\n",
              soilPercent(s, 2800), soilPercent(s, 1300), soilPercent(s, 2050), soilPercent(s, 40));
  if (soilPercent(s, 2800) != 0 || soilPercent(s, 1300) != 100 || soilPercent(s, 2050) != 50 || soilPercent(s, 40) != -1) failures++;

  std::printf(failures ? "\n%d개 실패\n" : "\n모두 통과\n", failures);
  return failures ? 1 : 0;
}
