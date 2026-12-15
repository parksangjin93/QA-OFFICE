# -*- coding: utf-8 -*-
"""fake_dms_ws.py 자체 시험. 장비 없이 PC 안에서 흉내 클라이언트로 붙어 본다.

    python fake_dms_ws_selftest.py
"""
import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
PORT = 18093


def client_frame(op, payload=b"", fin=1):
    key = os.urandom(4)
    n = len(payload)
    head = bytes([(fin << 7) | op])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    return head + key + bytes(c ^ key[i % 4] for i, c in enumerate(payload))


def recv_frame(s):
    def ex(n):
        b = b""
        while len(b) < n:
            c = s.recv(n - len(b))
            if not c:
                raise ConnectionError
            b += c
        return b
    b0, b1 = ex(2)
    ln = b1 & 127
    if ln == 126:
        ln = struct.unpack(">H", ex(2))[0]
    return b0 & 15, ex(ln) if ln else b""


def handshake(port, path="/dms7ws"):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAccept: */*\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
               "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: %s\r\nX-Dms: Ver=7.1; Drid=SELFTEST\r\n\r\n" % (path, port, key)).encode())
    raw = b""
    while b"\r\n\r\n" not in raw:
        raw += s.recv(4096)
    head = raw.split(b"\r\n\r\n")[0].decode()
    want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    return s, head, want


def run(args, fn):
    log = os.path.join(tempfile.mkdtemp(prefix="fakews_"), "ev.jsonl")
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_dms_ws.py"), "--port", str(PORT), "--log", log, "--run-for", "8"] + args,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    time.sleep(0.8)
    try:
        out = fn()
    finally:
        p.wait(timeout=20)
    events = [json.loads(x) for x in open(log, encoding="utf-8")]
    return out, events, p.stderr.read().decode("utf-8", "replace")


def main():
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        ok = ok and bool(cond)
        print("%s  %s %s" % ("통과" if cond else "실패", name, detail))

    # 1. 정상 핸드셰이크, 서버 Ping -> Pong, 조각 송신, 클라이언트 Ping
    def t1():
        s, head, want = handshake(PORT)
        got = []
        s.settimeout(4)
        op, data = recv_frame(s)                 # 서버 Ping
        got.append((op, data))
        s.sendall(client_frame(10, data))        # Pong
        big = os.urandom(40000)
        s.sendall(client_frame(2, big[:16384], fin=0) + client_frame(0, big[16384:32768], fin=0) + client_frame(0, big[32768:], fin=1))
        s.sendall(client_frame(9, b"hi"))
        while True:
            op, data = recv_frame(s)
            got.append((op, data))
            if op == 10:
                break
        s.sendall(client_frame(8, struct.pack(">H", 1000)))
        time.sleep(0.3)
        s.close()
        return head, want, got
    (head, want, got), ev, err = run(["--ver", "7.1", "--ping-every", "1"], t1)
    check("101 응답", head.startswith("HTTP/1.1 101"))
    check("Accept 값이 맞음", ("Sec-WebSocket-Accept: " + want) in head)
    check("X-Dms: Ver=7.1 응답", "X-Dms: Ver=7.1" in head)
    check("서버 Ping 수신", got[0][0] == 9, "payload=%r" % got[0][1])
    check("클라이언트 Ping 에 Pong", got[-1] == (10, b"hi"))
    hs = [e for e in ev if e["ev"] == "handshake"]
    check("요청 헤더 기록", hs and hs[0]["x_dms"] == "Ver=7.1; Drid=SELFTEST" and hs[0]["request"] == "GET /dms7ws HTTP/1.1")
    rx = [e for e in ev if e["ev"] == "frame_rx"]
    frag = [(e["op"], e["fin"], e["len"]) for e in rx if e["op"] in ("binary", "cont")]
    check("조각 3개 기록", frag == [("binary", 0, 16384), ("cont", 0, 16384), ("cont", 1, 7232)], str(frag))
    check("Pong 수신 기록", any(e["op"] == "pong" and e.get("payload", "").startswith("P001") for e in rx))
    check("서버 오류 출력 없음", not err.strip(), err[-200:])

    # 2. 7.0 응답
    def t2():
        s, head, _ = handshake(PORT)
        s.close()
        return head
    head, ev, _ = run(["--ver", "7.0"], t2)
    check("X-Dms: Ver=7.0 응답", "X-Dms: Ver=7.0" in head)

    # 3. X-Dms 없음
    head, ev, _ = run(["--ver", "none"], t2)
    check("X-Dms 헤더 없음", "X-Dms" not in head and head.startswith("HTTP/1.1 101"))

    # 4. 302 한 번 뒤 101
    def t4():
        s, head1, _ = handshake(PORT)
        s.close()
        s, head2, _ = handshake(PORT, "/ws2")
        s.close()
        return head1, head2
    (h1, h2), ev, _ = run(["--redirect", "/ws2"], t4)
    check("첫 응답 302 + Location", h1.startswith("HTTP/1.1 302") and "Location: /ws2" in h1)
    check("두 번째는 101", h2.startswith("HTTP/1.1 101"))
    check("두 번째 요청 경로 기록", [e["request"] for e in ev if e["ev"] == "handshake"] == ["GET /dms7ws HTTP/1.1", "GET /ws2 HTTP/1.1"])

    # 5. 틀린 Accept
    def t5():
        s, head, want = handshake(PORT)
        s.close()
        return head, want
    (head, want), ev, _ = run(["--bad-accept"], t5)
    check("틀린 Accept", head.startswith("HTTP/1.1 101") and want not in head)

    # 6. 서버가 Close(1001)
    def t6():
        s, head, _ = handshake(PORT)
        s.settimeout(5)
        op, data = recv_frame(s)
        s.close()
        return op, data
    (op, data), ev, _ = run(["--close-after", "1", "--close-code", "1001"], t6)
    check("서버 Close 1001", op == 8 and struct.unpack(">H", data[:2])[0] == 1001)

    # 7. 서버 Close 뒤 클라이언트가 Close 로 응답 -> 그 응답이 기록되고 서버가 TCP 를 끊는다
    def t7():
        s, head, _ = handshake(PORT)
        s.settimeout(5)
        op, data = recv_frame(s)
        s.sendall(client_frame(8, data[:2]))
        t0 = time.time()
        try:
            end = s.recv(16)
        except OSError:
            end = None
        s.close()
        return op, end, time.time() - t0
    (op, end, took), ev, _ = run(["--close-after", "1", "--close-code", "1000"], t7)
    rx = [e for e in ev if e["ev"] == "frame_rx" and e.get("op") == "close" and e.get("after_close")]
    check("Close 응답 기록", op == 8 and len(rx) == 1 and rx[0].get("code") == 1000, str(rx[:1]))
    check("Close 응답 뒤 서버가 TCP 끊음", end == b"" and took < 2, "%.2fs" % took)

    # 8. 서버 Close 뒤 클라이언트가 응답 없이 버팀 -> 5초 뒤 close_reply_timeout
    def t8():
        s, head, _ = handshake(PORT)
        s.settimeout(9)
        recv_frame(s)
        try:
            s.recv(16)
        except OSError:
            pass
        s.close()
    _, ev, _ = run(["--close-after", "1"], t8)
    check("Close 응답 없으면 timeout 기록", any(e["ev"] == "close_reply_timeout" for e in ev))

    print("\n결과:", "전부 통과" if ok else "실패 있음")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
