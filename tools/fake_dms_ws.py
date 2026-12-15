# -*- coding: utf-8 -*-
r"""DMS WebSocket 가짜 서버 (시험용). 표준 라이브러리만 쓴다.

장비가 붙으면 핸드셰이크를 하고, 받은 프레임을 전부 기록한다. API 메시지(CBOR)는 해석하지 않고 길이만 적는다.
PC 의 127.0.0.1 에서만 듣는다. 장비는 `adb reverse tcp:<포트> tcp:<포트>` 로 USB 를 거쳐 붙는다.

    python fake_dms_ws.py --port 18080 --log <폴더>\ws_events.jsonl [옵션]

옵션
    --ver 7.1          101 응답의 X-Dms Ver 값. "none" 이면 X-Dms 헤더를 안 보낸다
    --ping-every 10    접속 뒤 N초마다 서버가 Ping 을 보낸다 (0 = 안 보냄)
    --ping-payload 4   Ping 페이로드 바이트 수 (0~125)
    --redirect URL     첫 핸드셰이크에 302 Location: URL 로 답한다 (--redirect-count 번까지)
    --status 503       핸드셰이크에 101 대신 이 상태로 답한다
    --bad-accept       Sec-WebSocket-Accept 를 틀리게 보낸다
    --close-after 30   접속 N초 뒤 Close 프레임(--close-code)을 보내고, 상대의 Close 응답을 5초까지 받아 적은 뒤 끊는다
    --no-pong          장비가 보낸 Ping 에 Pong 을 안 돌려준다
    --run-for 120      N초 뒤 서버를 끝낸다 (0 = 계속)

기록(jsonl): 한 줄에 사건 하나. t(시각), conn(접속 번호), ev(listen/handshake/response/frame_rx/frame_tx/closed/...)
"""
import argparse
import base64
import hashlib
import json
import os
import socket
import struct
import sys
import threading
import time
from datetime import datetime

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OPNAME = {0: "cont", 1: "text", 2: "binary", 8: "close", 9: "ping", 10: "pong"}


class Log:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        if path:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def __call__(self, conn, ev, **kw):
        rec = dict(t=datetime.now().strftime("%H:%M:%S.%f")[:-3], conn=conn, ev=ev, **kw)
        line = json.dumps(rec, ensure_ascii=False)
        with self.lock:
            print(line, flush=True)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("상대가 끊음")
        buf += chunk
    return buf


def read_frame(sock):
    b0, b1 = recv_exact(sock, 2)
    fin, rsv, op = b0 >> 7, (b0 >> 4) & 7, b0 & 15
    masked, ln = b1 >> 7, b1 & 127
    if ln == 126:
        ln = struct.unpack(">H", recv_exact(sock, 2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", recv_exact(sock, 8))[0]
    key = recv_exact(sock, 4) if masked else b""
    data = recv_exact(sock, ln) if ln else b""
    if masked:
        data = bytes(c ^ key[i % 4] for i, c in enumerate(data)) if ln <= 4096 else data   # 큰 본문은 풀지 않는다(길이만 본다)
    return fin, rsv, op, masked, ln, data


def make_frame(op, payload=b"", fin=1):
    head = bytes([(fin << 7) | op])
    n = len(payload)
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + struct.pack(">H", n)
    else:
        head += bytes([127]) + struct.pack(">Q", n)
    return head + payload      # 서버→장비 프레임은 마스킹하지 않는다 (RFC 6455)


def handle(sock, addr, cid, a, log, state):
    sock.settimeout(1.0)
    wlock = threading.Lock()
    try:
        raw = b""
        deadline = time.time() + 15
        while b"\r\n\r\n" not in raw:
            if time.time() > deadline or len(raw) > 16384:
                log(cid, "handshake_timeout", got=len(raw))
                return
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                log(cid, "closed_before_handshake", got=len(raw))
                return
            raw += chunk
        head = raw.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        lines = head.split("\r\n")
        hdr = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                hdr[k.strip().lower()] = v.strip()
        log(cid, "handshake", request=lines[0], host=hdr.get("host"), x_dms=hdr.get("x-dms"),
            upgrade=hdr.get("upgrade"), version=hdr.get("sec-websocket-version"), has_key=bool(hdr.get("sec-websocket-key")),
            content_type=hdr.get("content-type"), user_agent=hdr.get("user-agent"), headers=sorted(hdr))
        with state["lock"]:
            state["handshakes"] += 1
            redirect = a.redirect and state["redirects"] < a.redirect_count
            if redirect:
                state["redirects"] += 1
        if redirect:
            sock.sendall(("HTTP/1.1 302 Found\r\nLocation: %s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" % a.redirect).encode())
            log(cid, "response", status=302, location=a.redirect)
            return
        if a.status != 101:
            sock.sendall(("HTTP/1.1 %d Fake\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" % a.status).encode())
            log(cid, "response", status=a.status)
            return
        key = hdr.get("sec-websocket-key", "")
        accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if a.bad_accept:
            accept = base64.b64encode(b"wrong-accept-value-0").decode()
        resp = "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n" % accept
        if a.ver.lower() != "none":
            resp += "X-Dms: Ver=%s\r\n" % a.ver
        sock.sendall((resp + "\r\n").encode())
        log(cid, "response", status=101, x_dms=None if a.ver.lower() == "none" else "Ver=" + a.ver, bad_accept=a.bad_accept)

        start = time.time()
        next_ping = start + a.ping_every if a.ping_every else None
        nping = 0
        while not state["stop"].is_set():
            now = time.time()
            if a.close_after and now - start >= a.close_after:
                with wlock:
                    sock.sendall(make_frame(8, struct.pack(">H", a.close_code)))
                log(cid, "frame_tx", op="close", code=a.close_code)
                # 상대의 Close 응답을 5초까지 받아 기록한 뒤 끊는다(바로 끊으면 응답을 보냈는지 알 수 없다).
                end = time.time() + 5
                while time.time() < end and not state["stop"].is_set():
                    try:
                        fin, rsv, op, masked, ln, data = read_frame(sock)
                    except socket.timeout:
                        continue
                    rec = dict(op=OPNAME.get(op, str(op)), fin=fin, len=ln, masked=masked)
                    if op == 8 and ln >= 2:
                        rec["code"] = struct.unpack(">H", data[:2])[0]
                    log(cid, "frame_rx", after_close=True, **rec)
                    if op == 8:
                        break
                else:
                    log(cid, "close_reply_timeout", waited=5)
                return
            if next_ping and now >= next_ping:
                nping += 1
                payload = (b"P%03d" % (nping % 1000) + b"x" * 125)[:a.ping_payload]
                with wlock:
                    sock.sendall(make_frame(9, payload))
                log(cid, "frame_tx", op="ping", len=len(payload), seq=nping)
                next_ping = now + a.ping_every
            try:
                fin, rsv, op, masked, ln, data = read_frame(sock)
            except socket.timeout:
                continue
            rec = dict(op=OPNAME.get(op, str(op)), fin=fin, len=ln, masked=masked)
            if rsv:
                rec["rsv"] = rsv
            if op in (9, 10) and ln <= 125:
                rec["payload"] = data.decode("latin-1")
            if op == 8 and ln >= 2:
                rec["code"] = struct.unpack(">H", data[:2])[0]
            log(cid, "frame_rx", **rec)
            if op == 9 and not a.no_pong:
                with wlock:
                    sock.sendall(make_frame(10, data))
                log(cid, "frame_tx", op="pong", len=ln)
            if op == 8:
                with wlock:
                    sock.sendall(make_frame(8, data[:2]))
                return
    except (ConnectionError, OSError) as e:
        log(cid, "closed", why=type(e).__name__)
    finally:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass
        log(cid, "conn_end")


def main():
    ap = argparse.ArgumentParser(description="DMS WebSocket 가짜 서버 (시험용)")
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--log", default="")
    ap.add_argument("--ver", default="7.1")
    ap.add_argument("--ping-every", type=float, default=0)
    ap.add_argument("--ping-payload", type=int, default=4)
    ap.add_argument("--redirect", default="")
    ap.add_argument("--redirect-count", type=int, default=1)
    ap.add_argument("--status", type=int, default=101)
    ap.add_argument("--bad-accept", action="store_true")
    ap.add_argument("--close-after", type=float, default=0)
    ap.add_argument("--close-code", type=int, default=1000)
    ap.add_argument("--no-pong", action="store_true")
    ap.add_argument("--run-for", type=float, default=0)
    a = ap.parse_args()
    a.ping_payload = max(0, min(125, a.ping_payload))
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    log = Log(a.log)
    state = dict(lock=threading.Lock(), handshakes=0, redirects=0, stop=threading.Event())
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    srv.bind(("127.0.0.1", a.port))      # 이 PC 안에서만 듣는다
    srv.listen(8)
    srv.settimeout(0.5)
    log(0, "listen", port=a.port, opts={k: v for k, v in vars(a).items() if k != "log"})
    end = time.time() + a.run_for if a.run_for else None
    cid = 0
    try:
        while not (end and time.time() >= end):
            try:
                sock, addr = srv.accept()
            except socket.timeout:
                continue
            cid += 1
            log(cid, "accept", peer="%s:%d" % addr)
            threading.Thread(target=handle, args=(sock, addr, cid, a, log, state), daemon=True).start()
    except KeyboardInterrupt:
        pass
    finally:
        state["stop"].set()
        time.sleep(1.2)
        srv.close()
        log(0, "stop", handshakes=state["handshakes"], redirects=state["redirects"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
