# -*- coding: utf-8 -*-
"""로그 파일을 읽기만 하는 도구. 줄 번호는 \\r\\n, 단독 \\r, \\n 을 모두 줄바꿈으로 센다(검증1 evidence 와 같은 기준).

  python loglines.py <파일> --range 13449-13460            그 줄들을 줄 번호와 함께 출력
  python loglines.py <파일> --grep "정규식" [--range a-b]   걸린 줄 수와 줄(최대 --max 개)
  python loglines.py <파일> --boots                        Loader Start 줄 번호와 그 부팅의 RecorderFWVersion 줄

파일을 고치지 않는다. 장비에 아무것도 보내지 않는다.
"""
import argparse
import re

ESC = re.compile(r"\x1b\[[0-9;]*m")

ap = argparse.ArgumentParser()
ap.add_argument("file")
ap.add_argument("--range")
ap.add_argument("--grep")
ap.add_argument("--boots", action="store_true")
ap.add_argument("--max", type=int, default=50)
a = ap.parse_args()
with open(a.file, "rb") as f:
    lines = re.split(r"\r\n|\r|\n", f.read().decode("utf-8", errors="replace"))
lo, hi = 1, len(lines)
if a.range:
    x, _, y = a.range.partition("-")
    lo, hi = int(x), int(y or x)
    hi = min(hi, len(lines))
print(f"파일 {a.file}  전체 {len(lines)}줄  범위 L{lo}~L{hi}")
if a.boots:
    starts = [i for i, ln in enumerate(lines, 1) if "Loader Start" in ln]
    for k, s in enumerate(starts):
        e = (starts[k + 1] - 1) if k + 1 < len(starts) else len(lines)
        fw = [(i, ESC.sub("", lines[i - 1]).strip()) for i in range(s, e + 1) if "RecorderFWVersion" in lines[i - 1]]
        last = f"L{fw[-1][0]} {fw[-1][1][:120]}" if fw else "RecorderFWVersion 없음"
        print(f"부팅 L{s}~L{e}  {lines[s - 1][:12]}  {last}")
elif a.grep:
    rx = re.compile(a.grep)
    hits = [(i, ESC.sub("", lines[i - 1]).rstrip()) for i in range(lo, hi + 1) if rx.search(ESC.sub("", lines[i - 1]))]
    print(f"[{a.grep}] {len(hits)}줄")
    for i, s in hits[:a.max]:
        print(f"L{i} {s[:400]}")
    if len(hits) > a.max:
        print(f"... {len(hits) - a.max}줄 더 있음")
else:
    for i in range(lo, min(hi, lo + 400) + 1):
        print(f"L{i} {ESC.sub('', lines[i - 1]).rstrip()[:400]}")
