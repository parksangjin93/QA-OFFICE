"""줄 번호(\n, \r\n, 단독 \r 을 줄바꿈으로 셈)와 함께 정규식에 맞는 줄을 출력.
사용: python xvd752_lines.py <syslog.log> <정규식> [시작줄] [끝줄]
"""
import re
import sys

path, pat = sys.argv[1], re.compile(sys.argv[2])
lo = int(sys.argv[3]) if len(sys.argv) > 3 else 1
hi = int(sys.argv[4]) if len(sys.argv) > 4 else 10**12
text = open(path, "rb").read().decode("utf-8", "replace")
lines = re.split(r"\r\n|\n|\r", text)
n = 0
for i, s in enumerate(lines, 1):
    if lo <= i <= hi and pat.search(s):
        print(f"L{i}: {s[:300]}")
        n += 1
print(f"# {n}줄 (범위 L{lo}~L{min(hi, len(lines))}, 전체 {len(lines)}줄)")
