# -*- coding: utf-8 -*-
"""FW 결함 대시보드의 KPI 탭용 데이터 파일(dashboard\\kpi.json)을 만든다.

이 스크립트는 대시보드에 직접 올리지 않는다. 올릴 파일만 만든다(commit_tcs.json 과 같은 방식).
Jira 에는 읽기만 한다(검색, 상태 이력). 아무것도 쓰지 않는다.

    python kpi_export.py            dashboard\\kpi.json 을 다시 만들고 요약을 출력

넣는 것
  lead     내가 담당자로 받은 때부터 다른 사람에게 넘길 때까지 걸린 시간(일감별, 월별 중앙값).
           Jira 상태 이력의 담당자 변경으로 센다. 넘긴 사람이 나인 구간만 센다.
  regress  회귀 시트(C:\\qa-bench\\regress\\*_regress.xlsx)에 넣은 완료 일감 TC 목록.
유출 결함 쪽 숫자(판정 불가 비율 등)는 대시보드 페이지가 QA_ESCAPE 에서 직접 계산한다.
"""
import base64
import glob
import json
import os
import statistics
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "dashboard", "kpi.json")
CACHE = os.path.join(HERE, "dashboard", "kpi_cache.json")
JIRA_CONFIG = os.path.join(os.path.expanduser("~"), ".claude", "skills", "tc-review", "config.local.json")
REGRESS_DIR = r"C:\qa-bench\regress"
# 랙 PC 가 실행 결과를 올리는 곳(랙 세션의 mkresult.py). 환경변수는 시험용.
RACK_RESULTS = os.environ.get("QA_RACK_RESULTS") or r"\\fs2\TEAM_ds1\FW팀\박상진\검토함\rack_export\regress\results"
PROJECTS = ("IX", "CRX3212", "TRX", "XVM", "XVD302")
SINCE = "2026-01-01"
KST = timezone(timedelta(hours=9))
# 근무 시간: 평일 09~18시(점심 포함 9시간). 공휴일은 holidays_kr.json 에 적힌 날을 뺀다.
WORK_START, WORK_END = 9, 18
HOLIDAYS = set()


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


class Jira:
    def __init__(self):
        cfg = load_json(JIRA_CONFIG)
        self.base = str(cfg["baseUrl"]).rstrip("/")
        if not self.base.startswith("https://"):
            raise SystemExit("Jira 주소가 https 가 아님")
        self.me = cfg["myAccountId"]
        self.h = {"Authorization": "Basic " + base64.b64encode(("%s:%s" % (cfg["email"], cfg["apiToken"])).encode()).decode(),
                  "Accept": "application/json", "Content-Type": "application/json"}

    def call(self, path, body=None):          # body 가 있어도 검색(읽기)뿐이다
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body else None, headers=self.h)
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)

    def search(self, jql, fields):
        out, tok = [], None
        while True:
            b = {"jql": jql, "fields": fields, "maxResults": 100}
            if tok:
                b["nextPageToken"] = tok
            d = self.call("/rest/api/3/search/jql", b)
            out += d.get("issues", [])
            tok = d.get("nextPageToken")
            if not tok:
                return out

    def changelog(self, key):
        out, start = [], 0
        while True:
            d = self.call("/rest/api/3/issue/%s/changelog?maxResults=100&startAt=%d" % (key, start))
            out += d.get("values", [])
            start += len(d.get("values", []))
            if d.get("isLast", True) or not d.get("values"):
                return out


def t(s):
    return datetime.strptime(s[:19] + s[-5:], "%Y-%m-%dT%H:%M:%S%z")


def work_hours(a, b):
    """a~b 사이의 근무 시간(시간 단위). 평일 WORK_START~WORK_END 만 센다."""
    a, b = a.astimezone(KST), b.astimezone(KST)
    total, day = 0.0, a.date()
    while day <= b.date():
        if day.weekday() < 5 and day.isoformat() not in HOLIDAYS:
            s = datetime(day.year, day.month, day.day, WORK_START, tzinfo=KST)
            e = datetime(day.year, day.month, day.day, WORK_END, tzinfo=KST)
            lo, hi = max(a, s), min(b, e)
            if hi > lo:
                total += (hi - lo).total_seconds() / 3600
        day += timedelta(days=1)
    return total


def my_spans(log, me):
    """담당자가 나였던 구간들: [{from, to, status, byMe}]. to 가 없으면 아직 내 손에 있다."""
    spans, cur, status = [], None, ""
    for v in sorted(log, key=lambda v: v["created"]):
        for it in v["items"]:
            if it["field"] == "status":
                status = it.get("toString") or ""
        for it in v["items"]:
            if it["field"] != "assignee":
                continue
            if it.get("to") == me and cur is None:
                cur = {"from": v["created"], "status": status}
            elif it.get("from") == me and cur is not None:
                cur.update(to=v["created"], byMe=v["author"].get("accountId") == me)
                spans.append(cur)
                cur = None
    if cur:
        spans.append(cur)
    return spans


def lead(j):
    cache = load_json(CACHE, {})
    jql = "project in (%s) AND assignee WAS currentUser() AND updated >= \"%s\"" % (", ".join(PROJECTS), SINCE)
    issues = j.search(jql, ["updated", "issuetype", "summary"])
    rows = []
    for n, it in enumerate(issues, 1):
        key, upd = it["key"], it["fields"]["updated"]
        c = cache.get(key)
        if not c or c["updated"] != upd:
            c = {"updated": upd, "type": it["fields"]["issuetype"]["name"], "spans": my_spans(j.changelog(key), j.me)}
            cache[key] = c
            if n % 50 == 0:
                print("  상태 이력 %d/%d" % (n, len(issues)), flush=True)
                write_json(CACHE, cache)
        for i, s in enumerate(c["spans"]):
            if s.get("to") and s.get("byMe") and s["from"][:10] >= SINCE:
                rows.append({"key": key, "type": c["type"], "from": s["from"][:16], "to": s["to"][:16], "nth": i + 1,
                             "status": s.get("status", ""), "h": round((t(s["to"]) - t(s["from"])).total_seconds() / 3600, 1),
                             "wh": round(work_hours(t(s["from"]), t(s["to"])), 1)})
    write_json(CACHE, cache)
    return rows


def regress():
    import openpyxl
    out = []
    for path in sorted(glob.glob(os.path.join(REGRESS_DIR, "*_regress.xlsx"))):
        man = load_json(path[:-5] + ".manifest.json", {}) or {}
        ws = openpyxl.load_workbook(path, read_only=True, data_only=True)["SPEC"]
        it = ws.iter_rows(values_only=True)
        head = [str(c or "") for c in next(it)]
        cases = {}
        for r in it:
            row = dict(zip(head, ["" if c is None else str(c) for c in r]))
            if not row.get("TC_ID"):
                continue
            c = cases.setdefault(row["TC_ID"], {"id": row["TC_ID"], "product": row.get("PRODUCT", ""), "name": row.get("TC_NAME", ""),
                                                "purpose": row.get("TEST_PURPOSE", ""), "issue": "", "note": "", "steps": []})
            for tag in row.get("TAG", "").split(","):
                if "-" in tag and tag.split("-")[-1].isdigit():
                    c["issue"] = tag.strip()
            if row.get("비고") and row["비고"] not in c["note"]:
                c["note"] = (c["note"] + " " + row["비고"]).strip()
            c["steps"].append({"no": row.get("STEP", ""), "type": row.get("TYPE", ""), "method": row.get("TEST_METHOD", ""),
                               "value": row.get("VALUE", ""), "timeout": row.get("TIMEOUT", "")})
        out.append({"file": os.path.basename(path), "builtAt": man.get("builtAt"), "sha256": (man.get("sha256") or "")[:12],
                    "cases": list(cases.values())})
    return out


TCMAP = os.environ.get("QA_RACK_TCMAP") or os.path.join(os.path.dirname(RACK_RESULTS), "rack_tc_map.json")
# 랙에 장비가 없는 제품(2026-12-21 랙 세션이 알려 줌). 유출 결함 중 이 제품들은 랙 TC 로는 반영할 수 없다.
NO_RACK_PRODUCTS = ["IX3000", "KP2", "TX2100", "CF6000"]


def tcmap():
    """랙 정기 시트의 TC ↔ 일감 번호 표(rack_tc_map.json). 랙에서 mk_tcmap.py 를 돌려야 바뀐다. 없으면 None."""
    d = load_json(TCMAP)
    if not isinstance(d, dict) or not isinstance(d.get("cases"), list):
        return None
    keep = ("id", "harness", "product", "name", "source", "kind", "blocked", "blockedBy", "fwCond", "issues")
    return {"builtAt": d.get("builtAt"),
            "sheets": [{k: (str(v)[:12] if k == "specSha256" else v) for k, v in sh.items()} for sh in d.get("sheets") or []],
            "cases": [{k: c.get(k) for k in keep} for c in d["cases"] if isinstance(c, dict)]}


def rack():
    """랙 실행 결과(<장비>_<시각>.json)를 모은다. 폴더가 없거나 비어 있으면 빈 값."""
    runs, cases = [], {}
    for path in sorted(glob.glob(os.path.join(RACK_RESULTS, "*.json"))):
        if os.path.basename(path) == "moved.json":
            continue
        d = load_json(path)
        if not isinstance(d, dict) or not isinstance(d.get("cases"), list):
            continue
        counts = {}
        for c in d["cases"]:
            counts[c.get("outcome")] = counts.get(c.get("outcome"), 0) + 1
        if not counts.get("passed") and not counts.get("failed"):
            continue                              # 전부 건너뛴 실행은 세지 않는다
        runs.append({"at": d.get("at"), "dut": d.get("dut"), "product": d.get("product"), "fw": d.get("fw"), "spec": d.get("spec"), "counts": counts})
        for c in d["cases"]:
            cid = str(c.get("id") or "")
            if not cid or c.get("outcome") not in ("passed", "failed"):
                continue                          # 건너뛴 TC 는 세지 않는다(정기 시트 TC 도 TC 별로 본다, 2026-12-21)
            x = cases.setdefault(cid, {"runs": 0, "passed": 0})
            x["runs"] += 1
            x["passed"] += c.get("outcome") == "passed"
            x["last"] = {"at": d.get("at"), "dut": d.get("dut"), "fw": d.get("fw"), "outcome": c.get("outcome"), "reason": str(c.get("reason") or "")[:200]}
    runs.sort(key=lambda r: str(r.get("at") or ""))
    moved = load_json(os.path.join(RACK_RESULTS, "moved.json"), {}) or {}
    return {"runs": runs, "cases": cases, "moved": moved if isinstance(moved, dict) else {}}


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for year, days in (load_json(os.path.join(HERE, "holidays_kr.json"), {}) or {}).items():
        if not year.startswith("_"):
            HOLIDAYS.update(str(x) for x in days)
    rows = lead(Jira())
    data = {"builtAt": datetime.now(KST).replace(microsecond=0).isoformat(), "since": SINCE, "lead": rows, "regress": regress(), "rack": rack(),
            "rackMap": tcmap(), "noRackProducts": NO_RACK_PRODUCTS,
            "work": {"start": WORK_START, "end": WORK_END, "holidays": len(HOLIDAYS)}}
    # 숫자가 그대로면 파일을 다시 쓰지 않는다. 만든 시각만 바뀌어 매번 대시보드에 다시 올라가는 것을 막는다.
    old = load_json(OUT, {}) or {}
    same = dict(old, builtAt=None) == dict(data, builtAt=None)
    if not same:
        write_json(OUT, data)
    print("변동 없음 (파일 그대로)" if same else "바뀜 (파일 다시 씀)")
    hs, ws = [r["h"] for r in rows], [r["wh"] for r in rows]
    print("넘긴 구간 %d건 (일감 %d개), 중앙값 %.1f시간 (근무 시간 기준 %.1f시간)" % (
        len(rows), len(set(r["key"] for r in rows)), statistics.median(hs) if hs else 0, statistics.median(ws) if ws else 0))
    print("회귀 시트 %d개, TC %d개" % (len(data["regress"]), sum(len(f["cases"]) for f in data["regress"])))
    print("랙 실행 결과 %d건" % len(data["rack"]["runs"]))
    print("랙 정기 시트 TC %s개" % (len(data["rackMap"]["cases"]) if data["rackMap"] else "표 없음"))
    print(OUT, os.path.getsize(OUT), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
