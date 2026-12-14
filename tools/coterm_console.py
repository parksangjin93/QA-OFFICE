# -*- coding: utf-8 -*-
"""회사 PC 용 콘솔: 랙 x205.Console 과 같은 메서드(open/close/send/read_new/text/wait_for/login/sh)를
CoTerm 로컬 HTTP 로 구현한다. fwswap 같은 랙 도구가 상시 로그 수집기 대신 이걸 쓴다.

  읽기: CoTerm 이 쓰는 그 콘솔의 로그 파일("[MM-DD HH:MM:SS.mmm] 본문")을 따라 읽는다.
        로그가 꺼져 있으면 켜고, close 때 끈다.
  쓰기: console_send. 장비 수신 버퍼가 넘치지 않게 나눠서 천천히 보낸다.
  로그인: 엔터 → 1초 → 계정 → 1초 → 비밀번호 → echo 확인 (2026-12-11 사용자가 정한 순서)
비밀번호는 출력하지 않는다.
"""
import json
import random
import re
import sys
import time
import urllib.request
from pathlib import Path

import yaml

BENCH = Path(__file__).resolve().parent.parent / "bench"
COTERM_LINE_RE = re.compile(r"^\[\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}\] ?")


def say(*a):
    print(f"[{time.strftime('%H:%M:%S')}]", *a, flush=True)


def dut_entry(name: str) -> dict:
    conf = yaml.safe_load((BENCH / "config" / "duts.yaml").read_text(encoding="utf-8"))
    hit = [d for d in conf["duts"] if d["name"] == name]
    if not hit:
        raise SystemExit(f"duts.yaml 에 {name} 없음")
    return {**(conf.get("defaults") or {}), **hit[0]}


def dut_password(name: str) -> str:
    sys.path.insert(0, str(BENCH))
    from harness.secrets import dut_password as f   # noqa: E402
    return f(name)


class CotermConsole:
    def __init__(self, name: str):
        d = dut_entry(name)
        self.name = name
        self.url = d["coterm_url"]
        self.port = d["serial_port"]
        self.user = str(d.get("login_user") or "root")
        self.pw = dut_password(name)
        if not self.pw:
            raise SystemExit("비밀번호가 비어 있음 (bench/config/secrets.yaml)")
        self.path: Path | None = None
        self.pos = 0
        self._started = False
        self._marker_n = 0
        self._partial = b""

    # ---- CoTerm 호출 ----
    def _call(self, name, args=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": args or {}}}).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
        res = data.get("result") or {}
        if "error" in data or res.get("isError"):
            raise SystemExit(f"CoTerm 오류 {name}: {data.get('error') or res.get('content')}")
        return "".join(p.get("text", "") for p in res.get("content") or [])

    def _console(self):
        for c in json.loads(self._call("console_list") or "[]"):
            if str(c.get("port", "")).upper() == self.port.upper():
                return c
        return None

    # ---- x205.Console 과 같은 메서드 ----
    def open(self):
        c = self._console()
        if not c or not c.get("connected"):
            raise SystemExit(f"{self.port} 이 CoTerm 에 열려 있지 않음")
        if not c.get("logging"):
            self._call("console_log", {"port": self.port, "on": True})
            self._started = True
            c = self._console() or {}
        self.path = Path(c["log_path"])
        for _ in range(25):
            if self.path.exists():
                break
            time.sleep(0.2)
        self.pos = self.path.stat().st_size if self.path.exists() else 0
        say(f"콘솔 접속 {self.name} {self.port}, 로그 {self.path}")

    def close(self):
        if self._started:
            try:
                self._call("console_log", {"port": self.port, "on": False})
            except Exception:                    # noqa: BLE001
                pass
            self._started = False

    def _send_raw(self, text: str):
        size, gap = (1, 0.05) if len(text) <= 32 else (8, 0.03)   # 16자·20ms 는 3번 중 1번 응답을 놓쳤다(2026-12-11 crx3212)
        for i in range(0, len(text), size):
            self._call("console_send", {"port": self.port, "text": text[i:i + size], "newline": False})
            time.sleep(gap)

    def send(self, line: str):
        self._send_raw(line + "\r")
        time.sleep(0.3)

    def read_new(self) -> list[str]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self.pos:
            self.pos = 0
        if size == self.pos:
            return []
        with self.path.open("rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.pos += cut + 1
        return [x.rstrip("\r") for x in data[:cut].decode("utf-8", "replace").split("\n")]

    @staticmethod
    def text(line: str) -> str:
        t = COTERM_LINE_RE.sub("", line or "").strip()
        if "\r" in t:
            t = t.split("\r")[-1]
        return re.sub(r"\x1b\[[0-9;]*m|\[[0-9;]*m", "", t)

    def wait_for(self, regex, timeout, collect=None, stop_on=None):
        end = time.time() + timeout
        while time.time() < end:
            for ln in self.read_new():
                if collect is not None:
                    collect.append(ln)
                t = self.text(ln)
                if stop_on is not None and stop_on.search(t):
                    return ("stop", ln)
                if regex.search(t):
                    return ("ok", ln)
            time.sleep(0.3)
        return ("timeout", None)

    def _logged_in(self) -> bool:
        out = self.sh("echo LOGIN_CHECK", 8, quiet=True)
        return out is not None and "LOGIN_CHECK" in "\n".join(out)

    def login(self, timeout=90):
        """빈 엔터로 자리 정리(6초) → 엔터 → 1초 → 계정 → 1초 → 비밀번호 → 3초 → 확인.

        확인용 echo 를 로그인 전에 먼저 보내지 않는다. 로그인 프롬프트에서 보내면 그 글자가 계정 자리에 들어가고
        Password: 가 걸린 채로 남아서, 뒤에 보내는 계정·비밀번호가 한 칸씩 밀린다(2026-12-14 ix3000).
        처음과 실패 뒤에 빈 엔터를 보내고 6초 쉬어서, 걸려 있는 Password: 를 "Login incorrect" 로 털어 낸다.
        이미 셸이면 계정·비밀번호는 없는 명령으로 무해하게 실패하고 마지막 확인은 통과한다.
        """
        end = time.time() + timeout
        while time.time() < end:
            self._send_raw("\r")
            time.sleep(6.0)
            self._send_raw("\r")
            time.sleep(1.0)
            self._send_raw(self.user + "\r")
            time.sleep(1.0)
            self._send_raw(self.pw + "\r")
            time.sleep(3.0)
            if self._logged_in():
                return True
        return False

    def sh(self, cmd: str, timeout=30, quiet=False):
        self._marker_n += 1
        tag = f"{random.randint(1000, 9999)}{self._marker_n:03d}"
        a, b = f"XS{tag}", f"XE{tag}"
        self.read_new()
        self.send(f"echo {a}; {cmd}; echo {b}")
        buf = []
        end_re = re.compile(rf"^{b}\s*$")
        r, _ = self.wait_for(end_re, timeout, collect=buf)
        if r != "ok":
            if not quiet:
                say(f"셸 명령 응답 없음: {cmd[:60]}")
            return None
        texts = [self.text(x) for x in buf]
        start = None
        for i, t in enumerate(texts):
            if re.match(rf"^{a}\s*$", t):
                start = i
        if start is None:
            return None
        out = []
        for t in texts[start + 1:]:
            if end_re.match(t):
                break
            out.append(t)
        return out


if __name__ == "__main__":
    # 읽기만 하는 점검: python coterm_console.py trx3208
    con = CotermConsole(sys.argv[1] if len(sys.argv) > 1 else "trx3208")
    con.open()
    try:
        say("로그인:", con.login())
        for cmd in ("cat /version", "ip -4 addr 2>/dev/null | grep inet || ifconfig | grep 'inet '",
                    "ip route 2>/dev/null || route -n", "df -m /mnt/mmc0 | tail -1",
                    "which wget curl tftp 2>&1"):
            say(cmd)
            for t in con.sh(cmd, 20) or ["(응답 없음)"]:
                say("   ", t)
    finally:
        con.close()
