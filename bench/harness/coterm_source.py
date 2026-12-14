# -*- coding: utf-8 -*-
"""
회사 PC 용 로그 소스: 장비 콘솔을 CoTerm 이 쥐고 있을 때 쓴다.

회사 PC 에서는 CoTerm 이 장비 UART 포트와 PDU 릴레이를 이미 열고 있다(사람이 직접 시험할 때도
같은 CoTerm 창을 쓴다). 그래서 하네스는 포트를 열지 않고 CoTerm 의 로컬 HTTP(MCP) 로만 다룬다.

  읽기: CoTerm 이 그 콘솔에 대해 쓰고 있는 로그 파일(console_list 의 log_path)을 tail 한다.
        로그가 꺼져 있으면 console_log on 으로 켜고, 끝날 때 끈다(켜져 있던 로그는 건드리지 않는다).
        CoTerm 로그 한 줄은 "[MM-DD HH:MM:SS.mmm] 본문" 형식이다.
  쓰기: console_send(port, text, newline=false). CoTerm 화면에는 "Claude 가 보냄"으로 표시된다.

DaemonLogSource(랙의 상시 로그 수집기용)와 같은 인터페이스(write / divert / next_cmd_line /
next_line / drain / now / artifact / stop)를 제공하므로 UartDut 쪽은 손대지 않는다.

이 소스는 사람이 같은 콘솔에 타이핑하는 것을 막지 못한다. 검증 중에는 그 장비 창에 입력하지 않는다.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .logsource import BOOT_MARK_RE, KmsgSplicer, LogLine, LogSource, format_line

COTERM_LINE_RE = re.compile(r"^\[(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\.(\d{3})\] ?(.*)$")


class CotermUnavailable(Exception):
    """CoTerm 에 닿지 않거나, 그 콘솔이 CoTerm 에 열려 있지 않음."""


class CotermClient:
    """CoTerm 로컬 MCP 엔드포인트(JSON-RPC tools/call)."""

    def __init__(self, url: str, timeout_s: float = 10.0):
        self.url = url
        self.timeout_s = timeout_s
        self._ids = 0
        self._lock = threading.Lock()

    def call(self, name: str, arguments: dict | None = None) -> str:
        with self._lock:
            self._ids += 1
            body = {"jsonrpc": "2.0", "id": self._ids, "method": "tools/call",
                    "params": {"name": name, "arguments": arguments or {}}}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Accept": "application/json, text/event-stream"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                data = json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
            raise CotermUnavailable(f"CoTerm 응답 없음 ({self.url}): {e}") from e
        if "error" in data:
            raise CotermUnavailable(f"CoTerm 오류 ({name}): {data['error']}")
        res = data.get("result") or {}
        if res.get("isError"):
            raise CotermUnavailable(f"CoTerm 오류 ({name}): {res.get('content')}")
        parts = res.get("content") or []
        return "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))

    def consoles(self) -> list[dict]:
        try:
            return json.loads(self.call("console_list") or "[]")
        except ValueError as e:
            raise CotermUnavailable(f"console_list 응답을 읽지 못함: {e}") from e


class CotermLogSource(LogSource):
    """CoTerm 이 쥐고 있는 콘솔을 쓰는 로그 소스."""

    def __init__(self, url: str, port: str, run_dir: Path | None = None, poll_interval: float = 0.2):
        self.client = CotermClient(url)
        self.port = port
        self.run_dir = Path(run_dir) if run_dir else None
        self.poll_interval = poll_interval
        self._run_fh = None
        self._path: Path | None = None
        self._pos = 0
        self._started_logging = False
        self._verdict_q: queue.Queue[LogLine] = queue.Queue()
        self._cmd_q: queue.Queue[LogLine] = queue.Queue()
        self._divert = threading.Event()
        self.divert_log: list = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._splicer = KmsgSplicer()
        self._boot_t = time.monotonic()

    @property
    def artifact(self) -> Path | None:
        return self._path

    # ---------- 연결 ----------

    def _console(self) -> dict | None:
        for c in self.client.consoles():
            if str(c.get("port", "")).upper() == self.port.upper():
                return c
        return None

    def start(self) -> None:
        c = self._console()
        if c is None:
            raise CotermUnavailable(f"{self.port} 이 CoTerm({self.client.url})에 열려 있지 않습니다. "
                                    "CoTerm 에서 그 콘솔 탭을 여세요.")
        if not c.get("connected"):
            raise CotermUnavailable(f"{self.port} 이 CoTerm 에서 연결 끊김 상태입니다.")
        # log_path 는 로그를 끈 뒤에도 마지막 파일을 가리킨다. 켜져 있는지는 logging 으로 본다.
        if not c.get("logging"):
            self.client.call("console_log", {"port": self.port, "on": True})
            self._started_logging = True
            c = self._console() or {}
            if not c.get("logging"):
                raise CotermUnavailable(f"{self.port} 의 CoTerm 로그를 켜지 못했습니다.")
        path = c.get("log_path")
        if not path:
            raise CotermUnavailable(f"{self.port} 의 CoTerm 로그 파일 경로를 얻지 못했습니다.")
        self._path = Path(path)
        deadline = time.monotonic() + 5
        while not self._path.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        self._pos = self._path.stat().st_size if self._path.exists() else 0   # 시작 시점 이후만 본다
        if self.run_dir is not None:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            self._run_fh = (self.run_dir / "uart.log").open("a", encoding="utf-8", errors="replace", newline="\n")
        self._thread = threading.Thread(target=self._tail_loop, daemon=True, name="coterm-tail")
        self._thread.start()

    # 줄바꿈 없이 끝난 조각(로그인 프롬프트 "login: ", "Password: " 등)을 이만큼 새 데이터가 없으면 한 줄로 내보낸다.
    # 안 그러면 프롬프트가 다음 줄바꿈이 올 때까지 안 보여서, 하네스가 상태를 떠보려고 보낸 빈 줄이
    # 빈 비밀번호로 들어가 "Login incorrect" 가 난다(2026-12-11 회사 PC trx3208 실측).
    PARTIAL_FLUSH_S = 0.4

    def _tail_loop(self) -> None:
        buf = b""
        last_growth = time.monotonic()
        while not self._stop.is_set():
            try:
                size = self._path.stat().st_size
            except OSError:
                time.sleep(self.poll_interval)
                continue
            if size < self._pos:
                self._pos = 0
            if size == self._pos and buf.strip() and time.monotonic() - last_growth >= self.PARTIAL_FLUSH_S:
                self._emit(buf.decode("utf-8", errors="replace").rstrip("\r"))
                buf = b""
            if size > self._pos:
                last_growth = time.monotonic()
                with self._path.open("rb") as f:
                    f.seek(self._pos)
                    chunk = f.read(size - self._pos)
                    self._pos = f.tell()
                buf += chunk
                # \n 만 줄바꿈으로 인정한다(프롬프트를 다시 그리는 단독 \r 로 줄이 쪼개지지 않게).
                *lines, buf = buf.split(b"\n")
                for raw in lines:
                    self._emit(raw.decode("utf-8", errors="replace").rstrip("\r"))
                for text in self._splicer.flush():
                    self._route(LogLine(time.monotonic(), text, text))
            time.sleep(self.poll_interval)

    def _emit(self, rec: str) -> None:
        m = COTERM_LINE_RE.match(rec)
        body = m.group(7) if m else rec
        # CoTerm 은 한 줄 안에 단독 \r 로 덮어쓴 내용을 남길 수 있다. 마지막 조각만 본문으로 쓴다.
        if "\r" in body:
            body = body.split("\r")[-1]
        if BOOT_MARK_RE.search(body):
            self._boot_t = time.monotonic()
        if self._run_fh is not None:
            # 실행 폴더의 uart.log 는 랙 하네스와 같은 형식(시각 | 경과 | 출처 | 본문)으로 남긴다.
            # 그래야 evid.py, loglines.py 같은 랙 도구와 검증2 가 그대로 읽는다.
            self._run_fh.write(format_line(time.time(), time.monotonic() - self._boot_t, body) + "\n")
            self._run_fh.flush()
        for piece in self._splicer.feed(body):
            self._route(LogLine(time.monotonic(), piece, rec))

    def _route(self, line: LogLine) -> None:
        if self._divert.is_set():
            self._cmd_q.put(line)
            self.divert_log.append(line)
        else:
            self._verdict_q.put(line)

    # ---------- DaemonLogSource 와 같은 인터페이스 ----------

    # 장비 수신 버퍼가 넘쳐 글자가 빠지는 것을 막으려고 나눠 보낸다(랙 수집기의 TX_CHUNK·TX_GAP_S 와 같은 취지).
    # 짧은 입력(로그인 계정·비밀번호 등)은 한 글자씩 천천히 보낸다.
    SHORT_LEN = 32
    SHORT_GAP_S = 0.08
    CHUNK = 8                 # 16자·20ms 는 3번 중 1번 놓침, 8자·30ms 는 놓친 적 없음(2026-12-11 crx3212)
    CHUNK_GAP_S = 0.03

    def write(self, data: str) -> None:
        if len(data) <= self.SHORT_LEN:
            size, gap = 1, self.SHORT_GAP_S
        else:
            size, gap = self.CHUNK, self.CHUNK_GAP_S
        for i in range(0, len(data), size):
            self.client.call("console_send", {"port": self.port, "text": data[i:i + size], "newline": False})
            if i + size < len(data):
                time.sleep(gap)

    def divert(self, on: bool) -> None:
        if on:
            while not self._cmd_q.empty():
                self._cmd_q.get_nowait()
            self.divert_log = []
            self._divert.set()
        else:
            self._divert.clear()

    def next_cmd_line(self, timeout: float) -> LogLine | None:
        try:
            return self._cmd_q.get(timeout=timeout)
        except queue.Empty:
            return None

    def next_line(self, timeout: float) -> LogLine | None:
        try:
            return self._verdict_q.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> int:
        n = 0
        while not self._verdict_q.empty():
            self._verdict_q.get_nowait()
            n += 1
        return n

    def now(self) -> float:
        return time.monotonic()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        if self._started_logging:
            try:
                self.client.call("console_log", {"port": self.port, "on": False})
            except CotermUnavailable:
                pass
        if self._run_fh:
            try:
                self._run_fh.close()
            except OSError:
                pass


def coterm_login(client: "CotermClient", port: str, user: str, password: str) -> None:
    """회사 PC 장비 로그인: 엔터 → 1초 → 계정 → 1초 → 비밀번호 → 셸인지 확인.

    하네스의 ensure_login 은 로그가 쏟아질 때 프롬프트를 놓치면 상태를 떠보려고 빈 줄을 보내서
    계정·비밀번호 자리가 엇갈렸다(2026-12-11 회사 PC trx3208). 사용자가 정한 순서 그대로 보낸다.
    이미 셸이면 계정·비밀번호는 셸 명령으로 들어가 무해하게 실패하고, 마지막 확인은 통과한다.
    """
    import random

    def send(text):
        client.call("console_send", {"port": port, "text": text, "newline": False})

    # 먼저 셸인지 본다(이미 셸이면 계정·비밀번호를 명령으로 치지 않는다. 비밀번호가 로그에 남는 걸 막는다).
    # 로그인 프롬프트였다면 이 확인 글자가 계정 자리에 들어가 Password: 가 걸리므로, 아래에서 빈 엔터 + 6초로
    # 털어 내고(빈 비밀번호 → Login incorrect → 새 login:) 엔터 → 1초 → 계정 → 1초 → 비밀번호 순서로 넣는다(2026-12-14 ix3000).
    def probe():
        tag = str(random.randint(100000, 999999))
        send(f"echo LG_{tag}_OK\r")
        time.sleep(2.0)
        out = client.call("console_read", {"port": port, "seconds": 5})
        return f"LG_{tag}_OK" in out.replace(f"echo LG_{tag}_OK", "")

    if probe():
        return
    for _ in range(3):
        send("\r")
        time.sleep(6.0)
        send("\r")
        time.sleep(1.0)
        send(user + "\r")
        time.sleep(1.0)
        send(password + "\r")
        time.sleep(3.0)
        if probe():
            return
    raise CotermUnavailable(f"{port} 로그인 확인 실패. 계정·비밀번호와 콘솔 상태를 확인하세요.")
