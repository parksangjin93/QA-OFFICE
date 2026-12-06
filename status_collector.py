# -*- coding: utf-8 -*-
"""에이전트 상태 수집기.

지금 PC에서 돌고 있는 예약 작업과 폴더 변화를 보고
검토함\\status\\company.json (또는 rack.json) 을 1분마다 다시 쓴다.
읽기만 한다. 예약 작업을 바꾸거나 Jira 에 쓰지 않는다. 쓰는 파일은 상태 파일 하나뿐이다.

회사 PC:
    python status_collector.py --pc company

랙 PC (하네스 실행 폴더를 지켜본다. 폴더 안 파일에 최근 10분 내 변화가 있으면 '작업 중'):
    python status_collector.py --pc rack ^
        --watch "crxh=C:\\경로\\log\\CRX3212" --watch "crxh=C:\\경로\\log\\TRX3208" ^
        --watch "xvdh=C:\\경로\\xvd302-harness\\artifacts"
  - 같은 ID 로 --watch 를 여러 번 주면 그중 가장 최근 변화를 쓴다.
  - 지정한 폴더에서 2단계 아래 파일까지 본다(--depth). 단계마다 최근 폴더 3개만 내려간다.
  - *.alive, *continuous* 는 변화로 치지 않는다(--exclude 로 바꿀 수 있다).

  - --results "crxh=C:\\경로\\crx-harness\\artifacts\\runs.db?dut=crx3212,trx3208,vmc8pro" 처럼 주면
    그 DB 에서 마지막으로 끝난 실행의 실패·환경 문제·통과 건수를 읽어 붙인다. DB 는 읽기 전용으로만 연다.
    ?dut= 를 빼면 DB 의 모든 장비를 본다. 장비별 행은 시작 시각이 5분 안이면 한 번의 실행으로 묶는다.

한 번만 돌려 결과를 보려면 --once 를 붙인다.
파이썬 표준 라이브러리만 쓴다.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

DEFAULT_BASE = r"\\fs2\TEAM_ds1\FW팀\박상진\검토함"
KST = timezone(timedelta(hours=9))
TASK_PATTERN = r"^(Claude_|FOTA|CRX_|XVM|XVD|IX|Dashboard|WeeklyHandover)"
# 0 정상, 0x41300~0x41303 준비·실행 중·아직 실행 안 됨
# 다른 프로그램이 계속 갱신하는 파일. 하네스 실행과 무관하므로 변화로 치지 않는다.
DEFAULT_EXCLUDE = ["*.alive", "*continuous*"]
OK_RESULTS = {0, 267008, 267009, 267010, 267011}

PS_TASKS = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$rows = @(Get-ScheduledTask | Where-Object { $_.TaskName -match $env:QA_TASK_PATTERN } | ForEach-Object {
  $i = $_ | Get-ScheduledTaskInfo
  [pscustomobject]@{
    name    = $_.TaskName
    state   = [string]$_.State
    result  = [int64]$i.LastTaskResult
    lastRun = if ($i.LastRunTime) { $i.LastRunTime.ToString('s') } else { $null }
    nextRun = if ($i.NextRunTime) { $i.NextRunTime.ToString('s') } else { $null }
  }
})
ConvertTo-Json -InputObject $rows -Compress
"""


def now_iso():
    return datetime.now(KST).replace(microsecond=0).isoformat()


def query_tasks(pattern):
    """작업 스케줄러에서 이름이 맞는 작업의 상태만 읽는다."""
    if sys.platform != "win32":
        return []
    env = dict(os.environ, QA_TASK_PATTERN=pattern)
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_TASKS],
                       env=env, capture_output=True, timeout=60)
    text = r.stdout.decode("utf-8", "replace").strip()
    if not text:
        return []
    data = json.loads(text)
    return data if isinstance(data, list) else [data]


def hhmm(iso):
    return iso[11:16] if iso and len(iso) >= 16 else "기록 없음"


def agents_from_tasks(tasks):
    """예약 작업 → FOTA·빌드, 인수인계, 예약 아바타 상태."""
    active = [t for t in tasks if t.get("state") != "Disabled"]
    out = []

    fota = [t for t in active if str(t.get("name", "")).upper().startswith("FOTA")]
    running = [t["name"] for t in fota if t.get("state") == "Running"]
    if running:
        out.append({"id": "fota", "state": "작업 중", "doing": "실행 중: " + ", ".join(running[:2])})
    elif fota:
        last = max((t.get("lastRun") or "" for t in fota), default="")
        out.append({"id": "fota", "state": "대기", "doing": "FOTA 예약 %d개 · 마지막 실행 %s" % (len(fota), hhmm(last))})

    hand = [t for t in active if "handover" in str(t.get("name", "")).lower()]
    if hand:
        if any(t.get("state") == "Running" for t in hand):
            out.append({"id": "handover", "state": "작업 중", "doing": "주간 인수인계 작성 중"})
        else:
            nxt = hand[0].get("nextRun")
            out.append({"id": "handover", "state": "대기", "doing": "다음 실행 " + (nxt[:16].replace("T", " ") if nxt else "미정")})

    failed = [t for t in active if t.get("result") not in OK_RESULTS]
    if failed:
        names = ", ".join("%s(결과 %s)" % (t["name"], t.get("result")) for t in failed[:2])
        more = " 외 %d개" % (len(failed) - 2) if len(failed) > 2 else ""
        out.append({"id": "sched", "state": "확인 필요", "doing": "마지막 실행 실패: " + names + more})
    elif active:
        out.append({"id": "sched", "state": "대기", "doing": "예약 %d개 정상" % len(active)})
    return out


def newest_mtime(path, depth, exclude, keep=3):
    """폴더 안에서 가장 최근에 바뀐 '파일'의 시각. depth 단계 아래까지 내려간다.

    폴더 자체의 시각은 쓰지 않는다(다른 프로그램이 생존 신호 파일을 만들기만 해도 바뀌기 때문).
    exclude 에 맞는 이름은 파일이든 폴더든 건너뛴다.
    하위 폴더가 많아도 가볍도록, 단계마다 가장 최근에 만들어진 폴더 keep 개만 내려간다.
    파일이 하나도 없으면 None.
    """
    import fnmatch
    newest, subdirs = None, []
    with os.scandir(path) as it:
        for e in it:
            if any(fnmatch.fnmatch(e.name.lower(), pat.lower()) for pat in exclude):
                continue
            try:
                if e.is_dir():
                    subdirs.append((e.stat().st_mtime, e.path))
                else:
                    t = e.stat().st_mtime
                    newest = t if newest is None else max(newest, t)
            except OSError:
                pass
    if depth > 0:
        subdirs.sort(reverse=True)
        for _, sub in subdirs[:keep]:
            try:
                t = newest_mtime(sub, depth - 1, exclude, keep)
            except OSError:
                continue
            if t is not None:
                newest = t if newest is None else max(newest, t)
    return newest


def agents_from_watches(watches, active_minutes, depth=2, exclude=()):
    """같은 에이전트 ID 에 폴더를 여러 개 줄 수 있다. 그중 가장 최근 변화를 쓴다."""
    order, by_id = [], {}
    for agent_id, path in watches:
        if agent_id not in by_id:
            order.append(agent_id)
            by_id[agent_id] = []
        by_id[agent_id].append(path)
    out = []
    for agent_id in order:
        newest, errors = None, []
        for path in by_id[agent_id]:
            try:
                t = newest_mtime(path, depth, exclude)
                if t is not None:
                    newest = t if newest is None else max(newest, t)
            except OSError as e:
                errors.append("%s(%s)" % (os.path.basename(path.rstrip("\\/")), e.__class__.__name__))
        if errors and newest is None:
            out.append({"id": agent_id, "state": "확인 필요", "doing": "지켜볼 폴더를 읽지 못함: " + ", ".join(errors)})
            continue
        note = (" · 못 읽은 폴더: " + ", ".join(errors)) if errors else ""
        if newest is None:
            out.append({"id": agent_id, "state": "대기", "doing": "실행 기록 없음" + note})
            continue
        age = (time.time() - newest) / 60.0
        if age <= active_minutes:
            out.append({"id": agent_id, "state": "작업 중", "doing": "실행 폴더에 %d분 전 변화%s" % (max(0, round(age)), note)})
        else:
            out.append({"id": agent_id, "state": "대기", "doing": "마지막 변화 %s 전%s" % (
                ("%d분" % age if age < 120 else "%d시간" % (age / 60)), note)})
    return out


# ---------------------------------------------------------------- 하네스 결과 (runs.db)
_RESULT_CACHE = {}  # (에이전트ID, DB경로) -> (DB 수정 시각, 결과)


def parse_result_spec(spec):
    """'에이전트ID=runs.db경로' 또는 '에이전트ID=runs.db경로?dut=a,b' 를 나눈다."""
    if "=" not in spec:
        raise ValueError("--results 는 에이전트ID=runs.db경로 형식입니다: " + spec)
    agent_id, rest = spec.split("=", 1)
    if not re.match(r"^[a-z0-9_]+$", agent_id):
        raise ValueError("에이전트 ID는 영문 소문자·숫자만 씁니다: " + agent_id)
    duts = []
    if "?dut=" in rest:
        rest, d = rest.split("?dut=", 1)
        duts = [x.strip() for x in d.split(",") if x.strip()]
    return agent_id, rest, duts


def read_last_run(db_path, duts, window=300):
    """runs.db 에서 마지막으로 끝난 실행 한 묶음을 읽는다. 읽기 전용으로만 연다.

    장비 1대가 1행이라, 가장 늦게 끝난 행과 시작 시각이 window 초 안에 있는 행을 한 묶음으로 본다.
    mode 가 live 인 행만 쓴다. 기록이 없으면 None.
    """
    import sqlite3
    from urllib.parse import quote
    uri = "file:///" + quote(os.path.abspath(db_path).replace("\\", "/"), safe="/:") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=2)
    try:
        where, params = "mode='live' AND ended_at IS NOT NULL", []
        if duts:
            where += " AND dut IN (%s)" % ",".join("?" * len(duts))
            params = list(duts)
        rows = con.execute(
            "SELECT id, started_at, ended_at, dut, product, fw_version, passed, failed, skipped, infra "
            "FROM runs WHERE " + where + " ORDER BY ended_at DESC LIMIT 60", params).fetchall()
        if not rows:
            return None
        base = rows[0][1]
        group = [r for r in rows if abs((r[1] or 0) - base) <= window]
        ids = [r[0] for r in group]
        bad = con.execute(
            "SELECT run_id, tc_id, outcome FROM tc_results WHERE outcome IN ('failed','infra') "
            "AND run_id IN (%s) ORDER BY tc_id" % ",".join("?" * len(ids)), ids).fetchall()
    finally:
        con.close()

    def n(v):
        return int(v or 0)

    passed, failed = sum(n(r[6]) for r in group), sum(n(r[7]) for r in group)
    skipped, infra = sum(n(r[8]) for r in group), sum(n(r[9]) for r in group)
    ended = datetime.fromtimestamp(max(r[2] for r in group), KST)
    started = datetime.fromtimestamp(min(r[1] for r in group), KST)
    fws = sorted({str(r[5]) for r in group if r[5]})
    head = "마지막으로 끝난 실행: %s ~ %s · %s %d대%s" % (
        started.strftime("%m-%d %H:%M"), ended.strftime("%m-%d %H:%M"),
        "/".join(sorted({str(r[4]) for r in group if r[4]})) or "?", len(group),
        (" · FW " + ", ".join(fws)) if fws else "")
    count = "실패 %d건 · 환경 문제 %d건 · 통과 %d · 건너뜀 %d" % (failed, infra, passed, skipped)
    lines = []
    for r in sorted(group, key=lambda x: str(x[3])):
        if not (n(r[7]) or n(r[9])):
            continue
        tcs = ["%s%s" % (b[1], "(환경)" if b[2] == "infra" else "") for b in bad if b[0] == r[0]]
        more = " 외 %d개" % (len(tcs) - 6) if len(tcs) > 6 else ""
        lines.append("%s: 실패 %d, 환경 문제 %d · %s%s" % (r[3], n(r[7]), n(r[9]), ", ".join(tcs[:6]), more))
    return {"last": head + " · " + count, "lastLines": lines[:8]}


def add_results(agents, results):
    """--results 로 받은 DB 의 마지막 실행 결과를 해당 에이전트에 붙인다.

    DB 가 그대로면 다시 읽지 않는다. 읽다가 실패하면(하네스가 쓰는 순간 등) 이전 값을 그대로 둔다.
    """
    by_id = {a["id"]: a for a in agents}
    for agent_id, db_path, duts in results:
        a = by_id.get(agent_id)
        if a is None:
            a = {"id": agent_id, "state": "대기", "doing": "실행 폴더는 지켜보지 않음"}
            agents.append(a)
            by_id[agent_id] = a
        key = (agent_id, db_path)
        cached = _RESULT_CACHE.get(key)
        try:
            mtime = os.stat(db_path).st_mtime
            if cached is None or cached[0] != mtime:
                cached = (mtime, read_last_run(db_path, duts))
                _RESULT_CACHE[key] = cached
            res = cached[1]
            if res is None:
                a["last"] = "끝난 실행 기록 없음"
            else:
                a.update(res)
        except Exception as e:  # 결과를 못 읽어도 상태 수집은 계속한다
            if cached and cached[1]:
                a.update(cached[1])
                a["last"] += " (결과 DB 를 지금 못 읽어 이전 값)"
            else:
                a["last"] = "결과 DB 를 읽지 못함: " + e.__class__.__name__


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def collect(args, watches, results=()):
    if args.tasks_json:  # 시험용: 작업 목록을 파일에서 읽는다
        with open(args.tasks_json, encoding="utf-8-sig") as f:
            tasks = json.load(f)
    else:
        tasks = query_tasks(args.pattern)
    agents = agents_from_tasks(tasks) + agents_from_watches(
        watches, args.active_minutes, args.depth, args.exclude or DEFAULT_EXCLUDE)
    add_results(agents, results)
    stamp = now_iso()
    for a in agents:
        a["updatedAt"] = stamp
    return {"pc": args.pc, "heartbeatAt": stamp, "agents": agents}


def main():
    ap = argparse.ArgumentParser(description="에이전트 상태 수집기")
    ap.add_argument("--pc", required=True, choices=["company", "rack"])
    ap.add_argument("--base", default=os.environ.get("QA_REVIEW_BASE", DEFAULT_BASE), help="검토함 폴더")
    ap.add_argument("--interval", type=int, default=60, help="다시 쓰는 간격(초)")
    ap.add_argument("--pattern", default=TASK_PATTERN, help="볼 예약 작업 이름(정규식)")
    ap.add_argument("--watch", action="append", default=[], metavar="에이전트ID=폴더",
                    help="폴더에 최근 변화가 있으면 그 에이전트를 '작업 중'으로 본다")
    ap.add_argument("--active-minutes", type=float, default=10)
    ap.add_argument("--depth", type=int, default=2, help="지켜볼 폴더에서 몇 단계 아래까지 볼지 (기본 2)")
    ap.add_argument("--exclude", action="append", default=[], metavar="이름패턴",
                    help="변화로 치지 않을 파일·폴더 이름. 주면 기본값(*.alive, *continuous*)을 대신한다")
    ap.add_argument("--results", action="append", default=[], metavar="에이전트ID=runs.db경로[?dut=a,b]",
                    help="하네스 runs.db 에서 마지막으로 끝난 실행 결과를 읽어 그 에이전트에 붙인다(읽기 전용)")
    ap.add_argument("--once", action="store_true", help="한 번만 쓰고 결과를 출력")
    ap.add_argument("--tasks-json", help=argparse.SUPPRESS)
    args = ap.parse_args()

    watches = []
    for w in args.watch:
        if "=" not in w:
            print("--watch 는 에이전트ID=폴더 형식입니다: " + w)
            return 2
        k, v = w.split("=", 1)
        if not re.match(r"^[a-z0-9_]+$", k):
            print("에이전트 ID는 영문 소문자·숫자만 씁니다: " + k)
            return 2
        watches.append((k, v))

    results = []
    for r in args.results:
        try:
            results.append(parse_result_spec(r))
        except ValueError as e:
            print(e)
            return 2

    status_dir = os.path.join(args.base.rstrip("\\/"), "status")
    if not os.path.isdir(status_dir):
        print("status 폴더를 찾지 못했습니다: " + status_dir)
        return 2
    target = os.path.join(status_dir, args.pc + ".json")

    while True:
        try:
            data = collect(args, watches, results)
            write_atomic(target, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            if args.once:
                print(json.dumps(data, ensure_ascii=False, indent=2))
                return 0
        except Exception as e:  # 한 번 실패해도 다음 주기에 다시 시도한다
            print("%s 수집 실패: %s: %s" % (now_iso(), type(e).__name__, e))
            if args.once:
                return 1
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
