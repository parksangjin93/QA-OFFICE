# -*- coding: utf-8 -*-
"""회사 PC 용 FW 교체 도구. 랙 fwswap.py 와 같은 방식(SD program 폴더 + 재부팅)을 CoTerm 콘솔로 한다.

  python bench_fwswap.py state   <장비>              읽기만: 버전, setting.ini md5·줄 수, 설정 폴더 목록, SD 여유
  python bench_fwswap.py backup  <장비>              상태 + setting.ini 사본(SD, PC)과 설정 폴더 목록을 backup\\ 에 남긴다
  python bench_fwswap.py install <장비> <이미지 경로>  이미지를 PC 에서 HTTP 로 띄우고 장비가 받아 설치. md5 가 다르면 설치 안 함
  python bench_fwswap.py check   <장비>              backup 때와 비교(버전 빼고): setting.ini md5·줄 수, 설정 폴더 목록

장비는 회사망(eth0)으로 PC 의 HTTP(8797) 에서 받는다. PC 주소는 장비와 같은 망의 주소를 자동으로 고른다.
이미지 이름은 제품 이름으로 시작해야 한다. 한 번에 한 대만 한다. 비밀번호는 출력하지 않는다.
"""
import functools
import hashlib
import http.server
import ipaddress
import json
import re
import shutil
import socket
import socketserver
import sys
import threading
import time
from pathlib import Path

from coterm_console import CotermConsole, say

HERE = Path(__file__).resolve().parent
STAGE = HERE / "stage"
BACKUP = HERE / "backup"
RESULTS = HERE / "results"
PREFIX = {"crx3212": "CRX3212_", "trx3208": "TRX3208_", "vmc8pro": "VMC8PRO_"}
HTTP_PORT = 8797
SD, TMP = "/mnt/mmc0", ".bench_dl.tmp"
INI = "/mnt/user0/config/setting.ini"
BAK = f"{SD}/bench_setting_backup.ini"
CFG_DIRS = ("/mnt/user0/config", "/mnt/user0")
RE_LOADER = re.compile(r"Loader Start")
RE_BOOT_DONE = re.compile(r"\(LogWriter\) BOOT")


def md5_file(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def console(name):
    con = CotermConsole(name)
    con.open()
    if not con.login():
        con.close()
        raise SystemExit(f"{name} 로그인 실패")
    return con


def state(con):
    out = con.sh(f"cat /version; md5sum {INI}; wc -l < {INI}; df -m {SD} | tail -1", 30) or []
    d = {"version": "", "md5": "", "lines": "", "sd": ""}
    for t in out:
        if t.startswith("VERSION="):
            d["version"] = t.split("=", 1)[1].strip()
        elif t.endswith(INI):
            d["md5"] = t.split()[0]
        elif t.strip().isdigit():
            d["lines"] = t.strip()
        elif SD in t:
            d["sd"] = t.strip()
    d["files"] = config_files(con)
    return d


def config_files(con):
    cmd = "; ".join(f"for f in $(ls -A {x}); do echo {x} $f; done" for x in CFG_DIRS)
    out = con.sh(cmd, 40) or []
    rx = re.compile(r"^(/mnt/user0\S*) (\S+)$")
    return sorted({m.group(0) for t in out for m in [rx.match(t.strip())] if m})


def pc_ip_for(con) -> str:
    """장비 eth0 주소와 같은 망에 있는 PC 주소."""
    out = con.sh("ip -4 -o addr show eth0 | awk '{print $4}'", 20) or []
    dev = next((t.strip() for t in out if "/" in t), "")
    if not dev:
        raise SystemExit("장비 eth0 주소를 못 읽음 (LAN 연결 확인)")
    net = ipaddress.ip_interface(dev).network
    for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
        ip = info[4][0]
        if ipaddress.ip_address(ip) in net:
            return ip
    raise SystemExit(f"장비 망 {net} 에 있는 PC 주소가 없음")


def save(name, kind, data):
    BACKUP.mkdir(exist_ok=True)
    (BACKUP / f"{name}_{kind}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_state(name):
    con = console(name)
    try:
        d = state(con)
        print(json.dumps(d, ensure_ascii=False, indent=2))
    finally:
        con.close()


def cmd_backup(name):
    con = console(name)
    try:
        d = state(con)
        b = con.sh(f"[ -f {BAK} ] || cp {INI} {BAK}; sync; md5sum {BAK}", 30) or []
        ini = con.sh(f"cat {INI}", 180) or []
        d["sd_backup"] = b
        d["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d["ini_lines_read"] = len(ini)
        save(name, "state", d)
        (BACKUP / f"{name}_setting.ini.txt").write_text("\n".join(ini) + "\n", encoding="utf-8")
        say(f"백업: 버전 {d['version']}, md5 {d['md5']}, {d['lines']}줄, 설정 파일 {len(d['files'])}개 -> {BACKUP}")
    finally:
        con.close()


def cmd_check(name):
    """backup 때와 비교. 버전은 보지 않는다(시험 중에는 커밋 빌드라 다르다). 원복 뒤 버전은 따로 본다."""
    ref = json.loads((BACKUP / f"{name}_state.json").read_text(encoding="utf-8"))
    con = console(name)
    try:
        d = state(con)
    finally:
        con.close()
    diff = []
    if d["md5"] != ref["md5"]:
        diff.append(f"setting.ini md5 {ref['md5']} -> {d['md5']}")
    if d["lines"] != ref["lines"]:
        diff.append(f"줄 수 {ref['lines']} -> {d['lines']}")
    new = sorted(set(d["files"]) - set(ref["files"]))
    gone = sorted(set(ref["files"]) - set(d["files"]))
    if new:
        diff.append("새로 생긴 파일: " + ", ".join(new))
    if gone:
        diff.append("없어진 파일: " + ", ".join(gone))
    say(f"버전: 백업 때 {ref['version']}, 지금 {d['version']}")
    print("RESULT", "OK" if not diff else "DIFF", "| " + " / ".join(diff) if diff else "")
    return not diff


def cmd_install(name, img_path):
    src = Path(img_path)
    if not src.name.upper().startswith(PREFIX[name]):
        raise SystemExit(f"제품이 다른 이미지: {name} <- {src.name}")
    STAGE.mkdir(exist_ok=True)
    for old in STAGE.glob("*.img"):
        old.unlink()
    dst = STAGE / src.name
    shutil.copyfile(src, dst)
    md5 = md5_file(dst)
    if md5 != md5_file(src):
        raise SystemExit("복사한 이미지 md5 가 원본과 다름")
    img = src.name
    con = console(name)
    res = {"dut": name, "image": str(src), "md5": md5, "start": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": False}
    srv = None
    try:
        pc = pc_ip_for(con)
        socketserver.TCPServer.allow_reuse_address = True
        h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(STAGE))
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        srv = socketserver.ThreadingTCPServer(("0.0.0.0", HTTP_PORT), h)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        res["pre"] = state(con)
        say("설치 전:", res["pre"]["version"], res["pre"]["md5"])
        con.sh(f"mkdir -p {SD}/program; rm -f {SD}/program/*.img {SD}/{TMP}; sync", 30)
        out = con.sh(f"wget -q -O - http://{pc}:{HTTP_PORT}/{img} | dd of={SD}/{TMP} bs=1M 2>&1 | tail -1; "
                     f"md5sum {SD}/{TMP}", 2700) or []
        for t in out:
            say("  받기:", t)
        if not any(md5 in t for t in out):
            con.sh(f"rm -f {SD}/{TMP}; sync", 20)
            raise SystemExit("md5 불일치 또는 받기 실패 -> 설치 안 함 (장비는 그대로)")
        con.sh(f"mv {SD}/{TMP} {SD}/program/{img}; sync", 60)
        say("reboot 보냄")
        con.read_new()
        con.send("reboot")
        lines = []
        r, _ = con.wait_for(RE_LOADER, 180, collect=lines)
        say("Loader Start:", r)
        done, t_end = False, time.time() + 1500
        while time.time() < t_end:              # 설치 중 재부팅이 여러 번 있을 수 있다
            r, ln = con.wait_for(RE_BOOT_DONE, 60, collect=lines)
            if r == "ok":
                time.sleep(25)
                more = []
                con.wait_for(RE_LOADER, 20, collect=more)
                lines += more
                if not any(RE_LOADER.search(con.text(m)) for m in more):
                    done = True
                    break
        key = re.compile(r"old version|new version|RecorderFWVersion|upgrade|Upgrade|UPGRADE|prefix is not|"
                         r"checksum|Loader Start|\(LogWriter\) BOOT")
        res["key_lines"] = [con.text(x) for x in lines if key.search(con.text(x))][:200]
        for t in res["key_lines"][:40]:
            say("  log:", t[:160])
        time.sleep(15)
        if not con.login(timeout=120):
            raise SystemExit("설치 후 로그인 실패")
        res["post"] = state(con)
        say("설치 후:", res["post"]["version"], res["post"]["md5"])
        con.sh(f"rm -f {SD}/program/*.img; sync", 30)
        res["ok"] = done
        print("RESULT", "OK" if done else "FAIL", res["post"]["version"])
    finally:
        res["end"] = time.strftime("%Y-%m-%d %H:%M:%S")
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / f"{time.strftime('%Y%m%d-%H%M%S')}_{name}_{img}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        con.close()
        if srv:
            srv.shutdown()


if __name__ == "__main__":
    act, name = sys.argv[1], sys.argv[2]
    if name not in PREFIX:
        raise SystemExit(f"FW 교체 대상 장비가 아님: {name} (가능: {', '.join(PREFIX)})")
    {"state": lambda: cmd_state(name), "backup": lambda: cmd_backup(name),
     "check": lambda: sys.exit(0 if cmd_check(name) else 1),
     "install": lambda: cmd_install(name, sys.argv[3])}[act]()
