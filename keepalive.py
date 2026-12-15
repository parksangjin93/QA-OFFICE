# -*- coding: utf-8 -*-
r"""검토함 서버와 상태 수집기가 꺼져 있으면 다시 띄운다. 작업 스케줄러가 5분마다 돌린다(QA_KeepAlive).

    서버   : review_server.py 프로세스도, run_server.cmd 반복 창도 없으면 run_server.cmd 를 띄운다.
    수집기 : status_collector.py 프로세스도, run_collector.cmd 반복 창도 없으면 run_collector.cmd 를 띄운다.

떠 있는 것은 건드리지 않는다. 아무것도 죽이지 않는다. 다시 띄웠을 때만 기록을 남긴다.

    python keepalive.py            한 번 확인
    python keepalive.py --dry-run  띄우지 않고 상태만 출력
"""
import os
import subprocess
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(os.path.expanduser("~"), ".qa-verify", "keepalive.log")
TARGETS = (
    ("서버", ("review_server.py", "run_server.cmd"), "run_server.cmd"),
    ("수집기", ("status_collector.py", "run_collector.cmd"), "run_collector.cmd"),
)
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def command_lines():
    """떠 있는 프로세스의 명령줄 목록. 못 읽으면 None (그때는 아무것도 띄우지 않는다)."""
    ps = "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | ForEach-Object { $_.CommandLine }"
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, timeout=90, creationflags=NOWIN)
    except Exception:
        return None
    if p.returncode != 0:
        return None
    return p.stdout.decode("utf-8", "replace").splitlines()


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s\t%s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def main():
    dry = "--dry-run" in sys.argv
    lines = command_lines()
    if lines is None:
        log("프로세스 목록을 읽지 못해 이번에는 건너뜀")
        print("프로세스 목록을 읽지 못함")
        return 1
    # 이 스크립트 자신과 시험용 서버(--port)는 세지 않는다
    lines = [x for x in lines if "keepalive.py" not in x and "--port" not in x and "Get-CimInstance" not in x]
    for label, marks, cmd in TARGETS:
        alive = [m for m in marks if any(m in x for x in lines)]
        if alive:
            print("%s: 떠 있음 (%s)" % (label, ", ".join(alive)))
            continue
        path = os.path.join(HERE, cmd)
        if not os.path.isfile(path):
            log("%s 꺼져 있음. %s 이 없어 띄우지 못함" % (label, cmd))
            print("%s: 꺼져 있음, %s 없음" % (label, cmd))
            continue
        if dry:
            print("%s: 꺼져 있음 (dry-run 이라 띄우지 않음)" % label)
            continue
        try:
            # start /min: 최소화된 새 창으로 띄우고 바로 돌아온다. 시작프로그램 바로가기와 같은 방식이다.
            subprocess.Popen('start "QA %s" /min "%s"' % (cmd, path), shell=True, cwd=HERE, creationflags=NOWIN)
            log("%s 꺼져 있어 다시 띄움 (%s)" % (label, cmd))
            print("%s: 꺼져 있어 다시 띄움" % label)
        except OSError as e:
            log("%s 를 띄우지 못함: %s" % (label, e))
            print("%s: 띄우지 못함 %s" % (label, e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
