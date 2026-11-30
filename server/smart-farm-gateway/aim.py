"""카메라 조준: 옮긴 카메라의 지금 사진을 보여 주고, 화분 흙 영역을 찾거나 직접 지정해 저장한다.

화면은 aim.html (/aim). 영역을 저장하면 그 카메라의 감지기들이 새 영역으로 기준 사진을 다시 찍는다.
"""

import json
import os
import subprocess
import threading

from sprout import validate_roi


def locate_runner(python, script, extra_env=None, timeout=90):
    """sprout_check.py --locate 를 실행한다. 돌려주는 값: {"ok", "found", "sharpness", "bright"} 또는 {"ok": False, "error"}.
    find=False면 화분을 찾지 않고 밝기와 선명도만 잰다 (빠르다)."""
    def run(frame, find=True):
        env = dict(extra_env() if callable(extra_env) else (extra_env or {}))
        if not find:
            env["FARM_NO_LOCATE"] = "1"
        failed = {"ok": False, "error": "사진 분석 프로그램이 결과를 내지 않았어요"}
        try:
            done = subprocess.run([python, script, "--locate", str(frame)], capture_output=True, text=True,
                                  timeout=timeout, env=dict(os.environ, **env))
            result = json.loads([line for line in done.stdout.splitlines() if line.strip()][-1])
        except (subprocess.TimeoutExpired, OSError, IndexError, ValueError):
            return failed
        return result if isinstance(result, dict) and isinstance(result.get("ok"), bool) else failed
    return run


class Camera:
    def __init__(self, key, title, watchers, preview, measure, auto, wake=None):
        """watchers: 이 카메라 사진을 보는 감지기들 (첫째가 대표). preview(path): 지금 사진을 path에 저장하고 성공 여부를 돌려준다.
        measure(path, find): 사진의 밝기·선명도 (find면 화분 찾기도). auto: 화분을 스스로 찾는 카메라인지. wake: 저장 뒤 바로 확인하게 깨우는 Event."""
        self.key, self.title, self.watchers = key, title, watchers
        self.preview, self.measure, self.auto, self.wake = preview, measure, auto, wake


class Aim:
    def __init__(self, directory, cameras):
        self.directory = directory
        self.cameras = {camera.key: camera for camera in cameras}
        self.lock = threading.Lock()          # 미리보기와 분석은 한 번에 하나만 (서버 부담을 줄인다)

    def camera(self, key):
        if not isinstance(key, str) or key not in self.cameras:     # 목록이나 빈 값이 들어와도 400으로 답한다
            raise ValueError("없는 카메라예요")
        return self.cameras[key]

    def path(self, key):
        return self.directory / "{}.jpg".format(key)

    def status(self, key):
        camera = self.camera(key)
        state = camera.watchers[0].status()
        return {"camera": key, "title": camera.title, "auto": camera.auto,
                "roi": camera.watchers[0].roi(), "roi_source": state.get("roi_source") or "default",
                "needs_roi": bool(state.get("needs_roi")), "moved": state.get("moved", 0),
                "has_baseline": bool(state.get("has_baseline")), "baseline_at": state.get("baseline_at"),
                "detected_at": state.get("detected_at"), "last": state.get("last")}

    def frame(self, key):
        """지금 사진을 새로 받아 JPEG 바이트로 돌려준다. 받지 못하면 None."""
        camera = self.camera(key)
        with self.lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.path(key)
            if not camera.preview(path):
                return None
            return path.read_bytes()

    def measure(self, key, find=False):
        """방금 보여 준 사진의 밝기·선명도. find면 화분 영역도 찾는다 (스스로 찾는 카메라만)."""
        camera = self.camera(key)
        with self.lock:
            if not self.path(key).is_file():
                return {"ok": False, "error": "먼저 사진을 받아 주세요"}
            return camera.measure(self.path(key), bool(find and camera.auto))

    def save(self, body):
        if not isinstance(body, dict):
            raise ValueError("형식이 잘못됐어요")
        camera = self.camera(body.get("camera"))
        roi = validate_roi(body.get("roi"))
        for watcher in camera.watchers:
            watcher.set_roi(roi, "manual")
        if camera.wake:
            camera.wake.set()
        return self.status(camera.key)
