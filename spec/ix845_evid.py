# -*- coding: utf-8 -*-
"""IX-845 검증1 근거 정리 (읽기만). 줄 번호는 \r\n, 단독 \r, \n 을 모두 줄바꿈으로 센다(loglines.py 와 같은 기준).
부팅 = 'U-Boot 20' 줄부터 다음 'U-Boot 20' 앞 줄까지.
python -I ix845_evid.py <uart.log> [events.jsonl]"""
import json
import re
import sys

ESC = re.compile(r"\x1b\[[0-9;]*m")
PATS = {
    "BOOT": r"\(LogWriter\) BOOT",
    "FWVER": r"\(LogWriter\) FW_VERSION",
    "ADASVER": r"\[ADAS\] version",
    "INIT_OK": r"initialize\(0\) succeed",
    "INIT_TIME": r"ADAS Init\(\) time:",
    "READY": r"Initialization done, state=READY",
    "P1": r'"ADAS":"DA_2\.3\.0\.RC3\.P1"',
    "RC3": r'"ADAS":"DA_2\.3\.0\.RC3"',
    "R869": r"IX3000_R86914cab1b",
    "ACCREM": r"\(MICOM\) ACC Remove",
    "SHUT": r"\(LogWriter\) SHUTDOWN",
    "RC": r"dr_app is terminated|return code\(\d+\)",
    "VERSION=": r"VERSION=",
}
RX = {k: re.compile(v) for k, v in PATS.items()}

path = sys.argv[1]
with open(path, "rb") as f:
    lines = [ESC.sub("", x) for x in re.split(r"\r\n|\r|\n", f.read().decode("utf-8", errors="replace"))]
n = len(lines)
print(f"file {path} total {n}")
starts = [i for i, ln in enumerate(lines, 1) if "U-Boot 20" in ln]
bounds = [(1, starts[0] - 1)] if starts and starts[0] > 1 else []
for k, s in enumerate(starts):
    bounds.append((s, (starts[k + 1] - 1) if k + 1 < len(starts) else n))
for (s, e) in bounds:
    print(f"\n== boot L{s}~L{e}  {lines[s-1][:40]!r} .. {lines[e-1][:20]!r}")
    for k, rx in RX.items():
        hits = [i for i in range(s, e + 1) if rx.search(lines[i - 1])]
        if not hits:
            print(f"  {k}: 0")
            continue
        show = hits[:3] + (hits[-1:] if len(hits) > 3 else [])
        print(f"  {k}: {len(hits)}  " + " | ".join(f"L{i} {lines[i-1].strip()[:150]}" for i in show))

if len(sys.argv) > 2:
    print("\n== events")
    with open(sys.argv[2], encoding="utf-8") as f:
        for ln in f:
            ev = json.loads(ln)
            if ev.get("kind") in ("tc_start", "tc_end", "action") or "tc" == ev.get("kind"):
                print({k: ev[k] for k in ev if k in ("ts", "kind", "tc_id", "action", "phase", "outcome", "passed")})
