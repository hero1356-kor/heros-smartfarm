# 집 온습도 로그

삼성 서버 climate-gateway가 기록한 집 실내 온습도 기록입니다. (생성: 2026-12-14 KST)

## 파일

- `climate_history_1min.csv` — 가장 긴 기록. CSI 기록(`state/csi.jsonl`, 약 2초 간격)에서 시각·온도·습도만 뽑아 1분 단위 평균으로 줄인 것입니다. 움직임(CSI) 관련 값은 넣지 않았습니다.
  - 10514행, 2026-12-06 22:52 ~ 2026-12-14 06:19 KST
- `climate_minutely.csv` — 게이트웨이 1분 기록(`state/history.json`, 최근 7일만 보관)을 그대로 옮긴 것입니다.
  - 10080행, 2026-12-07 02:09 ~ 2026-12-14 06:19 KST
- `daily_summary.csv` — `climate_history_1min.csv` 기준 KST 날짜별 요약. 12-06과 12-14는 하루 전체가 아닌 일부 구간입니다.

## 열

| 열 | 의미 |
| --- | --- |
| `ts_unix` | UNIX 초 (UTC 기준 에포크) |
| `ts_kst` | 같은 시각의 ISO 8601, 한국시간 (`+09:00`) |
| `temp_c` | 기온 (°C) |
| `humidity_pct` | 상대 습도 (%) |

`daily_summary.csv`: `date`, `temp_mean/min/max`, `humidity_mean/min/max`, `samples`(그날의 1분 행 수).

1분 기록 중 빠진 분은 11곳(대부분 1분, 12-13 12:00~12:05는 4분)입니다.
토큰, 비밀번호, `.env` 값은 포함하지 않았습니다.
