# -*- coding: utf-8 -*-
"""XVD302-715 검증1 근거 뽑기 (읽기만). 줄 번호는 \\r\\n, 단독 \\r, \\n 을 모두 줄바꿈으로 센다(loglines.py 와 같은 기준).

  python xvd715_evid.py <실행 폴더> <TC id> [--show 정규식 ...] [--count 정규식 ...]

TC 판정 구간 = TC 안 첫 'reboot 보냄' 뒤 '로그 파일 바뀜' 다음 줄 ~ '가짜 WS 서버 끝' 직전 줄.
"""
import argparse
import json
import re
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("run")
ap.add_argument("tc")
ap.add_argument("--show", action="append", default=[])
ap.add_argument("--count", action="append", default=[])
ap.add_argument("--max", type=int, default=6)
ap.add_argument("--acc", action="store_true", help="acc_cycle 뒤 구간도 따로 본다")
a = ap.parse_args()
d = Path(a.run)
lines = re.split(r"\r\n|\r|\n", (d / "syslog.log").read_bytes().decode("utf-8", "replace"))
N = len(lines)


def find(pred, lo=1, hi=N):
    for i in range(lo, hi + 1):
        if pred(lines[i - 1]):
            return i
    return None


t0 = find(lambda s: s.startswith(f"#### TC {a.tc} 시작"))
t1 = find(lambda s: s.startswith(f"#### TC {a.tc} 끝"), t0 or 1)
print(f"syslog {d / 'syslog.log'}  전체 {N}줄  TC 표시 L{t0}~L{t1}")
marks = [(i, lines[i - 1]) for i in range(t0, t1 + 1) if lines[i - 1].startswith("#### ") and not lines[i - 1].startswith("####   |")]
for i, s in marks:
    print(f"  L{i} {s[:160]}")
rb = find(lambda s: s.startswith("#### reboot 보냄"), t0, t1)
sw = find(lambda s: s.startswith("#### 로그 파일 바뀜"), rb, t1)
we = find(lambda s: s.startswith("#### 가짜 WS 서버 끝"), t0, t1)
lo, hi = sw + 1, we - 1
print(f"판정 구간 L{lo}~L{hi}")
if lines[sw - 1].find("읽지 못함") >= 0:
    print("  !! 보관본 읽기 실패 표시")
for pat in [r"\(LogWriter:\d+\) BOOT", r"\(LogWriter:\d+\) FW_VERSION", r"RecorderFWVersion"]:
    i = find(lambda s: not s.startswith("####") and re.search(pat, s), lo, hi)
    print(f"  [{pat}] 첫 줄 L{i} {lines[i - 1][-110:] if i else ''}")


def grep(pat, lo, hi):
    rx = re.compile(pat)
    return [(i, lines[i - 1]) for i in range(lo, hi + 1) if not lines[i - 1].startswith("####") and rx.search(lines[i - 1])]


for pat in a.show:
    h = grep(pat, lo, hi)
    print(f"[{pat}] 범위 L{lo}~L{hi} {len(h)}줄")
    for i, s in h[:a.max]:
        print(f"  L{i} {s[s.find('dr:') if 'dr:' in s else 0:][:200]}")
    if len(h) > a.max:
        i, s = h[-1]
        print(f"  ... 마지막 L{i} {s[s.find('dr:') if 'dr:' in s else 0:][:200]}")
for pat in a.count:
    h = grep(pat, lo, hi)
    print(f"[{pat}] 범위 L{lo}~L{hi} {len(h)}줄 (줄 번호: {','.join('L%d' % i for i, _ in h[:40])})")

ws = d / f"ws_{a.tc}.jsonl"
if ws.exists():
    print(f"ws {ws}")
    for no, ln in enumerate(ws.read_text(encoding="utf-8").splitlines(), 1):
        e = json.loads(ln)
        if e["ev"] in ("frame_rx", "frame_tx") and e.get("op") in ("ping", "pong") and no > 40:
            continue
        print(f"  L{no} {ln[:260]}")
    evs = [json.loads(x) for x in ws.read_text(encoding="utf-8").splitlines()]
    from collections import Counter
    c = Counter((e["ev"], e.get("op", "")) for e in evs)
    print("  집계:", dict(c))
