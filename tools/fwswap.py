# -*- coding: utf-8 -*-
"""CRX3212-674 검증1 용. 랙 crx3212/trx3208/vmc8pro 상태 백업 + SD program 폴더 방식 FW 설치.
x205.py 의 Console(연속 로그 읽기 + 입력 소켓 쓰기)을 그대로 쓴다. 비밀번호는 출력하지 않는다.

  python fwswap.py backup vmc8pro
  python fwswap.py install vmc8pro VMC8PRO_X674.1.img
"""
import functools
import http.server
import json
import re
import socketserver
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, r"C:\Users\HW-RACK\Desktop\새 폴더\xvm205_auto")
import x205  # noqa: E402

HERE = Path(__file__).resolve().parent
DUTS = {  # 이름: (연속 로그 폴더, 입력 소켓 포트, 이미지 이름 머리)
    "vmc8pro": ("VMC8PRO", 17007, "VMC8PRO_"),
    "crx3212": ("CRX3212", 17008, "CRX3212_"),
    "trx3208": ("TRX3208", 17006, "TRX3208_"),
}
PC_IP, HTTP_PORT = "", 8797
SD, TMP = "/mnt/mmc0", ".v674_dl.tmp"
INI = "/mnt/user0/config/setting.ini"
BAK = f"{SD}/v674_setting_backup.ini"
say = x205.say


def console(name):
    folder, port, _ = DUTS[name]
    x205.LOG_BASE = Path(r"C:\Users\HW-RACK\Desktop\log") / folder / "continuous"
    x205.CTRL_PORT = port
    con = x205.Console()
    con.open()
    return con


def state(con):
    out = con.sh(f"cat /version; md5sum {INI}; wc -l {INI}; ls -1 {SD}/program 2>&1 | cat; "
                 f"df -m {SD} | tail -1; cat /proc/cmdline", 30) or []
    return out


CFG_DIRS = ("/mnt/user0/config", "/mnt/user0")
RE_LS = re.compile(r"^(/mnt/user0\S*) (\S+)$")


def config_files(con):
    """설정 폴더 두 곳의 파일 이름 목록 ('폴더 이름' 형식, 정렬). UART 글자 빠짐으로 엉뚱한 이름의 파일이
    생겼는지 원복 때 비교하려고 쓴다. 백업 때 SD 에 만드는 사본과 하네스 임시 파일은 다른 폴더라 여기 안 잡힌다."""
    cmd = "; ".join(f"for f in $(ls -A {d}); do echo {d} $f; done" for d in CFG_DIRS)
    out = con.sh(cmd, 40) or []
    return sorted({m.group(0) for t in out for m in [RE_LS.match(t.strip())] if m})


def backup(name):
    con = console(name)
    try:
        if not con.login():
            raise SystemExit("로그인 실패")
        out = state(con)
        for t in out:
            say("  ", t)
        b = con.sh(f"ls -l {BAK} 2>&1; [ -f {BAK} ] || cp {INI} {BAK}; sync; md5sum {INI} {BAK}", 30) or []
        for t in b:
            say("  ", t)
        files = config_files(con)
        for t in files:
            say("  file:", t)
        ini = con.sh(f"cat {INI}", 180) or []
        dst = HERE / "backup"
        dst.mkdir(exist_ok=True)
        (dst / f"{name}_config_files.json").write_text(
            json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "files": files}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        (dst / f"{name}_setting.ini.txt").write_text("\n".join(ini) + "\n", encoding="utf-8")
        (dst / f"{name}_state.json").write_text(
            json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "state": out, "backup": b,
                        "ini_lines": len(ini), "log": str(con.path)}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        say(f"setting.ini {len(ini)}줄 받음 -> {dst}")
    finally:
        con.close()


def install(name, img):
    if not img.startswith(DUTS[name][2]):
        raise SystemExit(f"제품이 다른 이미지: {name} <- {img}")
    src = HERE / img
    md5 = x205.md5_file(src)
    socketserver.TCPServer.allow_reuse_address = True
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(HERE))
    http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
    srv = socketserver.ThreadingTCPServer((PC_IP, HTTP_PORT), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    con = console(name)
    res = {"dut": name, "image": img, "md5": md5, "start": time.strftime("%Y-%m-%d %H:%M:%S"),
           "log": str(con.path), "ok": False}
    try:
        if not con.login():
            raise SystemExit("로그인 실패")
        res["pre"] = state(con)
        for t in res["pre"]:
            say("  pre:", t)
        con.sh(f"mkdir -p {SD}/program; rm -f {SD}/program/*.img {SD}/{TMP}; sync", 30)
        out = con.sh(f"wget -q -O - http://{PC_IP}:{HTTP_PORT}/{img} | dd of={SD}/{TMP} bs=1M "
                     f"iflag=fullblock 2>&1 | tail -1; md5sum {SD}/{TMP}", 2700) or []
        for t in out:
            say("  dl:", t)
        if not any(md5 in t for t in out):
            con.sh(f"rm -f {SD}/{TMP}; sync", 20)
            raise SystemExit("md5 불일치 또는 받기 실패 -> 설치 안 함")
        con.sh(f"mv {SD}/{TMP} {SD}/program/{img}; sync", 60)
        res["program_before"] = con.sh(f"ls -l {SD}/program", 20)
        say("reboot 보냄")
        con.read_new()
        con.send("reboot")
        lines = []
        r, _ = con.wait_for(x205.RE_LOADER, 180, collect=lines)
        say("Loader Start:", r)
        boots, t_end = 0, time.time() + 1500
        done = False
        while time.time() < t_end:          # 설치 중 재부팅이 여러 번 있을 수 있음
            r, ln = con.wait_for(x205.RE_BOOT_DONE, 60, collect=lines)
            if r == "ok":
                boots += 1
                say("BOOT 줄:", x205.Console.text(ln))
                time.sleep(25)
                more = []
                con.wait_for(x205.RE_LOADER, 20, collect=more)   # 바로 다시 재부팅하는지
                lines += more
                if not any(x205.RE_LOADER.search(x205.Console.text(m)) for m in more):
                    done = True
                    break
        res["boot_done"] = done
        key = re.compile(r"old version|new version|RecorderFWVersion|upgrade|Upgrade|UPGRADE|"
                         r"firmware|Firmware|prefix is not|checksum|Loader Start|\(LogWriter\) BOOT")
        res["key_lines"] = [ln.rstrip() for ln in lines if key.search(ln)][:200]
        for ln in res["key_lines"][:60]:
            say("  log:", ln[:200])
        time.sleep(20)
        if not con.login(timeout=90):
            res["note"] = "설치 후 로그인 실패"
            raise SystemExit("설치 후 로그인 실패")
        res["post"] = state(con)
        for t in res["post"]:
            say("  post:", t)
        res["program_left"] = con.sh(f"ls -l {SD}/program", 20)
        con.sh(f"rm -f {SD}/program/*.img; sync", 30)
        res["ok"] = done
    finally:
        res["end"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d = HERE / "results"
        d.mkdir(exist_ok=True)
        (d / f"{time.strftime('%H%M%S')}_{name}_{img}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        con.close()
        srv.shutdown()


if __name__ == "__main__":
    if sys.argv[1] == "backup":
        backup(sys.argv[2])
    elif sys.argv[1] == "install":
        install(sys.argv[2], sys.argv[3])
