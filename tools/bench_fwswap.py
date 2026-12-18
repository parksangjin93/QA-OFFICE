# -*- coding: utf-8 -*-
"""회사 PC 용 FW 교체 도구. 랙 fwswap.py 와 같은 방식(SD program 폴더 + 재부팅)을 CoTerm 콘솔로 한다.

  python bench_fwswap.py state   <장비>              읽기만: 버전, setting.ini md5·줄 수, 설정 폴더 목록, SD 여유
  python bench_fwswap.py backup  <장비>              상태 + setting.ini 사본(SD, PC)과 설정 폴더 목록을 backup\\ 에 남긴다
  python bench_fwswap.py install <장비> <이미지 경로>  이미지를 PC 에서 HTTP 로 띄우고 장비가 받아 설치. md5 가 다르면 설치 안 함
  python bench_fwswap.py check   <장비>              backup 때와 비교(버전 빼고): setting.ini md5·줄 수, 설정 폴더 목록

장비는 회사망(eth0, IX3000 은 WiFi wlan0)으로 PC 의 HTTP(8797) 에서 받는다. PC 주소는 장비와 같은 망의 주소를 자동으로 고른다.
이미지 이름은 제품 이름으로 시작해야 한다. 한 번에 한 대만 한다. 비밀번호는 출력하지 않는다.
"""
import functools
import hashlib
import http.server
import ipaddress
import msvcrt
import tempfile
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
PREFIX = {"crx3212": "CRX3212_", "trx3208": "TRX3208_", "vmc8pro": "VMC8PRO_", "ix3000": "IX3000_", "xvm508": "XVM508_"}
# 장비가 PC 에서 이미지를 받을 때 쓰는 망. IX3000 은 유선 LAN 이 없어 사내 WiFi(wlan0)로 받는다(2026-12-14).
IFACE = {"ix3000": "wlan0"}
# IX3000: 이미지를 program 폴더에 두고 재부팅하면, 부팅한 앱이 "is suitable file" 로 알아보고 스스로
# fw_setenv ota_upgrade_status 1 을 실행한 뒤 다시 재부팅해서 U-Boot 이 설치한다(2026-10-23 로그의 수동 설치 순서).
# remove_fw 표시를 같이 두면 앱이 설치하지 않고 이미지를 지운다. 도구가 환경변수만 직접 넣어도 U-Boot 은 "no fw file" 로 건너뛴다
# (둘 다 2026-12-14 에 해 보고 실패). 그래서 이미지 말고는 아무것도 두지 않는다.
REMOVE_MARK = set()
PRE_REBOOT = {}
# 설치가 실제로 돌았다는 로그. 이게 없으면 버전이 같아 보여도 실패로 본다.
UPGRADE_PROOF = {"ix3000": "fw upgrade succeed"}   # "start fw upgrade" 줄은 줄바꿈 문자 때문에 추려지지 않는다
HTTP_PORT = 8797
SD, TMP = "/mnt/mmc0", ".bench_dl.tmp"
INI = "/mnt/user0/config/setting.ini"
BAK = f"{SD}/bench_setting_backup.ini"
CFG_DIRS = ("/mnt/user0/config", "/mnt/user0")
RE_LOADER = re.compile(r"Loader Start|U-Boot 20")   # IX3000 은 U-Boot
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
    """장비의 그 망 주소(기본 eth0, IX3000 은 wlan0)와 같은 망에 있는 PC 주소."""
    ifc = IFACE.get(con.name, "eth0")
    out = con.sh(f"ifconfig {ifc} | grep 'inet addr'", 20) or []
    m = next((m for t in out for m in [re.search(r"inet addr:(\S+).*Mask:(\S+)", t)] if m), None)
    if not m:
        raise SystemExit(f"장비 {ifc} 주소를 못 읽음 ({'WiFi' if ifc.startswith('wlan') else 'LAN'} 연결 확인)")
    net = ipaddress.ip_interface(f"{m.group(1)}/{m.group(2)}").network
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


class TransferLock:
    """FW 전송은 한 번에 한 장비만 한다(HTTP 포트와 stage 폴더가 하나라서). 다른 장비의 전송이 끝날 때까지 기다린다.
    2026-12-18 검증1 을 여러 장비로 동시에 돌리게 되면서 넣었다. OS 파일 잠금이라 프로세스가 죽으면 저절로 풀린다."""
    PATH = Path(tempfile.gettempdir()) / "qa_bench_fw_transfer.lock"

    def __init__(self):
        self.fh = None

    def take(self, who, wait_min=90):
        self.fh = open(self.PATH, "a+")
        end, told = time.time() + wait_min * 60, False
        while True:
            try:
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.time() > end:
                    raise SystemExit(f"다른 장비의 FW 전송이 {wait_min}분 넘게 안 끝남 -> 설치 안 함 (장비는 그대로)")
                if not told:
                    say(f"다른 장비의 FW 전송이 끝나기를 기다림 ({who})")
                    told = True
                time.sleep(5)

    def free(self):
        if self.fh:
            try:
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.fh.close()
            self.fh = None


def cmd_install(name, img_path):
    src = Path(img_path)
    if not src.name.upper().startswith(PREFIX[name]):
        raise SystemExit(f"제품이 다른 이미지: {name} <- {src.name}")
    xfer = TransferLock()
    xfer.take(name)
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
        # 받기 전에 PC 가 보이는지 본다. WiFi 는 부팅 직후 주소는 있어도 1~2분 동안 안 통할 때가 있다(2026-12-14 ix3000 "No route to host").
        for i in range(18):
            r = con.sh(f"wget -q -T 5 -O /dev/null http://{pc}:{HTTP_PORT}/{img[:0]}; echo reach=$?", 20) or []
            if any(t.strip() == "reach=0" for t in r):
                break
            say(f"  PC({pc}:{HTTP_PORT}) 가 아직 안 보임, 10초 뒤 다시 ({i + 1}/18)")
            time.sleep(10)
        else:
            raise SystemExit("장비에서 PC 가 안 보임 -> 설치 안 함 (장비는 그대로)")
        con.sh(f"mkdir -p {SD}/program; rm -f {SD}/program/*.img {SD}/program/remove_fw {SD}/{TMP}; sync", 30)
        out = con.sh(f"wget -q -O - http://{pc}:{HTTP_PORT}/{img} | dd of={SD}/{TMP} bs=1M 2>&1 | tail -1; "
                     f"md5sum {SD}/{TMP}", 2700) or []
        for t in out:
            say("  받기:", t)
        if not any(md5 in t for t in out):
            con.sh(f"rm -f {SD}/{TMP}; sync", 20)
            raise SystemExit("md5 불일치 또는 받기 실패 -> 설치 안 함 (장비는 그대로)")
        mark = f"; touch {SD}/program/remove_fw" if name in REMOVE_MARK else ""
        con.sh(f"mv {SD}/{TMP} {SD}/program/{img}{mark}; sync", 60)
        srv.shutdown()                  # 장비가 다 받았다. 포트와 stage 를 다음 장비에 넘긴다
        srv.server_close()
        srv = None
        xfer.free()
        if name in PRE_REBOOT:
            say("재부팅 전 명령:", PRE_REBOOT[name], con.sh(PRE_REBOOT[name] + "; echo rc=$?", 30))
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
                         r"checksum|Loader Start|\(LogWriter\) BOOT|U-Boot 20|start fw upgrade|FW_VERSION|remove_fw|do_upgrade|no fw file")
        res["key_lines"] = [con.text(x) for x in lines if key.search(con.text(x))][:200]
        for t in res["key_lines"][:40]:
            say("  log:", t[:160])
        time.sleep(15)
        if not con.login(timeout=120):
            raise SystemExit("설치 후 로그인 실패")
        res["post"] = state(con)
        say("설치 후:", res["post"]["version"], res["post"]["md5"])
        con.sh(f"rm -f {SD}/program/*.img {SD}/program/remove_fw; sync", 30)
        proof = UPGRADE_PROOF.get(name)
        res["upgraded"] = (not proof) or any(proof in t for t in res["key_lines"])
        if not res["upgraded"]:
            say(f"설치 로그('{proof}')가 없음 -> 설치가 돌지 않은 것으로 본다")
        # 설치 뒤 버전이 이미지 이름의 버전과 같아야 성공이다. 장비가 이미지를 거부하면(XVM508 "prefix is not matching")
        # 예전 버전으로 그대로 부팅하는데, 2026-12-14 까지는 그것도 OK 로 찍었다.
        want = src.stem[len(PREFIX[name]):]
        res["want_version"] = want
        res["rejected"] = [t for t in res["key_lines"] if "prefix is not matching" in t][:3]
        if res["rejected"]:
            say("장비가 이미지를 거부함:", res["rejected"][0][:160])
        if res["post"]["version"] != want:
            say(f"설치 뒤 버전 {res['post']['version']} 이 이미지 버전 {want} 과 다름")
        res["ok"] = done and res["upgraded"] and res["post"]["version"] == want
        print("RESULT", "OK" if res["ok"] else "FAIL", res["post"]["version"])
    finally:
        res["end"] = time.strftime("%Y-%m-%d %H:%M:%S")
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / f"{time.strftime('%Y%m%d-%H%M%S')}_{name}_{img}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        con.close()
        if srv:
            srv.shutdown()
        xfer.free()


# ---------------------------------------------------------------- XVD-302 (adb 방식)
# 2026-12-11 사용자 안내: adb push XVD-302_<버전>.img /mnt/mmc0/program/ 후 adb reboot. 이미지가 580~810MB 라
# 전송이 끊기면 반쪽 파일이 남을 수 있으니, 임시 이름으로 넣고 md5 를 대조한 뒤에만 program 폴더로 옮기고 재부팅한다.
# XVD-302 에서 실제로 해 본 적은 없다(첫 실행 때 지켜본다).
import subprocess

ADB = r"C:\adb\adb.exe"
ADB_DUTS = {  # 장비 이름: (adb 시리얼, 이미지 이름 머리, X 이미지 여부)
    "xvd302_xt": ("0013605", "XVD-302_", False),
    # VZ 장비에는 끝에 X 가 붙은 이미지가 들어 있다(2026-12-14 버전 VZ_83aad7_261208X). 그래서 X 이미지만 받는다.
    "xvd302_vz": ("0014441", "XVD-302_", True),
}
XVD_INI = ("/mnt/user0/config/setting.ini", "/mnt/mmc0/config/setting.ini")
XVD_CFG_DIRS = ("/mnt/user0/config", "/mnt/mmc0/config")


def adb(serial, *args, timeout=120):
    r = subprocess.run([ADB, "-s", serial, *args], capture_output=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def adb_sh(serial, cmd, timeout=60):
    return adb(serial, "shell", cmd, timeout=timeout)[1]


def xvd_state(serial):
    out = adb_sh(serial, "cat /version; " + "; ".join(f"md5sum {f} 2>/dev/null; wc -l < {f} 2>/dev/null" for f in XVD_INI)
                 + "; df -m /mnt/mmc0 | tail -1")
    d = {"version": "", "ini": {}, "sd": ""}
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    for i, t in enumerate(lines):
        if t.startswith("VERSION="):
            d["version"] = t.split("=", 1)[1]
        for f in XVD_INI:
            if t.endswith(f):
                d["ini"][f] = {"md5": t.split()[0], "lines": lines[i + 1] if i + 1 < len(lines) else ""}
        if "/mnt/mmc0" in t and "%" in t:
            d["sd"] = t
    files = adb_sh(serial, "; ".join(f"for f in $(ls -A {x}); do echo {x} $f; done" for x in XVD_CFG_DIRS))
    d["files"] = sorted({x.strip() for x in files.splitlines() if x.strip().startswith("/mnt/")})
    return d


def xvd_install(name, img_path):
    serial, prefix, want_x = ADB_DUTS[name]
    src = Path(img_path)
    if not src.name.startswith(prefix) or src.stem.endswith("X") != want_x:
        raise SystemExit(f"이 장비에 맞지 않는 이미지: {name} <- {src.name}")
    # 브랜치와 같은 계열의 장비에만 올린다(2026-12-14 사용자 결정): VZ 빌드는 vz 장비, 그 밖의 빌드는 xt 장비.
    if src.name.startswith(prefix + "VZ_") != name.endswith("_vz"):
        raise SystemExit(f"펌웨어 계열이 장비와 다름(XT/VZ): {name} <- {src.name}")
    want_ver = src.stem[len(prefix):]
    md5 = md5_file(src)
    size_mb = src.stat().st_size // 1048576 + 1
    res = {"dut": name, "image": str(src), "md5": md5, "start": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": False}
    tmp = "/mnt/mmc0/.bench_dl.tmp"
    try:
        res["pre"] = xvd_state(serial)
        say("설치 전:", res["pre"]["version"])
        adb_sh(serial, f"rm -f {tmp} /mnt/mmc0/program/*.img; sync")
        free = adb_sh(serial, "df -m /mnt/mmc0 | tail -1").split()
        if len(free) >= 4 and free[3].isdigit() and int(free[3]) < size_mb + 100:
            raise SystemExit(f"SD 여유 {free[3]}MB 가 이미지 {size_mb}MB 보다 모자람 -> 설치 안 함")
        say(f"push 시작 ({size_mb}MB)")
        rc, out = adb(serial, "push", str(src), tmp, timeout=3600)
        say("  push:", out.strip().splitlines()[-1] if out.strip() else rc)
        got = adb_sh(serial, f"md5sum {tmp}", timeout=600).split()
        if not got or got[0] != md5:
            adb_sh(serial, f"rm -f {tmp}; sync")
            raise SystemExit(f"md5 불일치({got[:1]} != {md5}) -> 설치 안 함 (장비는 그대로)")
        adb_sh(serial, f"mv {tmp} /mnt/mmc0/program/{src.name}; sync")
        say("md5 일치, program 폴더로 옮김. adb reboot")
        adb(serial, "reboot", timeout=30)
        end, ver = time.time() + 1800, ""
        while time.time() < end:            # 설치 중 재부팅이 여러 번 있을 수 있다. 버전이 바뀌고 잠잠해질 때까지 본다
            time.sleep(20)
            rc, _ = adb(serial, "get-state", timeout=15)
            if rc != 0:
                continue
            ver = adb_sh(serial, "cat /version", timeout=20).strip().replace("VERSION=", "")
            if ver == want_ver:
                time.sleep(60)
                if adb_sh(serial, "cat /version", timeout=20).strip().replace("VERSION=", "") == want_ver:
                    break
        res["post"] = xvd_state(serial)
        say("설치 후:", res["post"]["version"])
        adb_sh(serial, "rm -f /mnt/mmc0/program/*.img; sync")
        res["ok"] = res["post"]["version"] == want_ver
        print("RESULT", "OK" if res["ok"] else "FAIL", res["post"]["version"])
    finally:
        res["end"] = time.strftime("%Y-%m-%d %H:%M:%S")
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / f"{time.strftime('%Y%m%d-%H%M%S')}_{name}_{src.name}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    act, name = sys.argv[1], sys.argv[2]
    if name in ADB_DUTS:
        serial = ADB_DUTS[name][0]
        if act in ("state", "backup"):
            d = xvd_state(serial)
            if act == "backup":
                d["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                save(name, "state", d)
            print(json.dumps(d, ensure_ascii=False, indent=2))
        elif act == "check":
            ref = json.loads((BACKUP / f"{name}_state.json").read_text(encoding="utf-8"))
            d = xvd_state(serial)
            diff = [f"{f} md5 {ref['ini'].get(f, {}).get('md5')} -> {v.get('md5')}" for f, v in d["ini"].items()
                    if v.get("md5") != ref["ini"].get(f, {}).get("md5")]
            new = sorted(set(d["files"]) - set(ref["files"])); gone = sorted(set(ref["files"]) - set(d["files"]))
            diff += (["새로 생긴 파일: " + ", ".join(new)] if new else []) + (["없어진 파일: " + ", ".join(gone)] if gone else [])
            say(f"버전: 백업 때 {ref['version']}, 지금 {d['version']}")
            print("RESULT", "OK" if not diff else "DIFF", "| " + " / ".join(diff) if diff else "")
            sys.exit(0 if not diff else 1)
        elif act == "install":
            xvd_install(name, sys.argv[3])
        sys.exit(0)
    if name not in PREFIX:
        raise SystemExit(f"FW 교체 대상 장비가 아님: {name} (가능: {', '.join(list(PREFIX) + list(ADB_DUTS))})")
    {"state": lambda: cmd_state(name), "backup": lambda: cmd_backup(name),
     "check": lambda: sys.exit(0 if cmd_check(name) else 1),
     "install": lambda: cmd_install(name, sys.argv[3])}[act]()
