# -*- coding: utf-8 -*-
"""QA 오피스 - 커밋 감시.

대상 브랜치에 새 푸시(빌드 파이프라인)가 생기면 검토함의 queue 폴더에 작업 파일을 하나 만든다.
GitLab 에는 읽기만 한다. Claude 를 부르지 않는다(토큰을 쓰지 않는다).

  python commit_watcher.py                 새 푸시만 처리 (처음 실행이면 기준점만 잡고 끝)
  python commit_watcher.py --dry-run       파일을 쓰지 않고 만들 내용만 출력
  python commit_watcher.py --backfill 3    처음 실행일 때 최근 3개 푸시를 새 것으로 취급
"""
import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ROOT = r"\\fs2\TEAM_ds1\FW팀\박상진\검토함"
GITLAB_CONFIG = os.path.join(os.path.expanduser("~"), ".claude", "skills", "gitlab-smartets", "config.local.json")
FINISHED = ("success", "failed", "canceled", "skipped", "manual")


LOG_PATH = None


def log(msg):
    """화면과 로그 파일에 같이 남긴다. 창 없이(pythonw) 돌 때는 로그 파일만 남는다."""
    print(msg)
    if LOG_PATH:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
        except OSError:
            pass


def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


class GitLab:
    def __init__(self):
        cfg = load_json(GITLAB_CONFIG)
        self.base = cfg["baseUrl"].rstrip("/")
        self.token = cfg["token"]
        if not self.token:
            raise SystemExit("GitLab 토큰이 비어 있습니다: " + GITLAB_CONFIG)

    def get(self, path, **query):
        url = self.base + "/api/v4" + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, headers={"PRIVATE-TOKEN": self.token})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))


def issue_keys(text, projects):
    found = []
    for m in re.finditer(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]+)-(\d+)(?![A-Za-z0-9])", text or ""):
        if m.group(1) in projects:
            key = m.group(1) + "-" + m.group(2)
            if key not in found:
                found.append(key)
    return found


def build_jobs(gl, pid, target, pipe, prev_sha, projects):
    """푸시 하나를 일감별 작업으로 나눈다.

    커밋의 대표 일감은 커밋 메시지에 가장 먼저 나온 일감 번호다. 나머지는 relatedKeys 에 남긴다.
    일감 번호가 없는 커밋은 '리뷰만' 작업 하나로 묶는다.
    """
    sha = pipe["sha"]
    if prev_sha:
        cmp_ = gl.get("/projects/%s/repository/compare" % pid, **{"from": prev_sha, "to": sha})
        raw = cmp_.get("commits", [])
    else:
        raw = [gl.get("/projects/%s/repository/commits/%s" % (pid, sha))]
    groups = {}  # 대표 일감(없으면 None) -> 커밋 목록
    for c in raw:
        keys = issue_keys((c.get("title") or "") + "\n" + (c.get("message") or ""), projects)
        groups.setdefault(keys[0] if keys else None, []).append({
            "sha": c["id"], "shortSha": c["short_id"], "title": c.get("title"),
            "author": c.get("author_name"), "date": c.get("committed_date"), "issueKeys": keys,
        })
    builds = []
    # 파이프라인이 없는 브랜치(watch: commits)는 빌드 목록이 없다.
    for j in (gl.get("/projects/%s/pipelines/%s/jobs" % (pid, pipe["id"]), per_page=50) if pipe["id"] else []):
        arts = [a for a in j.get("artifacts", []) if a.get("file_type") == "archive"]
        if "build" not in j["name"]:
            continue
        builds.append({
            "jobId": j["id"], "name": j["name"], "status": j["status"],
            "artifact": arts[0]["filename"] if arts else None,
            "artifactSize": arts[0]["size"] if arts else None,
        })
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    jobs = []
    for key, commits in groups.items():
        related = []
        for c in commits:
            for k in c["issueKeys"]:
                if k != key and k not in related:
                    related.append(k)
        jobs.append({
            "id": "%s_%s_%s" % (target["branch"], sha[:8], key or "no-issue"),
            "issueKey": key,
            "relatedKeys": related,
            "config": target["config"],
            "branch": target["branch"],
            "project": target["project"],
            "products": target["products"],
            "sha": sha,
            "prevSha": prev_sha,
            "pipelineId": pipe["id"],
            "pipelineStatus": pipe["status"],
            "pipelineUrl": pipe.get("web_url"),
            "builds": builds,
            "commits": commits,
            # 일감 번호가 없으면 리뷰까지만 하고 멈춘다.
            "mode": "검증" if key else "리뷰만",
            "steps": {"review": "대기", "tc": "대기", "verify1": "대기", "verify2": "대기"},
            "state": "대기",
            "createdAt": now,
        })
    return jobs


def watch_commits(gl, pid, t, state, projects, args, queue_dir):
    """빌드 파이프라인이 없는 브랜치용(watch: commits). 브랜치 끝 커밋이 바뀌면 작업을 만든다."""
    br = gl.get("/projects/%s/repository/branches/%s" % (pid, urllib.parse.quote(t["branch"], safe="")))
    head = br["commit"]["id"]
    st = state.get(t["branch"])
    if st is None:
        state[t["branch"]] = {"lastPipelineId": 0, "lastSha": head}
        log("[%s] 처음 실행(커밋 감시). 기준점 = %s" % (t["branch"], head[:8]))
        return 0
    if head == st["lastSha"]:
        return 0
    made = 0
    pipe = {"id": 0, "sha": head, "status": "없음", "web_url": None}
    for job in build_jobs(gl, pid, t, pipe, st["lastSha"], projects):
        log("[%s] 커밋 %s  일감 %s  커밋 %d개  관련 %s  -> %s" % (
            t["branch"], job["sha"][:8], job["issueKey"] or "없음", len(job["commits"]),
            ",".join(job["relatedKeys"]) or "-", job["mode"]))
        if args.verbose:
            log(json.dumps(job, ensure_ascii=False, indent=2))
        if not args.dry_run:
            os.makedirs(queue_dir, exist_ok=True)
            write_json_atomic(os.path.join(queue_dir, job["id"] + ".json"), job)
        made += 1
    state[t["branch"]] = {"lastPipelineId": 0, "lastSha": head}
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--backfill", type=int, default=0)
    ap.add_argument("--verbose", action="store_true", help="작업 파일 내용을 그대로 출력")
    args = ap.parse_args()

    if not os.path.isdir(os.path.join(args.root, "status")):
        # 공유 폴더가 안 보일 때 '처음 실행'으로 착각해 기준점을 다시 잡지 않도록 여기서 멈춘다.
        log("검토함 폴더에 접근할 수 없음: " + args.root)
        return 1
    if not args.dry_run:
        global LOG_PATH
        os.makedirs(os.path.join(args.root, "log"), exist_ok=True)
        LOG_PATH = os.path.join(args.root, "log", "commit_watcher.log")
    conf = load_json(os.path.join(HERE, "watch_targets.json"))
    projects = set(conf["jiraProjects"])
    queue_dir = os.path.join(args.root, "queue")
    state_path = os.path.join(args.root, "status", "commit_watcher.json")
    state = load_json(state_path) if os.path.exists(state_path) else {}
    gl = GitLab()
    made = 0

    for t in conf["targets"]:
        if not t.get("enabled", True):
            continue
        pid = urllib.parse.quote(t["project"], safe="")
        if t.get("watch") == "commits":
            made += watch_commits(gl, pid, t, state, projects, args, queue_dir)
            continue
        pipes = gl.get("/projects/%s/pipelines" % pid, ref=t["branch"], source="push", per_page=30)
        pipes.sort(key=lambda p: p["id"])
        st = state.get(t["branch"])
        if st is None:
            if not pipes:
                log("[%s] 파이프라인 없음" % t["branch"])
                continue
            n = min(args.backfill, len(pipes) - 1)
            base = pipes[-1 - n]
            st = {"lastPipelineId": base["id"], "lastSha": base["sha"]}
            log("[%s] 처음 실행. 기준점 = 파이프라인 %s (%s)" % (t["branch"], base["id"], base["sha"][:8]))
        for p in pipes:
            if p["id"] <= st["lastPipelineId"]:
                continue
            # 2026-12-18: 파이프라인이 끝나길 기다리지 않는다. 리뷰·TC 는 diff 만 보고, 검증1 의 빌드는 따로 찾는다.
            # (XVD 는 gtest 때문에 파이프라인이 20~70분 걸려 등록이 그만큼 늦었다.) pipelineStatus 는 등록 시점의 값이다.
            for job in build_jobs(gl, pid, t, p, st["lastSha"], projects):
                log("[%s] 푸시 %s  일감 %s  커밋 %d개  관련 %s  -> %s  (파이프라인 %s)" % (
                    t["branch"], job["sha"][:8], job["issueKey"] or "없음", len(job["commits"]),
                    ",".join(job["relatedKeys"]) or "-", job["mode"], p["status"]))
                if args.verbose:
                    log(json.dumps(job, ensure_ascii=False, indent=2))
                if not args.dry_run:
                    os.makedirs(queue_dir, exist_ok=True)
                    write_json_atomic(os.path.join(queue_dir, job["id"] + ".json"), job)
                made += 1
            st = {"lastPipelineId": p["id"], "lastSha": p["sha"]}
        state[t["branch"]] = st

    if not args.dry_run:
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        write_json_atomic(state_path, state)
    # 새 작업이 없는 실행은 로그 파일에 남기지 않는다(2분마다 한 줄씩 쌓이는 것을 막는다).
    (log if made else print)("작업 %d건%s" % (made, " (모의 실행, 파일 안 씀)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.URLError as e:
        log("GitLab 접속 실패: %s" % e)
        sys.exit(1)
