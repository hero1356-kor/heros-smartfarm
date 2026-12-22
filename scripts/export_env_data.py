#!/usr/bin/env python3
"""Export heros-smartfarm environment sensor history to data/env/ CSV files.

The live history lives in the gateway's SQLite database (state/farm.db),
which is gitignored. This script copies or opens that database read-only
and writes UTF-8 CSVs plus a short README.

Usage (from the repo root, typically on the Mac):

    python3 scripts/export_env_data.py --ssh samsung
    python3 scripts/export_env_data.py --db /path/to/farm.db \\
        --edge-log /path/to/edge_log.csv

Do not point this script at .env or secrets.h. It only reads farm.db and
the optional edge_log.csv.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
SPLIT_BYTES = 50 * 1024 * 1024
REMOTE_DEFAULT = "samsung"
REMOTE_DIR_DEFAULT = "/home/choi/Server/smart-farm-gateway"
SOIL_WET_RAW = 950
SOIL_DRY_RAW = 2490

READINGS_COLUMNS = [
    "ts_unix",
    "ts_kst",
    "device_time",
    "uptime_s",
    "rssi",
    "light_raw",
    "temp_c",
    "humidity_pct",
    "climate_ok",
    "soil_raw",
    "soil_pct",
    "water_raw",
    "water_low",
    "pump_today_ml",
]

EVENTS_COLUMNS = ["ts_unix", "ts_kst", "kind", "message"]


def repo_root() -> Path:
    here = Path(__file__).resolve()
    return here.parent.parent


def iso_kst(ts: int | float | None) -> str | None:
    if ts is None or ts == "":
        return None
    return datetime.fromtimestamp(int(ts), KST).isoformat()


def naive_kst_to_iso(value: str | None) -> str | None:
    """Interpret edge_log's 'YYYY-MM-DD HH:MM' clock as Asia/Seoul."""
    if not value:
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=KST)
            return dt.isoformat()
        except ValueError:
            continue
    return text


def fetch_via_ssh(host: str, remote_dir: str, dest_dir: Path) -> tuple[Path, Path | None]:
    remote_db = f"{host}:{remote_dir.rstrip('/')}/state/farm.db"
    remote_edge = f"{host}:{remote_dir.rstrip('/')}/state/edge_log.csv"
    db_path = dest_dir / "farm.db"
    edge_path = dest_dir / "edge_log.csv"
    scp = ["scp", "-o", "BatchMode=yes"]
    subprocess.run(scp + [remote_db, str(db_path)], check=True)
    edge_ok = subprocess.run(scp + [remote_edge, str(edge_path)]).returncode == 0
    return db_path, edge_path if edge_ok and edge_path.exists() else None


def load_readings(db_path: Path) -> list[dict]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cur.execute(
        "SELECT ts, device_time, uptime_s, rssi, light_raw, water_raw, "
        "water_low, soil_raw, temp_c, humidity_pct, climate_ok, "
        "pump_today_ml, soil_pct FROM readings ORDER BY ts ASC"
    )
    rows = []
    for r in cur.fetchall():
        rows.append(
            {
                "ts_unix": r["ts"],
                "ts_kst": iso_kst(r["ts"]),
                "device_time": r["device_time"],
                "uptime_s": r["uptime_s"],
                "rssi": r["rssi"],
                "light_raw": r["light_raw"],
                "temp_c": r["temp_c"],
                "humidity_pct": r["humidity_pct"],
                "climate_ok": r["climate_ok"],
                "soil_raw": r["soil_raw"],
                "soil_pct": r["soil_pct"],
                "water_raw": r["water_raw"],
                "water_low": r["water_low"],
                "pump_today_ml": r["pump_today_ml"],
            }
        )
    con.close()
    return rows


PRIVATE_ADDRESS = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def redact_addresses(text: str) -> str:
    """The repo is public: keep home network addresses out of event messages."""
    return PRIVATE_ADDRESS.sub("<주소>", text or "")


def load_events(db_path: Path) -> list[dict]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='events'")
    if cur.fetchone() is None:
        con.close()
        return []
    cur.execute("SELECT ts, kind, message FROM events ORDER BY ts ASC, rowid ASC")
    rows = [
        {
            "ts_unix": r["ts"],
            "ts_kst": iso_kst(r["ts"]),
            "kind": r["kind"],
            "message": redact_addresses(r["message"]),
        }
        for r in cur.fetchall()
    ]
    con.close()
    return rows


def load_edge_log(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = []
        for raw in reader:
            row = {k: raw.get(k, "") for k in fieldnames}
            row["ts_kst"] = naive_kst_to_iso(raw.get("time"))
            rows.append(row)
    return rows, (["ts_kst"] + [c for c in fieldnames if c != "ts_kst"])


def month_key(ts_kst: str | None, ts_unix) -> str:
    if ts_kst:
        return ts_kst[:7]
    if ts_unix is not None:
        return datetime.fromtimestamp(int(ts_unix), KST).strftime("%Y-%m")
    return "unknown"


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            out = {k: "" if row.get(k) is None else row.get(k) for k in columns}
            writer.writerow(out)


def write_readings(out_dir: Path, rows: list[dict]) -> list[Path]:
    """Write one CSV, or one file per month if a single file would exceed 50MB."""
    probe = out_dir / "readings.csv"
    write_csv(probe, READINGS_COLUMNS, rows)
    size = probe.stat().st_size
    if size <= SPLIT_BYTES:
        return [probe]
    probe.unlink()
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[month_key(row.get("ts_kst"), row.get("ts_unix"))].append(row)
    paths = []
    for month in sorted(grouped):
        path = out_dir / f"readings-{month}.csv"
        write_csv(path, READINGS_COLUMNS, grouped[month])
        paths.append(path)
    return paths


def range_of(rows: list[dict]) -> tuple[str, str]:
    if not rows:
        return ("", "")
    times = [r.get("ts_kst") or "" for r in rows]
    times = [t for t in times if t]
    if not times:
        return ("", "")
    return times[0], times[-1]


def format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


def write_readme(
    out_dir: Path,
    exported_at: str,
    readings: list[dict],
    events: list[dict],
    edge_rows: list[dict],
    files: list[tuple[str, int, int, str, str]],
    source_note: str,
) -> None:
    r0, r1 = range_of(readings)
    e0, e1 = range_of(events)
    edge_times = [r.get("ts_kst") or r.get("time") or "" for r in edge_rows]
    edge_times = [t for t in edge_times if t]
    edge_range = (edge_times[0], edge_times[-1]) if edge_times else ("", "")

    file_lines = "\n".join(
        f"- `{name}` — {count} rows, {format_size(size)}"
        + (f", {start} ~ {end}" if start and end else "")
        for name, count, size, start, end in files
    )

    text = f"""# 스마트팜 환경 데이터

게이트웨이 SQLite(`state/farm.db`)에 쌓인 센서 기록을 CSV로 내보낸 것입니다.
원본 DB는 저장소에 넣지 않습니다(`.gitignore`의 `server/smart-farm-gateway/state/`).

- 내보낸 시각: {exported_at}
- 출처: {source_note}
- 다시 내보내기 (맥에서 저장소 루트): `python3 scripts/export_env_data.py --ssh samsung`

토큰, 비밀번호, `.env`/`secrets.h` 값, MAC 주소, 테일넷 호스트명·IP는 포함하지 않았습니다.
사진·타임랩스·학습용 데이터셋(`dataset/`)·저널 로그도 넣지 않았습니다. 센서 수치와 이벤트 문구만 있습니다.

## 파일

{file_lines}

## readings — 보드·온습도 센서 (약 1분 간격)

| 열 | 단위·의미 |
| --- | --- |
| `ts_unix` | 게이트웨이가 저장한 UNIX 초 (UTC 기준 에포크) |
| `ts_kst` | 같은 시각의 ISO 8601, 아시아/서울 (`+09:00`) |
| `device_time` | 보드가 알려 준 시각. 지금까지는 모두 비어 있음 |
| `uptime_s` | 농장 보드 부팅 후 경과 초 |
| `rssi` | 보드 Wi-Fi 수신 강도 (dBm) |
| `light_raw` | CdS 조도 원시값 (ADC, 클수록 더 밝음) |
| `temp_c` | 기온 (°C, 온습도 보드) |
| `humidity_pct` | 상대 습도 (%, 온습도 보드) |
| `climate_ok` | 온습도 수신 성공 여부 (1=성공, 0=실패) |
| `soil_raw` | 토양 수분 원시값 (ADC, 작을수록 더 젖음) |
| `soil_pct` | 게이트웨이가 저장한 토양 수분 (%) |
| `water_raw` | 물통 수위 원시값 (ADC) |
| `water_low` | 수위 부족 여부 (1=최저선 아래, 0=충분) |
| `pump_today_ml` | 그날 펌프가 준 것으로 기록된 양 (mL). 시험 모드 포함 |

토양 보정치(프로젝트 기준): 젖음(wet) `soil_raw` 950, 마름(dry) 2490.
`soil_pct`는 저장 당시 게이트웨이 값 그대로이며, 초기에 보정치가 달랐을 수 있습니다.
`temp_c`/`humidity_pct`가 비어 있거나 `climate_ok`가 0이면 그 시점에는 온습도를 받지 못한 것입니다.

이 내보내기 범위: {len(readings)}행, {r0} ~ {r1}.

## events — 게이트웨이 알림 (참고)

센서 시계열은 아니지만, 급수·조명·온습도 수신·오프라인 같은 상태 변화가 적혀 있어 함께 내보냈습니다.
메시지에 주소·토큰은 없습니다.

이 내보내기 범위: {len(events)}행, {e0} ~ {e1}.

## edge_log — 화분 가장자리 흙 밝기

사진에서 읽은 화분 중앙·가장자리 밝기입니다. DB의 `readings`에는 없는 값입니다.
원래 `time` 열은 시간대 없는 로컬 시각이라, KST로 해석한 `ts_kst`를 앞에 붙였습니다.
`*_photo`는 타임랩스 파일 이름만 있고, 사진 자체는 이 폴더에 없습니다.

이 내보내기 범위: {len(edge_rows)}행, {edge_range[0]} ~ {edge_range[1]}.
"""
    (out_dir / "README.md").write_text(text, encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Export smart-farm environment history to data/env/")
    p.add_argument("--db", type=Path, help="Path to a local farm.db (read-only).")
    p.add_argument("--edge-log", type=Path, help="Path to a local edge_log.csv.")
    p.add_argument("--ssh", nargs="?", const=REMOTE_DEFAULT, help="Copy farm.db from this SSH host (default: samsung).")
    p.add_argument("--remote-dir", default=REMOTE_DIR_DEFAULT, help="Gateway working directory on the SSH host.")
    p.add_argument("--out-dir", type=Path, help="Output directory (default: <repo>/data/env).")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    out_dir = args.out_dir or (repo_root() / "data" / "env")
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    tmp = None
    source_note = "local farm.db"
    try:
        if args.ssh and not args.db:
            tmp = tempfile.TemporaryDirectory(prefix="heros-smartfarm-env-")
            tmp_path = Path(tmp.name)
            db_path, edge_copied = fetch_via_ssh(args.ssh, args.remote_dir, tmp_path)
            edge_path = args.edge_log or edge_copied
            source_note = "gateway state/farm.db (copied over SSH, read-only export)"
        elif args.db:
            db_path = args.db.expanduser().resolve()
            edge_path = args.edge_log.expanduser().resolve() if args.edge_log else None
            source_note = str(db_path)
        else:
            print("Specify --ssh or --db.", file=sys.stderr)
            return 2

        if not db_path.exists():
            print(f"Database not found: {db_path}", file=sys.stderr)
            return 1

        readings = load_readings(db_path)
        events = load_events(db_path)
        edge_rows: list[dict] = []
        edge_cols: list[str] = []
        if edge_path and Path(edge_path).exists():
            edge_rows, edge_cols = load_edge_log(Path(edge_path))

        # Remove previously generated CSVs so a rerun does not leave stale month splits.
        for old in out_dir.glob("readings*.csv"):
            old.unlink()
        for name in ("events.csv", "edge_log.csv"):
            p = out_dir / name
            if p.exists():
                p.unlink()

        files_meta: list[tuple[str, int, int, str, str]] = []
        reading_paths = write_readings(out_dir, readings)
        if len(reading_paths) == 1:
            start, end = range_of(readings)
            files_meta.append((reading_paths[0].name, len(readings), reading_paths[0].stat().st_size, start, end))
        else:
            grouped: dict[str, list[dict]] = defaultdict(list)
            for row in readings:
                grouped[month_key(row.get("ts_kst"), row.get("ts_unix"))].append(row)
            for path in reading_paths:
                month = path.stem.replace("readings-", "", 1)
                rows = grouped.get(month, [])
                start, end = range_of(rows)
                files_meta.append((path.name, len(rows), path.stat().st_size, start, end))

        if events:
            ev_path = out_dir / "events.csv"
            write_csv(ev_path, EVENTS_COLUMNS, events)
            start, end = range_of(events)
            files_meta.append((ev_path.name, len(events), ev_path.stat().st_size, start, end))

        if edge_rows:
            edge_out = out_dir / "edge_log.csv"
            write_csv(edge_out, edge_cols, edge_rows)
            times = [r.get("ts_kst") or "" for r in edge_rows]
            times = [t for t in times if t]
            start, end = (times[0], times[-1]) if times else ("", "")
            files_meta.append((edge_out.name, len(edge_rows), edge_out.stat().st_size, start, end))

        exported_at = datetime.now(KST).isoformat(timespec="seconds")
        write_readme(out_dir, exported_at, readings, events, edge_rows, files_meta, source_note)

        print(f"Exported {len(readings)} readings, {len(events)} events, {len(edge_rows)} edge_log rows")
        print(f"Wrote {out_dir}")
        for name, count, size, start, end in files_meta:
            extra = f", {start} ~ {end}" if start and end else ""
            print(f"  {name}: {count} rows, {format_size(size)}{extra}")
        return 0
    finally:
        if tmp is not None:
            tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
