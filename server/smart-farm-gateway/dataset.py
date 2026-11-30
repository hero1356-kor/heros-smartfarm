"""학습용 사진 수집. 감지와 알림에는 관여하지 않는다. 저장 위치는 state/dataset/ (git 제외).

- index.jsonl: 한 장에 한 줄 (파일, 시각, 카메라, 종류, 화분 영역, 센서값, 후보 위치). 고치지 않고 덧붙이기만 한다
- 종류
    full   타임랩스 원본. 복사하지 않고 timelapse*/ 의 파일 경로만 적는다
    stack  웹캠 여러 장을 합친 사진 (감지에 넣는 것과 같은 방식)
    cand   색 비교가 후보를 본 사진 (blobs에 위치). 싹이 아닌 것(손, 물방울)도 학습에 쓴다
- 복사해 두는 파일 이름: <카메라>/<YYYY-MM-DD>/<YYYYMMDD-HHMMSS>_<카메라>_<종류>_<번호>.jpg
- 파일 경로는 게이트웨이 폴더 기준 상대 경로다
- 라벨은 따로 labels.csv (file,label)에 적는다. index.jsonl은 고치지 않는다
"""

import json
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
DAILY_CAP = 300        # 카메라·종류마다 하루에 복사하는 최대 장수 (오탐이 이어져도 디스크가 차지 않게)


class Dataset:
    def __init__(self, directory, root, now=None, daily_cap=DAILY_CAP):
        self.directory = Path(directory)
        self.root = Path(root)
        self.index = self.directory / "index.jsonl"
        self.now = now or (lambda: datetime.now(KST))
        self.daily_cap = daily_cap
        self.lock = threading.Lock()

    def _relative(self, path):
        try:
            return Path(path).resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return Path(path).as_posix()

    def _append(self, when, camera, kind, path, meta):
        line = {"file": self._relative(path), "time": when.strftime("%Y-%m-%d %H:%M:%S"), "camera": camera, "kind": kind}
        line.update({key: value for key, value in (meta or {}).items() if key not in line})
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.index.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        return line["file"]

    def reference(self, camera, kind, path, meta=None):
        """이미 저장된 사진(타임랩스)을 복사하지 않고 목록에만 적는다."""
        with self.lock:
            return self._append(self.now(), camera, kind, path, meta)

    def save(self, camera, kind, source, meta=None):
        """source 사진을 날짜 폴더에 복사하고 목록에 적는다. 하루 한도를 넘으면 저장하지 않고 None."""
        with self.lock:
            when = self.now()
            folder = self.directory / camera / when.strftime("%Y-%m-%d")
            if len(list(folder.glob("*_{}_{}_*.jpg".format(camera, kind)))) >= self.daily_cap:
                return None
            folder.mkdir(parents=True, exist_ok=True)
            stamp = when.strftime("%Y%m%d-%H%M%S")
            number = 1
            while True:
                target = folder / "{}_{}_{}_{:02d}.jpg".format(stamp, camera, kind, number)
                if not target.exists():
                    break
                number += 1
            shutil.copyfile(source, target)
            return self._append(when, camera, kind, target, meta)
