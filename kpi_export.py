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
import re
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


def fw_rc(fw):
    """장비가 찍은 버전 문자열을 RC 별로 묶을 수 있게 다듬는다: ';' 뒤(하드웨어 버전)와 'XVD-302_' 접두어를 뗀다."""
    if not fw:
        return None
    v = str(fw).split(";")[0].strip()
    return v[len("XVD-302_"):] if v.startswith("XVD-302_") else v


def rack():
    """랙 실행 결과(<장비>_<시각>.json)를 모은다. 폴더가 없거나 비어 있으면 빈 값.

    runs   파일 하나 = 장비 한 대의 실행
    rounds 회차. 같은 하네스에서 시작 시각이 2분 안에 붙은 파일을 하나로 묶는다(회차 안은 2~5초, 회차 사이는 1시간 이상).
           XVD-302 는 한 회차에 4대(2026-12-29 재배선 전에는 6대), CRX 계열은 4대가 같이 돌아서 파일 수로 세면 단위가 안 맞는다.
    cases  TC 별: 회차 기준 통과 수. 한 회차에서 그 TC 를 돌린 장비가 하나라도 실패하면 그 회차는 실패로 센다.
           infra(장비·환경 문제로 판정 못 함)와 skipped 는 통과·실패 어느 쪽으로도 세지 않는다.
    """
    files = []
    for path in sorted(glob.glob(os.path.join(RACK_RESULTS, "*.json"))):
        if os.path.basename(path) == "moved.json":
            continue
        d = load_json(path)
        if not isinstance(d, dict) or not isinstance(d.get("cases"), list):
            continue
        counts = {}
        for c in d["cases"]:
            oc = c.get("outcome")
            if oc == "skipped" and str(c.get("reason") or "").startswith("BLOCKED:"):
                oc = "blocked"
            counts[oc] = counts.get(oc, 0) + 1
        if not counts.get("passed") and not counts.get("failed"):
            continue                              # 전부 건너뛰었거나 판정을 하나도 못 한 실행은 세지 않는다
        fam = "xvd" if "xvd" in str(d.get("harness") or "").lower() else "crx"
        files.append({"at": d.get("at"), "ended": d.get("endedAt") is not None, "dut": d.get("dut"), "product": d.get("product"),
                      "fw": d.get("fw"), "rc": fw_rc(d.get("fw")), "spec": d.get("spec"), "specSha": str(d.get("specSha256") or "")[:12],
                      "group": d.get("group") or None, "fam": fam, "counts": counts, "_cases": d["cases"],
                      # 검증1 뒤에 커밋 빌드 그대로 돈 회차는 랙이 fwKind 로 표시한다(2026-12-23). 없으면 예전 결과이고 정식 RC 다.
                      "fwKind": d.get("fwKind") or "정식 RC", "fwSha": d.get("fwSha") or None, "afterJob": d.get("afterJob") or None})
    # 커밋 빌드로 돈 실행도 정기 회차에 넣는다(사용자 2026-12-24: 랙 crx3212 를 커밋 빌드로 계속 돌림. 장비가 통째로 빠지지 않게).
    # 어떤 빌드였는지는 실행마다 fwKind 로, 회차에는 rcs 의 "(커밋 빌드)" 표시로 남긴다. commitRuns 는 그 실행들만 따로 본 목록이다.
    commit_runs = [{k2: v for k2, v in f.items() if not k2.startswith("_")} for f in files if f["fwKind"] != "정식 RC"]
    commit_runs.sort(key=lambda r: str(r.get("at") or ""))
    files.sort(key=lambda r: (r["fam"], str(r.get("at") or "")))
    rounds, cases = [], {}
    for f in files:
        try:
            cur = datetime.fromisoformat(str(f["at"]))
        except Exception:
            cur = None
        last = rounds[-1] if rounds else None
        if not (last and last["fam"] == f["fam"] and cur and last["_t"] and abs((cur - last["_t"]).total_seconds()) <= 120):
            last = {"at": f["at"], "fam": f["fam"], "duts": [], "rcs": [], "counts": {}, "_t": cur, "_tc": {}}
            rounds.append(last)
        last["_t"] = cur or last["_t"]
        last["duts"].append(f["dut"])
        tag = f["rc"] if f["fwKind"] == "정식 RC" else "%s(커밋 빌드)" % str(f["fw"] or "?")[:24]
        if tag and "%s %s" % (f["product"], tag) not in last["rcs"]:
            last["rcs"].append("%s %s" % (f["product"], tag))
        for k, v in f["counts"].items():
            last["counts"][k] = last["counts"].get(k, 0) + v
        for c in f["_cases"]:
            cid, oc = str(c.get("id") or ""), c.get("outcome")
            if not cid or oc not in ("passed", "failed", "infra"):
                continue
            x = cases.setdefault(cid, {"rounds": 0, "passed": 0, "infra": 0, "duts": []})
            if f["dut"] not in x["duts"]:
                x["duts"].append(f["dut"])
            if oc == "infra":
                x["infra"] += 1
                continue
            r = last["_tc"].setdefault(cid, {"fail": False})
            if oc == "failed":
                r["fail"] = True
                x["lastFail"] = {"at": f["at"], "dut": f["dut"], "fw": f["fw"], "reason": str(c.get("reason") or "")[:300]}
            x["last"] = {"at": f["at"], "dut": f["dut"], "fw": f["fw"], "outcome": oc}
    for r in rounds:
        for cid, v in r.pop("_tc").items():
            cases[cid]["rounds"] += 1
            cases[cid]["passed"] += not v["fail"]
        r.pop("_t")
    for x in cases.values():
        x["duts"] = len(x["duts"])
    rounds.sort(key=lambda r: str(r.get("at") or ""))
    runs = [{k: v for k, v in f.items() if not k.startswith("_")} for f in sorted(files, key=lambda r: str(r.get("at") or ""))]
    latest = {}
    for f in runs:
        if f["spec"]:
            latest[f["spec"]] = f["specSha"]          # 시각 순이라 마지막 값이 가장 최근 실행의 시트 해시
    moved = load_json(os.path.join(RACK_RESULTS, "moved.json"), {}) or {}
    return {"runs": runs, "rounds": rounds, "cases": cases, "specSha": latest, "moved": moved if isinstance(moved, dict) else {},
            "commitRuns": commit_runs}


OFFICE_PASS = re.compile(r"통과|pass|ok|정상|이상 없음", re.I)
OFFICE_FAIL = re.compile(r"실패|fail|\bng\b|불일치|재현됨|다름", re.I)


def _skeleton_rows(path):
    """뼈대 사본의 '한눈에 보기' 표: [(번호, 검증1, 직접 시험 결과)]. 열 이름으로 찾는다. 표가 다른 모양이면 빈 목록."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    head, out = None, []
    for line in lines:
        line = line.strip()
        if not line.startswith("|"):
            if head and out:
                break
            continue
        cells = [c.strip() for c in line.strip("|").replace("\\|", "\u0001").split("|")]
        if head is None:
            if "번호" in cells and "검증1" in cells and "직접 시험 결과" in cells:
                head = cells
            continue
        if len(cells) == len(head) and cells[0].startswith("TC-"):
            row = dict(zip(head, cells))
            out.append((row["번호"], row["검증1"], row["직접 시험 결과"]))
    return out


def office(rows):
    """커밋 검증(QA 오피스) 실적 세 가지. 검토함의 일감 파일과 결과 파일만 읽는다.
    1) 수정 전 FW 실행: 수정 확인됨 / 구분 못 함 ...  2) 검증1 통과가 직접 시험에서 뒤집힌 수  3) 일감 처리 시간의 전후 비교."""
    import verify_report as vr
    base = os.environ.get("QA_REVIEW_BASE") or os.path.dirname(os.path.dirname(os.path.dirname(RACK_RESULTS)))
    jobs = []
    for pat in (os.path.join(base, "queue", "*.json"), os.path.join(base, "archive", "jobs", "*.json")):
        for p in glob.glob(pat):
            j = load_json(p)
            if isinstance(j, dict) and (j.get("steps") or {}).get("verify1") == "완료" and j.get("issueKey"):
                jobs.append(j)
    jobs.sort(key=lambda j: str((j.get("verify1") or {}).get("at") or ""))
    before = {"jobs": 0, "counts": {}, "rows": []}
    direct = {"jobs": 0, "passRows": 0, "confirmed": 0, "overturned": 0, "unchecked": 0, "rows": []}
    v1min, v2min, keys, first = [], [], set(), None
    for j in jobs:
        key, a, b = j["issueKey"], j.get("verify1") or {}, j.get("verify2") or {}
        keys.add(key)
        at = str(a.get("at") or "")
        first = at[:10] if at and (first is None or at[:10] < first) else first
        for box, d in ((v1min, a), (v2min, b)):
            try:
                m = (t_iso(d["at"]) - t_iso(d["startedAt"])).total_seconds() / 60
                if 0 < m < 24 * 60:
                    box.append(round(m, 1))
            except (KeyError, TypeError, ValueError):
                pass
        v1 = load_json(os.path.join(base, "work", str(j.get("id")), "verify1.json"), {}) or {}
        had = False
        for c in v1.get("cases") or []:
            bf = c.get("before") if isinstance(c, dict) else None
            if isinstance(bf, dict):
                had = True
                lab = vr.before_label(bf, c.get("outcome")) or "기타"
                before["counts"][lab] = before["counts"].get(lab, 0) + 1
                before["rows"].append({"key": key, "no": c.get("no"), "before": bf.get("outcome"), "after": c.get("outcome"), "label": lab,
                                       "fwBefore": v1.get("fwBefore"), "fw": v1.get("fw")})
        before["jobs"] += 1 if had else 0
        copy = (j.get("skeleton") or {}).get("copy")
        sk = _skeleton_rows(copy) if isinstance(copy, str) and copy else None
        if sk:
            direct["jobs"] += 1
            for no, o, cellv in sk:
                if o != "통과":
                    continue
                direct["passRows"] += 1
                text = cellv.replace("(장비 확인)", "").strip()
                if not text:
                    direct["unchecked"] += 1
                elif OFFICE_FAIL.search(text):
                    direct["overturned"] += 1
                    direct["rows"].append({"key": key, "no": no, "text": text[:160]})
                elif OFFICE_PASS.search(text):
                    direct["confirmed"] += 1
                else:
                    direct["unchecked"] += 1
    # 처리 시간: 내 손에 있던 근무 시간(lead 의 wh)을 일감별로 더해서, 커밋 검증을 거친 일감과 그 전 일감을 견준다(같은 Jira 프로젝트만).
    per = {}
    for r in rows:
        x = per.setdefault(r["key"], {"wh": 0.0, "to": ""})
        x["wh"] += r["wh"]
        x["to"] = max(x["to"], r["to"])
    projects = set(k.split("-")[0] for k in keys)
    inside = [round(per[k]["wh"], 1) for k in keys if k in per]
    outside = [round(v["wh"], 1) for k, v in per.items() if k not in keys and k.split("-")[0] in projects and first and v["to"][:10] < first]
    med = lambda xs: round(statistics.median(xs), 1) if xs else None
    return {"jobs": len(jobs), "issues": len(keys), "first": first, "before": before, "direct": direct,
            "time": {"office": {"n": len(inside), "medianWh": med(inside)}, "prior": {"n": len(outside), "medianWh": med(outside)},
                     "projects": sorted(projects), "v1MedianMin": med(v1min), "v1N": len(v1min), "v2MedianMin": med(v2min), "v2N": len(v2min)}}


def t_iso(s):
    return datetime.fromisoformat(str(s))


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
            "rackMap": tcmap(), "noRackProducts": NO_RACK_PRODUCTS, "office": office(rows),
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
    print("랙 실행 결과 %d건, 회차 %d개" % (len(data["rack"]["runs"]), len(data["rack"]["rounds"])))
    print("랙 정기 시트 TC %s개" % (len(data["rackMap"]["cases"]) if data["rackMap"] else "표 없음"))
    print(OUT, os.path.getsize(OUT), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
