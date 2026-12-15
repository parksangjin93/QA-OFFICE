# -*- coding: utf-8 -*-
r"""XVD-302 를 가짜 WebSocket 서버에 한 번 붙여 보는 시험. 끝나면 반드시 원래 설정으로 되돌린다.

    python fakews_trial.py <adb 시리얼> [관찰 초=150] [가짜 서버 옵션...]

하는 일: setting.ini 백업(md5) -> NET_URL 한 줄만 ws://127.0.0.1:<포트>/dms7ws 로 -> 재부팅 -> adb reverse -> 관찰
        -> 백업으로 되돌림(md5 대조) -> 재부팅 -> 버전·md5·실서버 접속 줄 확인
"""
import os
import re
import subprocess
import sys
import time
from datetime import datetime

ADB = r"C:\adb\adb.exe"
PORT = 18080
INI = "/mnt/user0/config/setting.ini"
BAK = "/mnt/user0/setting.ini.fakews_bak"
HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.join(os.path.dirname(HERE), "tools", "fake_dms_ws.py")


def adb(serial, *args, timeout=60):
    p = subprocess.run([ADB, "-s", serial] + list(args), capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")).replace("\r", "").strip()


def sh(serial, cmd, timeout=60):
    return adb(serial, "shell", cmd, timeout=timeout)[1]


def say(msg):
    print("%s  %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def wait_boot(serial, limit=180):
    t0 = time.time()
    time.sleep(8)
    while time.time() - t0 < limit:
        code, out = adb(serial, "shell", "cat /version 2>/dev/null | head -1", timeout=15)
        if code == 0 and "VERSION=" in out:
            return out.strip(), time.time() - t0
        time.sleep(3)
    return None, time.time() - t0


def newest_syslog(serial):
    return sh(serial, "ls -t /mnt/user0/syslog_* 2>/dev/null | head -1")


def main():
    serial = sys.argv[1]
    watch = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 150
    extra = sys.argv[3:] if len(sys.argv) > 3 else ["--ver", "7.1", "--ping-every", "10"]
    out_dir = os.path.join(r"C:\qa-bench\log", "XVD302_FAKEWS", datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir)
    say("기록 폴더 " + out_dir)

    ver0 = sh(serial, "cat /version | head -1")
    md5_0 = sh(serial, "md5sum %s" % INI).split()[0]
    lines0 = sh(serial, "wc -l < %s" % INI).strip()
    url0 = sh(serial, "grep -n '^NET_URL=' %s" % INI)
    say("시작 상태: %s, setting.ini md5 %s (%s줄), %s" % (ver0, md5_0, lines0, url0))
    if url0.count("\n") != 0 or not url0:
        say("NET_URL 줄이 정확히 한 개가 아님. 멈춤")
        return 2
    sh(serial, "cp %s %s && sync" % (INI, BAK))
    if sh(serial, "md5sum %s" % BAK).split()[0] != md5_0:
        say("백업 md5 가 다름. 멈춤")
        return 2
    say("백업 " + BAK)

    server = subprocess.Popen([sys.executable, SERVER, "--port", str(PORT), "--log", os.path.join(out_dir, "ws_events.jsonl"),
                               "--run-for", str(watch + 200)] + extra,
                              stdout=open(os.path.join(out_dir, "server_stdout.txt"), "w", encoding="utf-8"), stderr=subprocess.STDOUT)
    restored = False
    try:
        new_url = "ws://127.0.0.1:%d/dms7ws" % PORT
        sh(serial, "sed -i 's|^NET_URL=.*|NET_URL=%s|' %s && sync" % (new_url, INI))
        diff = sh(serial, "diff %s %s | grep '^[+-][^+-]'" % (BAK, INI))
        say("바뀐 줄:\n" + diff)
        changed = [x for x in diff.splitlines() if x.strip()]
        if len(changed) != 2 or new_url not in diff:
            say("바뀐 줄이 NET_URL 한 줄이 아님. 되돌리고 멈춤")
            return 2
        say("재부팅")
        adb(serial, "shell", "sync; reboot", timeout=20)
        ver, took = wait_boot(serial)
        say("부팅 %s (%.0f초)" % (ver, took))
        code, out = adb(serial, "reverse", "tcp:%d" % PORT, "tcp:%d" % PORT)
        say("adb reverse: %s %s" % (code, out or "ok"))
        say("부팅 뒤 setting.ini NET_URL: " + sh(serial, "grep '^NET_URL=' %s" % INI))
        say("%d초 관찰" % watch)
        time.sleep(watch)
        log_path = newest_syslog(serial)
        say("장비 로그 " + log_path)
        text = sh(serial, "cat %s" % log_path, timeout=120)
        with open(os.path.join(out_dir, "syslog_trial.log"), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        say("장비 로그 %d줄 저장" % text.count("\n"))
    finally:
        say("되돌리기 시작")
        for attempt in range(3):
            sh(serial, "cp %s %s && sync" % (BAK, INI))
            md5_1 = (sh(serial, "md5sum %s" % INI).split() or ["?"])[0]
            if md5_1 == md5_0:
                restored = True
                break
            time.sleep(3)
        say("되돌린 setting.ini md5 %s -> %s" % (md5_1, "같음" if restored else "다름!"))
        adb(serial, "shell", "sync; reboot", timeout=20)
        ver2, took = wait_boot(serial)
        adb(serial, "reverse", "--remove-all")
        time.sleep(45)
        md5_2 = (sh(serial, "md5sum %s" % INI).split() or ["?"])[0]
        lines2 = sh(serial, "wc -l < %s" % INI).strip()
        url2 = sh(serial, "grep -n '^NET_URL=' %s" % INI)
        log2 = newest_syslog(serial)
        ws2 = sh(serial, "grep -E 'websocket to |Dms4 url' %s | tail -3" % log2)
        say("되돌린 뒤 부팅: %s (%.0f초), md5 %s (%s), %s줄, %s" % (ver2, took, md5_2, "같음" if md5_2 == md5_0 else "다름!", lines2, url2))
        say("실서버 접속 줄:\n" + (ws2 or "(아직 없음)"))
        if md5_2 == md5_0:
            sh(serial, "rm -f %s" % BAK)
            say("백업 파일 지움")
        else:
            say("md5 가 달라 백업 파일을 남김: " + BAK)
        try:
            server.terminate()
            server.wait(timeout=10)
        except Exception:
            pass
        say("RESULT %s" % ("OK 설정 원복 확인" if md5_2 == md5_0 and ver2 == ver0 else "CHECK 원복 확인 필요"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
