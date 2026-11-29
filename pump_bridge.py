#!/usr/bin/env python3
"""펌프 시험 페이지 서버 (Hero's SmartFarm).

ESP32 시리얼 포트를 열고 pump-test.html 과 이어 준다. 이 컴퓨터에서만 열린다.

    python3 pump_bridge.py
    -> 브라우저에서 http://localhost:8765

표준 라이브러리만 쓴다. 포트는 페이지에서 '보드 연결'을 누를 때 열고,
'연결 끊기'를 누르거나 서버를 끄면 놓는다.
"""

import argparse
import errno
import fcntl
import json
import os
import re
import secrets
import select
import signal
import struct
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "pump-test.html")

TIOCMBIS = getattr(termios, "TIOCMBIS", 0x8004746C)
TIOCMBIC = getattr(termios, "TIOCMBIC", 0x8004746B)
TIOCEXCL = getattr(termios, "TIOCEXCL", 0x2000740D)
DTR, RTS = 0x002, 0x004

# 시험 스케치가 받는 명령만 보낸다.
COMMAND_RE = re.compile(r"^(?:[hrmldscwax]|[dpt] \d{1,5}|f \d{1,4}|e \d{1,2}|k [dw])$")
KEEP_LINES = 2000
WATCHDOG_SECONDS = 8


class NotConnected(Exception):
    pass


class Board:
    """시리얼 포트 하나를 열고 줄 단위로 읽는다."""

    def __init__(self, path):
        self.path = path
        self.fd = None
        self.io_lock = threading.Lock()
        self.cond = threading.Condition()
        self.lines = []
        self.seq = 0
        self.partial = b""
        self.error = ""
        self.stop_event = threading.Event()
        self.reader = None
        self.busy = False
        self.polls = 0
        self.last_poll = time.monotonic()

    def connected(self):
        return self.fd is not None

    # ----- 열기, 닫기 -----
    def open(self):
        with self.io_lock:
            if self.fd is not None:
                return
            fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            try:
                fcntl.ioctl(fd, TIOCEXCL)
                attr = termios.tcgetattr(fd)
                attr[0] = 0
                attr[1] = 0
                attr[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
                attr[3] = 0
                attr[4] = attr[5] = termios.B115200
                termios.tcsetattr(fd, termios.TCSANOW, attr)
                # DTR, RTS를 모두 내려 EN과 IO0가 HIGH인 일반 실행 상태로 둔다.
                fcntl.ioctl(fd, TIOCMBIC, struct.pack("I", DTR | RTS))
                termios.tcflush(fd, termios.TCIOFLUSH)
            except Exception:
                os.close(fd)
                raise
            self.fd = fd
            self.error = ""
            self.partial = b""
            self.busy = False
            self.stop_event = threading.Event()
            self.reader = threading.Thread(
                target=self._read_loop, args=(fd, self.stop_event), daemon=True
            )
            self.reader.start()
        self._note("포트를 열었어요: " + self.path)

    def close(self, note="포트를 닫았어요"):
        if self.busy:
            self.stop_pump()
        with self.io_lock:
            fd, self.fd = self.fd, None
            self.stop_event.set()
            reader = self.reader
            self.busy = False
        if fd is None:
            return
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1.0)
        try:
            os.close(fd)
        except OSError:
            pass
        self._note(note)

    def _lost(self, fd, message):
        with self.io_lock:
            if self.fd != fd:
                return
            self.fd = None
            self.stop_event.set()
            self.busy = False
            self.error = message
        try:
            os.close(fd)
        except OSError:
            pass
        self._note(message)

    # ----- 읽기 -----
    def _read_loop(self, fd, stop_event):
        while not stop_event.is_set():
            try:
                ready, _, _ = select.select([fd], [], [], 0.2)
                if not ready:
                    continue
                chunk = os.read(fd, 4096)
            except BlockingIOError:
                continue
            except OSError as exc:
                if not stop_event.is_set():
                    self._lost(fd, "보드 연결이 끊겼어요 ({})".format(exc.strerror or exc))
                return
            if not chunk:
                if not stop_event.is_set():
                    self._lost(fd, "보드 연결이 끊겼어요")
                return
            self._feed(chunk)

    def _feed(self, chunk):
        data = self.partial + chunk
        parts = data.split(b"\n")
        self.partial = parts.pop()
        if len(self.partial) > 4096:
            parts.append(self.partial)
            self.partial = b""
        for raw in parts:
            text = raw.decode("utf-8", "replace").rstrip("\r")
            self._track(text)
            self._append(text, "rx")

    def _track(self, text):
        """펌프가 돌고 있는지 출력으로 짐작한다 (워치독용)."""
        if text.startswith("펌프 ") and "ms, 속도" in text:
            self.busy = True
        elif text.startswith("호스가 빈 상태에서 시작합니다"):
            self.busy = True
        elif text in ("완료", "정지") or text.startswith(("완료. ", "정지. ")):
            self.busy = False
        elif "스마트팜 시험 스케치" in text:
            self.busy = False

    def _append(self, text, kind):
        with self.cond:
            self.seq += 1
            self.lines.append(
                {"seq": self.seq, "text": text, "kind": kind, "t": int(time.monotonic() * 1000)}
            )
            if len(self.lines) > KEEP_LINES:
                del self.lines[: len(self.lines) - KEEP_LINES]
            self.cond.notify_all()

    def _note(self, text):
        self._append(text, "sys")

    def read_since(self, since, wait):
        deadline = time.monotonic() + wait
        with self.cond:
            self.polls += 1
            try:
                first = since < 0
                restarted = since > self.seq
                if first or restarted:
                    since = max(0, self.seq - 30)
                while not first and self.seq <= since:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self.cond.wait(left)
                lines = [line for line in self.lines if line["seq"] > since]
                return {"seq": self.seq, "lines": lines, "restarted": restarted}
            finally:
                self.polls -= 1
                self.last_poll = time.monotonic()

    # ----- 쓰기 -----
    def write_command(self, cmd):
        with self.io_lock:
            if self.fd is None:
                raise NotConnected("보드가 연결돼 있지 않아요")
            os.write(self.fd, (cmd + "\n").encode("ascii"))

    def stop_pump(self, reason=None):
        for _ in range(3):
            try:
                self.write_command("s")
            except (NotConnected, OSError):
                break
            time.sleep(0.04)
        if reason:
            self._note(reason)

    def reset(self):
        with self.io_lock:
            if self.fd is None:
                raise NotConnected("보드가 연결돼 있지 않아요")
            fcntl.ioctl(self.fd, TIOCMBIC, struct.pack("I", DTR))
            fcntl.ioctl(self.fd, TIOCMBIS, struct.pack("I", RTS))  # EN LOW
        time.sleep(0.12)
        with self.io_lock:
            if self.fd is not None:
                fcntl.ioctl(self.fd, TIOCMBIC, struct.pack("I", RTS))  # 일반 부팅
        self.busy = False

    def watchdog(self):
        """페이지가 사라졌는데 펌프가 돌고 있으면 멈춘다."""
        while True:
            time.sleep(1)
            with self.cond:
                idle = self.polls == 0 and time.monotonic() - self.last_poll > WATCHDOG_SECONDS
            if idle and self.busy and self.fd is not None:
                self.busy = False
                self.stop_pump("페이지가 응답하지 않아 펌프 멈춤을 보냈어요")


class Handler(BaseHTTPRequestHandler):
    server_version = "PumpBridge/1"

    def log_message(self, fmt, *args):
        pass

    def _host_ok(self):
        return (self.headers.get("Host") or "").lower() in self.server.allowed_hosts

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorized(self):
        if not self._host_ok():
            self._json(403, {"ok": False, "error": "허용되지 않은 주소예요"})
            return False
        if self.headers.get("X-Pump-Token") != self.server.token:
            self._json(403, {"ok": False, "error": "서버가 다시 시작됐어요. 페이지를 새로고침하세요."})
            return False
        return True

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/pump-test.html"):
            if not self._host_ok():
                self.send_error(403)
                return
            try:
                with open(PAGE, "rb") as f:
                    html = f.read()
            except OSError:
                self.send_error(404, "pump-test.html not found")
                return
            html = html.replace(b"__PUMP_TOKEN__", self.server.token.encode("ascii"))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return
        if url.path == "/lines":
            if not self._authorized():
                return
            query = parse_qs(url.query)
            try:
                since = int(query.get("since", ["-1"])[0])
            except ValueError:
                since = -1
            try:
                wait = max(0.0, min(15.0, float(query.get("wait", ["10"])[0])))
            except ValueError:
                wait = 10.0
            board = self.server.board
            result = board.read_since(since, wait)
            result.update(ok=True, connected=board.connected(), error=board.error, port=board.path)
            self._json(200, result)
            return
        self.send_error(404)

    def do_POST(self):
        url = urlparse(self.path)
        if not self._authorized():
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1024:
            self._json(413, {"ok": False, "error": "요청이 너무 커요"})
            return
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        board = self.server.board
        try:
            if url.path == "/connect":
                board.open()
            elif url.path == "/disconnect":
                board.close()
            elif url.path == "/reset":
                board.reset()
            elif url.path == "/stop":
                board.stop_pump()
            elif url.path == "/send":
                cmd = str(body.get("text", "")).strip()
                if not COMMAND_RE.match(cmd):
                    self._json(400, {"ok": False, "error": "보낼 수 없는 명령이에요: " + cmd[:20]})
                    return
                board.write_command(cmd)
            else:
                self._json(404, {"ok": False, "error": "없는 주소예요"})
                return
        except NotConnected as exc:
            self._json(409, {"ok": False, "error": str(exc)})
            return
        except FileNotFoundError:
            self._json(409, {"ok": False, "error": "보드를 찾을 수 없어요. USB 연결을 확인하세요."})
            return
        except OSError as exc:
            if exc.errno == errno.EBUSY:
                message = "다른 프로그램이 포트를 쓰고 있어요. 시리얼 모니터나 업로드를 닫으세요."
            else:
                message = "포트 오류: " + (exc.strerror or str(exc))
            self._json(409, {"ok": False, "error": message})
            return
        self._json(200, {"ok": True, "connected": board.connected()})


def main():
    parser = argparse.ArgumentParser(description="펌프 시험 페이지 서버")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--serial", default="/dev/cu.usbserial-0001")
    args = parser.parse_args()

    board = Board(args.serial)
    threading.Thread(target=board.watchdog, daemon=True).start()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    server.board = board
    server.token = secrets.token_urlsafe(18)
    server.allowed_hosts = {"localhost:%d" % args.port, "127.0.0.1:%d" % args.port}

    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    print("펌프 시험 페이지: http://localhost:%d" % args.port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        board.close("서버를 끄며 포트를 닫았어요")
        server.server_close()


if __name__ == "__main__":
    main()
