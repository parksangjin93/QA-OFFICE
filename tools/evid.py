# -*- coding: utf-8 -*-
"""검증1 근거 추출. 하네스 실행 폴더에서 TC 하나의 '판정 부팅'을 골라 근거를 줄 번호와 함께 뽑는다.

  python evid.py <실행 폴더> <TC_ID> [--show 정규식]... [--absent 정규식]... [--dump 정규식] [--ready 정규식] [--json]

- 판정 부팅: 그 TC 의 설정이 들어가 있던 동안(설정 적용 시작 ~ 마지막 스텝 완료)에 시작한 부팅 가운데,
  --ready 정규식(기본 RecorderFWVersion)이 나온 마지막 부팅. 설정이 없는 TC 는 TC 시작 ~ 마지막 스텝.
- 줄 번호: uart.log 를 \\r\\n, 단독 \\r, \\n 을 모두 줄바꿈으로 세는 기준(1부터).
- 출력: 부팅 범위(시작~끝 줄), 그 부팅의 RecorderFWVersion 줄, 설정 적용 기록(events.jsonl 줄 번호),
  설정 덤프 줄(--dump), --show 에 걸린 줄, --absent 패턴별 줄 수(검색 범위와 함께).
- 하네스 summary 의 통과·실패는 쓰지 않는다. 이 출력으로 사람이(또는 세션이) 판정한다.
"""
import argparse
import datetime
import json
import re
from pathlib import Path

TS = re.compile(r"\d\d:\d\d:\d\d\.\d{3}")
ESC = re.compile(r"\x1b\[[0-9;]*m")


def hms(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%H:%M:%S.%f")[:12]


def clean(ln):
    """색 코드와 '| 부팅 후 초 | 태그 |' 칸을 뺀 글. 시각은 남긴다."""
    return re.sub(r"\| +[\d.]+ \| \S+ +\| ", "| ", ESC.sub("", ln.rstrip()))


def load(run):
    run = Path(run)
    ev = []
    for n, x in enumerate((run / "events.jsonl").read_text(encoding="utf-8").splitlines(), 1):
        if x.strip():
            e = json.loads(x)
            e["_line"] = n
            ev.append(e)
    lines = re.split(r"\r\n|\r|\n", (run / "uart.log").read_bytes().decode("utf-8", errors="replace"))
    return run, ev, lines


def extract(run, tc, show=(), absent=(), dump=None, ready="RecorderFWVersion"):
    run, ev, lines = load(run)
    mine = [e for e in ev if e.get("tc_id") == tc]
    if not mine:
        return {"error": f"{tc} 가 이 실행에 없음"}
    sets = [e for e in mine if e.get("kind") == "setting"]
    starts = [e["ts"] for e in sets if e.get("phase") == "apply_start"]
    done = [e["ts"] for e in mine if e.get("kind") == "step_done"]
    t0 = starts[0] if starts else min(e["ts"] for e in mine)
    res = {"uart": str(run / "uart.log"), "events": str(run / "events.jsonl"), "tc": tc,
           "settings": [{"events_line": e["_line"],
                         **{k: (v if len(str(v)) <= 300 else str(v)[:300] + " ...") for k, v in e.items()
                            if k not in ("ts", "kind", "tc_id", "_line")}}
                        for e in sets if e.get("phase") not in ("apply_start",)]}
    if not done:
        res["error"] = "스텝 완료 기록 없음(설정 적용 실패 등). 판정 부팅 없음"
        return res
    lo, hi = hms(t0), hms(max(done))
    res["window"] = f"{lo} ~ {hi}"
    rready = re.compile(ready)
    boots, past = [], False          # [시작 줄, 끝 줄]
    for i, ln in enumerate(lines, 1):
        t = ln[:12]
        if TS.match(t):
            if t < lo:
                continue
            if t > hi:
                past = True
        elif not boots:
            continue
        if "Loader Start" in ln:
            if boots:
                boots[-1][1] = i - 1
            if past:
                break
            boots.append([i, len(lines)])
    else:
        pass
    if boots and past and boots[-1][1] == len(lines):
        # 마지막 부팅이 구간 끝을 넘어 이어지면, 구간 밖 첫 Loader Start 앞에서 끊겼는지 확인
        for i in range(boots[-1][0], len(lines)):
            if "Loader Start" in lines[i]:
                boots[-1][1] = i
                break
    res["boots_in_window"] = [f"L{a}~L{b}" for a, b in boots]
    good = [(a, b) for a, b in boots if any(rready.search(lines[k]) for k in range(a - 1, b))]
    if not good:
        res["error"] = f"구간 안에 '{ready}' 가 나온 부팅이 없음"
        return res
    a, b = good[-1]
    res["boot"] = {"start": a, "end": b}
    seg = [(k + 1, clean(lines[k])) for k in range(a - 1, b)]
    res["fw"] = [{"line": n, "text": s} for n, s in seg if "RecorderFWVersion" in s][-1:]
    if dump:
        rd = re.compile(dump)
        res["dump"] = [{"line": n, "text": s} for n, s in seg if rd.search(s.split("| ", 1)[-1])]
    res["show"] = {p: [{"line": n, "text": s} for n, s in seg if re.search(p, s)] for p in show}
    res["absent"] = {p: {"count": sum(1 for n, s in seg if re.search(p, s)), "range": f"L{a}~L{b}",
                         "lines": [n for n, s in seg if re.search(p, s)][:20]} for p in absent}
    return res


def text(res):
    out = [f"TC {res.get('tc')}  uart: {res.get('uart')}"]
    if "window" in res:
        out.append(f"구간(설정이 들어가 있던 동안) {res['window']}  구간 안 부팅 {', '.join(res.get('boots_in_window', []))}")
    for s in res.get("settings", []):
        out.append(f"  설정 기록 events.jsonl L{s['events_line']}: " + ", ".join(f"{k}={v}" for k, v in s.items() if k != "events_line"))
    if "error" in res:
        out.append("오류: " + res["error"])
        return "\n".join(out)
    out.append(f"판정 부팅 L{res['boot']['start']}~L{res['boot']['end']}")
    for f in res["fw"]:
        out.append(f"  버전 L{f['line']} {f['text']}")
    for d in res.get("dump", []):
        out.append(f"  덤프 L{d['line']} {d['text']}")
    for p, items in res["show"].items():
        out.append(f"  [{p}] {len(items)}줄")
        for x in items:
            out.append(f"    L{x['line']} {x['text'][:400]}")
    for p, v in res["absent"].items():
        out.append(f"  [0줄 확인: {p}] {v['count']}줄, 검색 범위 {v['range']}" + (f", 걸린 줄 {v['lines']}" if v["count"] else ""))
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("tc")
    ap.add_argument("--show", action="append", default=[])
    ap.add_argument("--absent", action="append", default=[])
    ap.add_argument("--dump")
    ap.add_argument("--ready", default="RecorderFWVersion")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = extract(a.run, a.tc, a.show, a.absent, a.dump, a.ready)
    print(json.dumps(r, ensure_ascii=False, indent=2) if a.json else text(r))
