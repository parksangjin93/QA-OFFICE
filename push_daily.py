# -*- coding: utf-8 -*-
r"""하루 한 번(17:00) 이 저장소의 커밋을 GitHub 로 올린다. 작업 스케줄러 QA_GitPush 가 돌린다.

- 이미 커밋된 것만 올린다. 커밋을 만들지 않고, 커밋 안 된 변경은 건드리지 않는다.
- main 브랜치에서, 원격보다 앞선 커밋이 있을 때만 올린다. 강제 푸시는 하지 않는다.
- 올릴 내용에 토큰처럼 보이는 문자열이 있으면 올리지 않고 기록만 남긴다.

    python push_daily.py            점검 후 푸시
    python push_daily.py --dry-run  점검만 하고 올리지 않는다

기록: ~\.qa-verify\push_daily.log
"""
import os
import re
import subprocess
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(os.path.expanduser("~"), ".qa-verify", "push_daily.log")
REMOTE, BRANCH = "origin", "main"
EXPECT_URL = "github.com/parksangjin93/QA-OFFICE"
SECRET = re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}|glpat-[A-Za-z0-9_\-]{15,}|ATATT[A-Za-z0-9_\-=]{20,}|gh[pousr]_[A-Za-z0-9]{30,}"
                    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def git(*args, timeout=120):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")     # 로그인 창을 기다리며 멈추지 않게
    p = subprocess.run(["git"] + list(args), cwd=HERE, capture_output=True, timeout=timeout, env=env, creationflags=NOWIN)
    return p.returncode, p.stdout.decode("utf-8", "replace").strip(), p.stderr.decode("utf-8", "replace").strip()


def log(msg):
    line = "%s\t%s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def main():
    dry = "--dry-run" in sys.argv
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    code, url, _ = git("remote", "get-url", REMOTE)
    if code or EXPECT_URL.lower() not in url.lower():
        log("올리지 않음: 원격 주소가 예상과 다름")
        return 2
    code, cur, _ = git("rev-parse", "--abbrev-ref", "HEAD")
    if cur != BRANCH:
        log("올리지 않음: 지금 브랜치가 %s 가 아님 (%s)" % (BRANCH, cur))
        return 2
    code, _, err = git("fetch", REMOTE, BRANCH)
    if code:
        log("올리지 않음: 원격을 읽지 못함 (%s)" % err[-160:])
        return 1
    rng = "%s/%s..HEAD" % (REMOTE, BRANCH)
    _, ahead, _ = git("rev-list", "--count", rng)
    _, behind, _ = git("rev-list", "--count", "HEAD..%s/%s" % (REMOTE, BRANCH))
    if behind not in ("", "0"):
        log("올리지 않음: 원격에 여기 없는 커밋이 %s개 있음. 사람이 확인해야 함" % behind)
        return 2
    if ahead in ("", "0"):
        log("올릴 커밋 없음")
        return 0
    _, diff, _ = git("diff", rng, timeout=300)
    added = [x for x in diff.splitlines() if x.startswith("+") and not x.startswith("+++")]
    hits = sum(1 for x in added if SECRET.search(x))
    if hits:
        log("올리지 않음: 올릴 내용에 토큰처럼 보이는 줄이 %d개 있음. 사람이 확인해야 함" % hits)
        return 2
    _, dirty, _ = git("status", "--porcelain")
    note = " (커밋 안 된 변경 %d개는 그대로 둠)" % len(dirty.splitlines()) if dirty else ""
    _, heads, _ = git("log", "--oneline", rng)
    if dry:
        log("점검만: 올릴 커밋 %s개%s" % (ahead, note))
        print(heads)
        return 0
    code, _, err = git("push", REMOTE, BRANCH, timeout=300)
    if code:
        log("푸시 실패: %s" % err[-200:])
        return 1
    _, head, _ = git("rev-parse", "--short", "HEAD")
    log("푸시함: 커밋 %s개, 끝 %s%s" % (ahead, head, note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
