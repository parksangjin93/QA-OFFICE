# -*- coding: utf-8 -*-
"""검토함의 커밋 TC(tc.md)를 FW 결함 대시보드용 데이터 파일(commit_tcs.json)로 만든다.

이 스크립트는 대시보드에 직접 올리지 않는다. 올릴 파일만 만든다.
실제 게시는 Claude 세션이 그 파일을 대시보드 아티팩트의 commit_tcs.json 으로 그대로 올린다(내용을 옮겨 적지 않는다).
코드 리뷰(review.md)는 다루지 않는다. TC 만 내보낸다.

    python dashboard_export.py --build     dashboard 폴더의 commit_tcs.json 을 다시 만들고 요약을 출력
    python dashboard_export.py --mark      방금 만든 파일에 들어간 작업을 '올림'으로 표시

--build 요약의 "new" 가 비어 있으면 새로 올릴 게 없다는 뜻이다.
파이썬 표준 라이브러리만 쓴다.
"""
import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

DEFAULT_BASE = r"\\fs2\TEAM_ds1\FW팀\박상진\검토함"
KST = timezone(timedelta(hours=9))
JIRA_BROWSE = "https://d-teg.atlassian.net/browse/"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "dashboard")
OUT_FILE = os.path.join(OUT_DIR, "commit_tcs.json")
BUILT = os.path.join(OUT_DIR, "built.json")  # 마지막으로 만든 파일에 들어간 작업 목록
CELL_SPLIT = re.compile(r"(?<!\\)\|")
COLS = ["no", "kind", "pre", "steps", "expected", "how", "camera", "restore"]
# 기대 결과를 로그/화면 판정으로 나누고 '검증1 대상' 열을 넣은 새 표(10칸)
COLS10 = ["no", "kind", "pre", "steps", "expectedLog", "expectedView", "how", "camera", "verify1", "restore"]


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_text_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def write_json_atomic(path, data):
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def clean(cell):
    return re.sub(r"<br\s*/?>", "\n", cell.replace("\\|", "|")).strip()


def parse_tc(text):
    """tc.md 의 표 행과, 표 아래 덧붙은 설명을 나눠 돌려준다. 칸 수가 안 맞는 행이 있으면 ValueError."""
    cases, notes, in_notes = [], [], False
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if s.startswith("|"):
            cells = [clean(c) for c in CELL_SPLIT.split(s.strip("|"))]
            if not re.match(r"^TC-\d+", cells[0]):
                continue  # 머리글, 구분선
            if len(cells) == len(COLS10):
                c = dict(zip(COLS10, cells))
                # 대시보드 화면은 expected 한 칸을 그린다. 두 판정을 합쳐서 같이 넣어 둔다.
                parts = [(label, c[k]) for label, k in (("로그", "expectedLog"), ("화면·사람", "expectedView"))
                         if c[k] and c[k] != "없음"]
                c["expected"] = chr(10).join("[%s] %s" % x for x in parts) or "없음"
                cases.append(c)
                continue
            if len(cells) != len(COLS):
                raise ValueError("%s 행의 칸 수가 %d개입니다(8개 또는 10개여야 함)" % (cells[0], len(cells)))
            cases.append(dict(zip(COLS, cells)))
        elif s.startswith("## "):
            in_notes = True
            notes.append(s[3:].strip())
        elif in_notes and s:
            notes.append(re.sub(r"\*\*(.+?)\*\*", r"\1", s))
    if not cases:
        raise ValueError("TC 행을 찾지 못했습니다")
    return cases, notes


def entry(job, summary, cases, notes):
    commits = job.get("commits") or []
    return {
        "summary": summary,
        "jiraUrl": JIRA_BROWSE + job["issueKey"],
        "branch": job.get("branch") or "",
        "products": ", ".join(job.get("products") or []),
        "commits": [{"sha": c.get("shortSha") or str(c.get("sha", ""))[:8], "title": c.get("title") or ""} for c in commits],
        "pipeline": {"label": ("파이프라인 %s" % job.get("pipelineId")) if job.get("pipelineId") else "파이프라인 없음",
                     "url": job.get("pipelineUrl") or ""},
        "madeAt": (job.get("tokens") or [{}])[-1].get("at") or job.get("createdAt") or "",
        "jobId": job["id"],
        "notes": notes,
        "cases": cases,
    }


def issue_summary(work_dir, key):
    try:
        with open(os.path.join(work_dir, "input_issue.md"), encoding="utf-8") as f:
            first = f.readline().strip()
        return re.sub(r"^#\s*%s\s*" % re.escape(key), "", first).strip() or key
    except OSError:
        return key


def build(base):
    """TC 가 끝난 작업 전부로 데이터 파일을 다시 만든다. 같은 일감은 가장 나중 작업이 이긴다."""
    data, new, errors, jobs = {}, [], [], []
    for path in sorted(glob.glob(os.path.join(base, "queue", "*.json"))):
        job = load_json(path)
        if not isinstance(job, dict) or (job.get("steps") or {}).get("tc") != "완료":
            continue
        work = os.path.join(base, "work", str(job.get("id")))
        try:
            with open(os.path.join(work, "tc.md"), encoding="utf-8") as f:
                cases, notes = parse_tc(f.read())
            e = entry(job, issue_summary(work, job["issueKey"]), cases, notes)
        except (OSError, ValueError, KeyError) as ex:
            errors.append({"jobId": job.get("id"), "error": "%s: %s" % (type(ex).__name__, ex)})
            continue
        old = data.get(job["issueKey"])
        if old is None or str(e["madeAt"]) >= str(old["madeAt"]):
            data[job["issueKey"]] = e
        jobs.append(job["id"])
        if job.get("dashboardSha") != job.get("sha"):
            new.append(job["id"])
    os.makedirs(OUT_DIR, exist_ok=True)
    keys = sorted(data, key=lambda k: str(data[k]["madeAt"]), reverse=True)
    body = ",\n".join("%s: %s" % (json.dumps(k), json.dumps(data[k], ensure_ascii=False)) for k in keys)
    text = "{\n" + body + "\n}\n"
    json.loads(text)  # 깨진 파일은 내보내지 않는다
    write_text_atomic(OUT_FILE, text)
    write_json_atomic(BUILT, {"jobs": jobs})
    return {"file": OUT_FILE, "bytes": len(text.encode("utf-8")), "keys": keys,
            "caseCounts": {k: len(data[k]["cases"]) for k in keys}, "new": new, "errors": errors}


def mark(base):
    built = load_json(BUILT, {"jobs": []})
    n = 0
    for job_id in built.get("jobs") or []:
        path = os.path.join(base, "queue", job_id + ".json")
        job = load_json(path)
        if not isinstance(job, dict) or job.get("dashboardSha") == job.get("sha"):
            continue
        job["dashboardSha"] = job.get("sha")
        job["dashboardAt"] = datetime.now(KST).replace(microsecond=0).isoformat()
        write_json_atomic(path, job)
        n += 1
    print("올림으로 표시: %d건" % n)
    return 0


def main():
    ap = argparse.ArgumentParser(description="커밋 TC 를 대시보드 데이터 파일로 내보내기")
    ap.add_argument("--base", default=os.environ.get("QA_REVIEW_BASE", DEFAULT_BASE))
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", action="store_true")
    g.add_argument("--mark", action="store_true")
    args = ap.parse_args()
    base = args.base.rstrip("\\/")
    if args.mark:
        return mark(base)
    print(json.dumps(build(base), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
