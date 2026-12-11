# -*- coding: utf-8 -*-
"""
XVM-205 Secure FOTA 자동 시험 (SD program 폴더 방식).

장비 콘솔은 continuous_log.py 가 잡고 있으므로 직접 열지 않는다.
  쓰기: 127.0.0.1:17005 입력 소켓 (17000 + PDU 채널 5)
  읽기: Desktop\\log\\XVM508\\continuous\\<날짜>\\uart.log

한 단계 = 이미지 하나
  1) PC 가 이미지를 HTTP 로 띄움 (stage 폴더에 복사 후)
  2) 장비가 wget|dd 로 SD 임시 파일에 받음 -> md5 비교
  3) 맞으면 program/ 으로 옮기고 reboot
  4) 부팅 로그에서 판정 줄을 찾고, 다시 로그인해서 /version 확인
  5) program/ 에 남은 파일 기록 후 지움 (다음 단계와 섞이지 않게)

사용 예
  python x205.py --plan plan.json --dry-run          # 받기·md5 까지만, 재부팅 없음
  python x205.py --plan plan.json                    # 전체
  python x205.py --plan plan.json --from C1 --to C2  # 일부 단계만
  python x205.py --image D:\\new\\XVM508_1.0.1R.img --expect install --expect-version 1.0.1
                                                     # 이미지 하나만 (복구 이미지용)
"""
import argparse
import datetime as dt
import hashlib
import http.server
import json
import re
import shutil
import socket
import socketserver
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG_BASE = Path(r"C:\Users\HW-RACK\Desktop\log\XVM508\continuous")
SECRETS = Path(r"C:\Users\HW-RACK\Desktop\새 폴더\crx-harness\config\secrets.yaml")
CTRL_PORT = 17005
PC_IP = ""   # 랙 값은 비움. 장비가 접속할 이 PC 의 IP
HTTP_PORT = 8796
STAGE = HERE / "stage"
RESULTS = HERE / "results"
SD = "/mnt/mmc0"
TMP_NAME = ".x205_dl.tmp"

# 판정 줄 (개발 시험 xvm-205-testfw-run3.md 의 로그 근거 기준)
RE_INSTALL = re.compile(r"old version\(([^)]*)\), new version\(([^)]*)\)")
RE_PREFIX = re.compile(r"prefix is not matching")
RE_V2FAIL = re.compile(r"V2 firmware validation FAIL:\s*(\S+)\s+rc=(-?\d+)")
RE_POLICY_W = re.compile(r"Policy: default policy written")
RE_CRL = re.compile(r"Update CRL\s+(\S+)\s*->\s*(\S+)")
RE_POLICY_ANY = re.compile(r"(?i)policy|anti.?rollback|blacklist|\bCRL\b|\bAR\b.*\bBL\b")
RE_BOOT_DONE = re.compile(r"\(LogWriter\) BOOT")
RE_LOADER = re.compile(r"Loader Start")
RE_LOGIN = re.compile(r"login:\s*$")
RE_PASSWORD = re.compile(r"Password:\s*$")


def now():
    return dt.datetime.now().strftime("%H:%M:%S")


def say(*a):
    print(f"[{now()}]", *a, flush=True)


def md5_file(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_password() -> str:
    for line in SECRETS.read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith("dut_password:"):
            return line.split(":", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("secrets.yaml 에 dut_password 없음")


# ---------------------------------------------------------------- 로그/콘솔
class Console:
    def __init__(self):
        self.pw = load_password()
        self.sock = None
        self.path = None
        self.pos = 0
        self._marker_n = 0

    def _latest_log(self) -> Path:
        dirs = sorted([d for d in LOG_BASE.iterdir() if d.is_dir()],
                      key=lambda d: d.stat().st_mtime, reverse=True)
        for d in dirs:
            m = d / "latest.txt"
            if m.exists():
                p = d / m.read_text(encoding="utf-8").strip()
                if p.exists():
                    return p
        raise SystemExit("연속 로그 파일을 못 찾음")

    def open(self):
        self.path = self._latest_log()
        self.pos = self.path.stat().st_size
        s = socket.create_connection(("127.0.0.1", CTRL_PORT), timeout=10)
        g = s.recv(256).decode("utf-8", "replace")
        if not g.startswith("OK"):
            s.close()
            raise SystemExit(f"입력 소켓 사용 중: {g.strip()}")
        self.sock = s
        say(f"콘솔 접속, 로그 {self.path}")

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None

    def send(self, line: str):
        self.sock.sendall((line + "\n").encode("utf-8"))
        time.sleep(0.3)

    def read_new(self) -> list[str]:
        p = self._latest_log()
        if p != self.path:               # 자정 넘어 재시작 등
            self.path, self.pos = p, 0
        size = self.path.stat().st_size
        if size < self.pos:
            self.pos = 0
        if size == self.pos:
            return []
        with self.path.open("rb") as f:
            f.seek(self.pos)
            data = f.read(size - self.pos)
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.pos += cut + 1
        return data[:cut].decode("utf-8", "replace").split("\n")

    @staticmethod
    def text(line: str) -> str:
        parts = line.split("|", 3)
        t = parts[3].strip() if len(parts) == 4 else line.strip()
        return re.sub(r"\x1b\[[0-9;]*m|\[[0-9;]*m", "", t)   # ls 색 코드 제거

    def wait_for(self, regex, timeout, collect=None, stop_on=None):
        """regex 가 나올 때까지 줄을 읽는다. collect 리스트에 모든 줄을 쌓는다."""
        end = time.time() + timeout
        while time.time() < end:
            for ln in self.read_new():
                if collect is not None:
                    collect.append(ln)
                t = self.text(ln)
                if stop_on is not None and stop_on.search(t):
                    return ("stop", ln)
                if regex.search(t):
                    return ("ok", ln)
            time.sleep(0.3)
        return ("timeout", None)

    def login(self, timeout=60):
        """셸 프롬프트를 확보한다. 이미 셸이면 그대로."""
        self.read_new()
        self.send("")
        r, _ = self.wait_for(re.compile(r"(login:|#)\s*$"), 8)
        if r == "ok":
            # 마지막 프롬프트가 무엇인지 다시 확인
            pass
        for _ in range(3):
            self.send("root")
            r, _ = self.wait_for(RE_PASSWORD, 10)
            if r != "ok":
                # 이미 로그인된 셸일 수 있음
                out = self.sh("echo LOGIN_CHECK", 8, quiet=True)
                if out is not None and "LOGIN_CHECK" in "\n".join(out):
                    return True
                continue
            self.send(self.pw)
            time.sleep(2)
            out = self.sh("echo LOGIN_CHECK", 8, quiet=True)
            if out is not None and "LOGIN_CHECK" in "\n".join(out):
                return True
        return False

    def sh(self, cmd: str, timeout=30, quiet=False):
        """마커로 감싼 셸 명령. 마커 사이 출력 줄(텍스트만) 반환, 실패 시 None."""
        self._marker_n += 1
        a, b = f"XS{self._marker_n:04d}", f"XE{self._marker_n:04d}"
        self.read_new()
        self.send(f"echo {a}; {cmd}; echo {b}")
        buf = []
        # 에코 줄에도 마커가 있으므로 "줄 전체가 마커"인 것을 찾는다
        end_re = re.compile(rf"^{b}\s*$")
        r, _ = self.wait_for(end_re, timeout, collect=buf)
        if r != "ok":
            if not quiet:
                say(f"셸 명령 응답 없음: {cmd[:60]}")
            return None
        texts = [self.text(x) for x in buf]
        start = None
        for i, t in enumerate(texts):
            if re.match(rf"^{a}\s*$", t):
                start = i
        if start is None:
            return None
        out = []
        for t in texts[start + 1:]:
            if end_re.match(t):
                break
            out.append(t)
        return out


# ---------------------------------------------------------------- HTTP
UPLOADS: dict[str, bytes] = {}      # 장비가 curl -T 로 올린 파일 (system.log 받기용)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STAGE), **kw)

    def log_message(self, *a):
        pass

    def do_PUT(self):
        n = int(self.headers.get("Content-Length", 0))
        UPLOADS[self.path.strip("/").split("/")[-1]] = self.rfile.read(n)
        self.send_response(201)
        self.end_headers()
        self.wfile.write(b"ok\n")


def start_http():
    STAGE.mkdir(exist_ok=True)
    socketserver.TCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer((PC_IP, HTTP_PORT), QuietHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    say(f"HTTP http://{PC_IP}:{HTTP_PORT}/ -> {STAGE}")
    return srv


def stage_image(src: Path, tamper: str | None) -> tuple[str, str]:
    """stage 폴더에 복사(필요하면 변조)하고 (파일명, md5) 반환."""
    name = src.name
    dst = STAGE / name
    if tamper:
        stem, ext = src.stem, src.suffix
        name = f"{stem}{ext}"   # 장비는 파일명으로 버전을 보지 않으므로 이름은 유지
        dst = STAGE / f"{stem}__{tamper}{ext}"
        shutil.copyfile(src, dst)
        size = dst.stat().st_size
        off = {"body": size // 2, "tail": size - 40}[tamper]
        with dst.open("r+b") as f:
            f.seek(off)
            b = f.read(1)
            f.seek(off)
            f.write(bytes([b[0] ^ 0xFF]))
        say(f"변조 이미지 생성: {dst.name} (offset {off})")
        return dst.name, md5_file(dst)
    if not dst.exists() or dst.stat().st_size != src.stat().st_size:
        shutil.copyfile(src, dst)
    return dst.name, md5_file(dst)


# ---------------------------------------------------------------- system.log (XVM-205 12/7)
SYSLOG_SRC = {"NAND": "/mnt/log/system.log", "SD": f"{SD}/log/system.log"}
RE_SL_OK = re.compile(r"^F/W UP OK ")
RE_SL_ERR = re.compile(r"^F/W UP (ERR_\S+|fail)")
RE_SL_POL = re.compile(r"^POLICY UP\(SD\)")


def grab_syslog(con: Console, sid: str, outdir: Path, t0: float) -> dict | None:
    """장비 NAND·SD system.log 를 curl -T 로 받아 t0(이번 단계 재부팅 직전) 이후 F/W UP·POLICY UP 레코드를 돌려준다.
    SD program 경로(CUpgradeApp)의 POLICY UP(SD)·서명/AR 거부는 NAND 에만 남는 것이 사양(UpgradeApp.cpp:55-62)이라 둘 다 본다.
    원본은 <sid>_NAND_system.log / <sid>_SD_system.log, 해석은 <sid>_system_log.txt 로 남긴다."""
    import x205_syslog as xs
    got = {}
    txt = []
    for k, path in SYSLOG_SRC.items():
        name = f"{sid}_{k}_system.log"
        UPLOADS.pop(name, None)
        out = con.sh(f"sync; curl -s -T {path} http://{PC_IP}:{HTTP_PORT}/{name}; echo rc=$?", 90) or []
        data = UPLOADS.pop(name, None)
        if data is None:
            say(f"[{sid}] {k} system.log 못 받음: {out[-2:]}")
            return None
        (outdir / name).write_bytes(data)
        recs = xs.window(xs.parse(data), t0 - 30)
        got[k] = [r["text"] for r in recs]
        txt += [f"== {k} {path} ({len(data)} bytes, md5 {hashlib.md5(data).hexdigest()})"] + \
               [xs.fmt(r) for r in recs] + [""]
    (outdir / f"{sid}_system_log.txt").write_text("\n".join(txt), encoding="utf-8")
    return got


def check_syslog(res: dict, step: dict, sl: dict | None, ok: bool) -> bool:
    """경로별 기대:
      SD 설치(install/install_chain): 설치 횟수만큼 F/W UP OK 가 NAND·SD 둘 다
      정책 갱신: POLICY UP(SD) 는 NAND 에만 (SD 에 있으면 사양이 바뀐 것 -> 기록)
      서명·AR 거부(reject_rc*, reject_any 중 V2 FAIL): NAND 에 F/W UP ERR_*, SD 에는 없음
      prefix 거부: 어디에도 F/W UP 기록 없음 (Images.cpp CheckPrefix 단계에서 건너뜀, 1.0.1 과 같음)
    step 키: syslog_check(false 면 기록만), expect_nand / expect_sd (정규식 목록), expect_sd_absent / expect_nand_absent"""
    if sl is None:
        res["notes"].append("system.log 못 받음")
        return False if step.get("syslog_check", True) else ok
    nand, sdl = sl["NAND"], sl["SD"]
    res["syslog"] = sl
    res["notes"].append("NAND: " + (" / ".join(nand) if nand else "기록 없음"))
    res["notes"].append("SD log: " + (" / ".join(sdl) if sdl else "기록 없음"))
    bad = []
    exp = step["expect"]
    f = res.get("found") or {}
    n_inst = len(f.get("installs") or [])
    if exp in ("install", "install_chain") and n_inst:
        for k, lst in (("NAND", nand), ("SD", sdl)):
            c = sum(1 for t in lst if RE_SL_OK.search(t))
            if c < n_inst:
                bad.append(f"{k} F/W UP OK {c}건 (설치 {n_inst}회)")
    if exp == "reject_prefix" or (exp == "reject_any" and f.get("prefix") and not f.get("v2fail")):
        for k, lst in (("NAND", nand), ("SD", sdl)):
            if any(t.startswith("F/W UP") for t in lst):
                bad.append(f"prefix 거부인데 {k} 에 F/W UP 기록 있음")
    if exp.startswith("reject_rc") or (exp == "reject_any" and f.get("v2fail")):
        if not any(RE_SL_ERR.search(t) for t in nand):
            bad.append("V2 거부인데 NAND 에 F/W UP ERR 없음")
        if any(RE_SL_ERR.search(t) for t in sdl):
            res["notes"].append("SD log 에도 F/W UP ERR 있음 (사양은 NAND 만)")
    if any(RE_SL_POL.search(t) for t in sdl):
        res["notes"].append("SD log 에도 POLICY UP(SD) 있음 (사양은 NAND 만)")
    for key, lst, want in (("expect_nand", nand, True), ("expect_sd", sdl, True),
                           ("expect_nand_absent", nand, False), ("expect_sd_absent", sdl, False)):
        for rx in step.get(key, []):
            hit = any(re.search(rx, t) for t in lst)
            if hit != want:
                bad.append(f"{key} '{rx}' {'없음' if want else '있음'}")
    if bad:
        res["notes"].append("system.log 기대와 다름: " + "; ".join(bad))
        if step.get("syslog_check", True):
            return False
    return ok


# ---------------------------------------------------------------- 단계 실행
def device_state(con: Console) -> dict:
    st = {}
    out = con.sh(f"cat /version; md5sum /mnt/user0/config/setting.ini; ls -1 {SD}/program | cat; "
                 f"fw_printenv bootdelay 2>&1", 20) or []
    st["raw"] = out
    for t in out:
        m = re.match(r"VERSION=(\S+)", t)
        if m:
            st["version"] = m.group(1)
        m = re.match(r"([0-9a-f]{32})\s+/mnt/user0/config/setting.ini", t)
        if m:
            st["setting_md5"] = m.group(1)
        m = re.match(r"bootdelay=(\S+)", t)
        if m:
            st["bootdelay"] = m.group(1)
    st["program"] = [t for t in out if t.endswith(".img")]
    return st


def run_step(con: Console, step: dict, img_dirs: list[Path], dry: bool, outdir: Path) -> dict:
    sid = step["id"]
    # images: program/ 에 여러 개를 같이 넣는 단계 (XVM-205 12/3 연속 업그레이드 케이스)
    images = step.get("images") or [step["image"]]
    res = {"id": sid, "image": " + ".join(images), "expect": step["expect"], "tamper": step.get("tamper"),
           "start": now(), "verdict": "ERROR", "notes": []}
    srcs = []
    for img in images:
        src = next((d / img for d in img_dirs if (d / img).exists()), None)
        if src is None:
            res["notes"].append(f"이미지 파일 없음: {img}")
            return res
        srcs.append(src)

    if not con.login():
        res["notes"].append("로그인 실패")
        return res
    pre = device_state(con)
    res["pre_version"] = pre.get("version")
    res["pre_setting_md5"] = pre.get("setting_md5")
    if pre["program"]:
        res["notes"].append(f"시작 전 program/ 잔여 삭제: {pre['program']}")
    con.sh(f"rm -f {SD}/program/*.img; sync", 20)      # 항상 비우고 시작

    for img, src in zip(images, srcs):
        name, md5 = stage_image(src, step.get("tamper"))
        say(f"[{sid}] {img} (md5 {md5}) 받는 중")
        url = f"http://{PC_IP}:{HTTP_PORT}/{name}"
        out = con.sh(f"rm -f {SD}/{TMP_NAME}; wget -q -O - {url} | dd of={SD}/{TMP_NAME} bs=1M "
                     f"iflag=fullblock 2>&1 | tail -1; md5sum {SD}/{TMP_NAME}", 600) or []
        got = next((m.group(1) for t in out for m in [re.match(r"([0-9a-f]{32})\s", t)] if m), None)
        if got != md5:
            res["notes"].append(f"md5 불일치 {img} 장비 {got} / PC {md5}")
            con.sh(f"rm -f {SD}/{TMP_NAME} {SD}/program/*.img; sync", 20)
            return res
        if dry:
            con.sh(f"rm -f {SD}/{TMP_NAME}; sync", 20)
            continue
        # 장비가 보는 이름은 원래 이미지 이름(변조본도 원래 이름으로 넣음)
        con.sh(f"mv {SD}/{TMP_NAME} {SD}/program/{img}; sync", 30)
    if dry:
        res["verdict"] = "DRY-OK"
        return res
    final = images[-1]
    # 자동 업그레이드는 prefix 가 맞는 파일 중 수정 시각이 가장 늦은 것을 고름(Images.cpp:693) -> 시각까지 남김
    out = con.sh(f"ls -l --full-time {SD}/program", 20) or []
    res["program_before"] = [t for t in out if t.endswith(".img")]
    if len(images) > 1:
        res["notes"].append("program: " + " / ".join(re.sub(r"^\S+\s+\d+\s+\S+\s+\S+\s+", "", t)
                                                       for t in res["program_before"]))

    lines: list[str] = []
    con.read_new()
    t_reboot = time.time()
    con.send("reboot")
    say(f"[{sid}] 재부팅, 판정 줄 대기")
    t_end = time.time() + step.get("timeout_s", 1200)
    boots = 0
    found = {"install": None, "installs": [], "prefix": False, "prefix_names": [], "v2fail": None,
             "policy_w": 0, "crl": None, "unsupported": None, "qc_reset": False, "upgrade_ok": False,
             "inst_log": []}
    pol = {}            # 마지막 부팅의 U-Boot 정책 값
    settle_after_boot = None
    over = False
    cur_inst = None     # 이번 부팅에서 설치가 일어났으면 그 설치의 system.log 기록 여부 (XVM-205 TEST4 수정 확인)
    while time.time() < t_end and not over:
        for ln in con.read_new():
            lines.append(ln)
            t = con.text(ln)
            if RE_LOADER.search(t):
                boots += 1
                pol = {}
                settle_after_boot = None    # 새 부팅이면 이 부팅의 BOOT 줄을 다시 기다림 (연속 설치)
                cur_inst = None
                if step.get("max_boots") and boots > step["max_boots"]:
                    res["notes"].append(f"부팅 {step['max_boots']}회 넘어 계속 재부팅 -> 관찰 중단")
                    over = True
                    break
            m = re.search(r"antiRollbackVersion=(\S+)", t)
            if m:
                pol["ar"] = m.group(1).rstrip(")")
            m = re.search(r"overallInternalVersion=(\S+)", t)
            if m:
                pol["ov"] = m.group(1).rstrip(")")
            m = re.search(r"blacklistVersion=(\S+)\s+blacklist=(\d+)", t)
            if m:
                pol["bl"], pol["cnt"] = m.group(1), m.group(2)
            if "QC RESET: policy blocks erased" in t:
                found["qc_reset"] = True
            if "Upgrade succeed" in t:
                found["upgrade_ok"] = True
            m = RE_INSTALL.search(t)
            if m:
                found["install"] = (m.group(1), m.group(2))
                found["installs"].append((m.group(1), m.group(2)))
                cur_inst = {"old": m.group(1), "new": m.group(2), "boot": False, "fwup": False,
                            "fwline": None, "t_ok": None, "t_term": None}
                found["inst_log"].append(cur_inst)
            if cur_inst is not None:
                if re.search(r"\(LogWriter\) BOOT\b", t):
                    cur_inst["boot"] = True
                if "(LogWriter) F/W" in t:     # 커널 메시지가 줄 중간에 끼어 "F/W [ 72.3] RTW..." 로 잘리는 경우 있음
                    cur_inst["fwup"] = True
                mm = re.search(r"FW Upgrade (\S+ -> \S+.*)$", t)
                if mm and not cur_inst["fwline"]:
                    cur_inst["fwline"] = mm.group(1).strip()
                if "Upgrade succeed" in t and cur_inst["t_ok"] is None:
                    cur_inst["t_ok"] = time.time()
                if "dvr_app is terminated" in t and cur_inst["t_term"] is None:
                    cur_inst["t_term"] = time.time()
            if RE_PREFIX.search(t):
                for img in images:
                    if img in t and img not in found["prefix_names"]:
                        found["prefix_names"].append(img)
                if final in t:      # 이번(마지막) 이미지 줄만
                    found["prefix"] = True
            m = re.search(r"unsupported image format:\s*(\S+)", t)
            if m:
                found["unsupported"] = m.group(1)
            m = RE_V2FAIL.search(t)
            if m:
                found["v2fail"] = (m.group(1), m.group(2))
            if RE_POLICY_W.search(t):
                found["policy_w"] += 1
            m = RE_CRL.search(t)
            if m:
                found["crl"] = (m.group(1), m.group(2))
            if RE_BOOT_DONE.search(t):
                settle_after_boot = time.time()
        # 앱 부팅 완료 뒤 설치가 시작되지 않고 60초 지나면 이번 부팅이 마지막
        if settle_after_boot and time.time() - settle_after_boot > 60:
            break
        time.sleep(0.5)
    else:
        if not over:
            res["notes"].append("시간 초과")
    if over:
        # 반복 재부팅: 부팅 초반(앱이 SD 를 보기 전)에 콘솔로 program/ 을 비워 멈춘다
        for _ in range(3):
            time.sleep(30)
            if con.login():
                con.sh(f"rm -f {SD}/program/*.img; sync", 20)
                res["notes"].append("program/ 비움 (반복 멈춤용)")
                break
        else:
            res["notes"].append("program/ 비우기 실패 -> 사람이 SD 를 빼야 함")

    (outdir / f"{sid}.log").write_text("\n".join(lines), encoding="utf-8")
    res["boots"] = boots
    res["found"] = found
    res["policy"] = (f"{pol.get('ar','-')} / {pol.get('ov','-')} / {pol.get('bl','-')} / {pol.get('cnt','-')}"
                     if pol else "정책 없음")
    res["policy_lines"] = [con.text(x) for x in lines if RE_POLICY_ANY.search(con.text(x))][:40]

    time.sleep(5)
    if not con.login():
        res["notes"].append("재부팅 후 로그인 실패")
        return res
    post = device_state(con)
    res["post_version"] = post.get("version")
    res["post_setting_md5"] = post.get("setting_md5")
    res["post_program_left"] = post["program"]
    res["bootdelay"] = post.get("bootdelay")
    if not step.get("keep_program"):    # 다음 단계(재부팅만)에서 파일을 그대로 둔 채 볼 때는 남김
        con.sh(f"rm -f {SD}/program/*.img; sync", 20)
    sl = grab_syslog(con, sid, outdir, t_reboot)

    # 판정
    exp = step["expect"]
    ev = step.get("expect_version")
    ok = False
    if exp == "install":
        ok = found["install"] is not None and (ev is None or res["post_version"] == ev)
    elif exp == "install_chain":
        # program/ 에 넣은 여러 이미지가 부팅마다 하나씩 차례로 설치되어 마지막 버전으로 끝나는지
        want = step.get("expect_installs") or [Path(i).stem.replace("XVM508_", "") for i in images]
        got_new = [n for _, n in found["installs"]]
        ok = len(got_new) == len(want) and all(w in g for w, g in zip(want, got_new)) \
            and (ev is None or res["post_version"] == ev)
        if not ok:
            res["notes"].append(f"설치 순서 {got_new} (기대 {want})")
    elif exp == "skip_same":
        ok = found["install"] is None and not found["prefix"] and not found["v2fail"] \
             and (ev is None or res["post_version"] == ev)
    elif exp == "reject_prefix":
        ok = found["prefix"] and found["install"] is None and res["post_version"] == res["pre_version"]
    elif exp.startswith("reject_rc"):
        rc = exp.replace("reject_rc", "")
        ok = found["v2fail"] is not None and found["v2fail"][1] == rc and \
            res["post_version"] == res["pre_version"]
    elif exp == "reject_any":
        ok = found["install"] is None and (found["prefix"] or found["v2fail"] is not None
                                           or found["unsupported"] is not None) and \
            res["post_version"] == res["pre_version"]
    elif exp == "policy_only":
        ok = found["crl"] is not None and res["post_version"] == res["pre_version"]
    elif exp == "skip_crl":     # 같은 BL CRL 재적용: CRL 갱신·설치 없이 그대로
        ok = found["crl"] is None and found["install"] is None and not found["v2fail"] \
             and res["post_version"] == res["pre_version"]
    elif exp == "observe":
        res["verdict"] = "OBS"      # 기대값이 정해지지 않은 단계: 기록만
        check_syslog(res, {**step, "syslog_check": False}, sl, True)
        return res
    if step.get("expect_policy_written") is not None:
        want = step["expect_policy_written"]
        if (found["policy_w"] > 0) != want:
            ok = False
            res["notes"].append(f"default policy written {found['policy_w']}회 (기대 {'있음' if want else '없음'})")
    if found["inst_log"] and step.get("expect_install_log", exp in ("install", "install_chain")):
        # SD 설치 부팅에서 설치한 FW 가 system.log 에 BOOT / F/W UPGRADE 를 남기는지 (XVM-205 12/7 수정)
        parts = []
        for il in found["inst_log"]:
            p = f"{il['old']}->{il['new']} BOOT {'O' if il['boot'] else 'X'} F/W UP {'O' if il['fwup'] else 'X'}"
            if il["fwline"]:
                p += f" [FW Upgrade {il['fwline']}]"
            if il["t_ok"] and il["t_term"]:
                p += f" (Upgrade succeed→terminated {il['t_term'] - il['t_ok']:.0f}초)"
            parts.append(p)
            if not (il["boot"] and il["fwup"]) and step.get("install_log_fail"):
                ok = False      # 12/7 사용자가 수정점 직접 확인 -> 기본은 기록만
        res["notes"].append("설치 부팅 기록: " + ", ".join(parts))
    if res.get("pre_setting_md5") and res.get("post_setting_md5") and \
            res["pre_setting_md5"] != res["post_setting_md5"]:
        res["notes"].append("setting.ini md5 바뀜")
    ok = check_policy(res, step, ok)
    ok = check_syslog(res, step, sl, ok)
    res["verdict"] = "PASS" if ok else "FAIL"
    apply_rfv(res, lines, con)
    return res


def check_policy(res: dict, step: dict, ok: bool) -> bool:
    """expect_policy: 'AR / Overall / BL / 차단' 또는 '정책 없음' 과 마지막 부팅 정책 줄 비교."""
    want = step.get("expect_policy")
    if want is None:
        return ok
    if res.get("policy") != want:
        res["notes"].append(f"정책 {res.get('policy')} != 기대 {want}")
        return False
    return ok


def run_reboot_step(con: Console, step: dict, outdir: Path) -> dict:
    """설치 없이 reboot 를 count 번 반복. 매 부팅 정책 값과 default policy written 횟수를 본다 (A-4)."""
    sid = step["id"]
    n = step.get("count", 5)
    res = {"id": sid, "image": f"(재부팅 {n}회)", "expect": step["expect"], "method": "reboot",
           "start": now(), "verdict": "ERROR", "notes": [], "found": {"policy_w": 0}}
    if not con.login():
        res["notes"].append("로그인 실패")
        return res
    res["pre_version"] = device_state(con).get("version")
    lines, pols = [], []
    for i in range(n):
        con.read_new()
        con.send("reboot")
        settle, pol = None, {}
        t_end = time.time() + 400
        while time.time() < t_end:
            for ln in con.read_new():
                lines.append(ln)
                t = con.text(ln)
                if RE_LOADER.search(t):
                    pol = {}
                for k, rx in (("ar", r"antiRollbackVersion=(\S+)"), ("ov", r"overallInternalVersion=(\S+)")):
                    m = re.search(rx, t)
                    if m:
                        pol[k] = m.group(1).rstrip(")")
                m = re.search(r"blacklistVersion=(\S+)\s+blacklist=(\d+)", t)
                if m:
                    pol["bl"], pol["cnt"] = m.group(1), m.group(2)
                if RE_POLICY_W.search(t) or "writing default policy" in t:
                    res["found"]["policy_w"] += 1
                if RE_INSTALL.search(t):
                    res["found"]["inst_n"] = res["found"].get("inst_n", 0) + 1
                if "Same version(" in t:
                    res["found"]["same_n"] = res["found"].get("same_n", 0) + 1
                if RE_PREFIX.search(t):
                    res["found"]["prefix_n"] = res["found"].get("prefix_n", 0) + 1
                if RE_BOOT_DONE.search(t):
                    settle = time.time()
            if settle and time.time() - settle > 20:
                break
            time.sleep(0.5)
        p = (f"{pol.get('ar','-')} / {pol.get('ov','-')} / {pol.get('bl','-')} / {pol.get('cnt','-')}"
             if pol else "정책 없음")
        pols.append(p)
        say(f"[{sid}] 재부팅 {i + 1}/{n}: 정책 {p}")
        time.sleep(5)
        if not con.login():
            res["notes"].append(f"{i + 1}번째 재부팅 후 로그인 실패")
            break
    (outdir / f"{sid}.log").write_text("\n".join(lines), encoding="utf-8")
    res["policy"] = pols[-1] if pols else "정책 없음"
    res["post_version"] = device_state(con).get("version")
    ok = len(pols) == n and res["post_version"] == res["pre_version"] and res["found"]["policy_w"] == 0
    if len(set(pols)) > 1:
        ok = False
        res["notes"].append(f"부팅마다 정책 다름: {pols}")
    if res["found"]["policy_w"]:
        res["notes"].append(f"default policy 기록 {res['found']['policy_w']}회 (기대 0)")
    if step["expect"] == "reboot_same_skip":
        # P12·P13: 파일 두 개를 그대로 둔 채 재부팅 -> 매번 Same version skip + 다른 파일 PREFIX 거부, 설치 0
        f = res["found"]
        if f.get("inst_n", 0) or f.get("same_n", 0) < n or f.get("prefix_n", 0) < n:
            ok = False
        res["notes"].append(f"설치 {f.get('inst_n', 0)}회 / Same version {f.get('same_n', 0)}회 / "
                            f"PREFIX 거부 {f.get('prefix_n', 0)}회 (재부팅 {n}회)")
    if step.get("cleanup_program"):
        con.sh(f"rm -f {SD}/program/*.img; sync", 20)
    ok = check_policy(res, step, ok)
    res["verdict"] = "PASS" if ok else "FAIL"
    apply_rfv(res, lines, con)
    return res


EXPECT_KO = {"u_install": "허용 (U-Boot sup)", "u_reject": "차단 (U-Boot sup)",
             "u_reinstall": "같은 버전 다시 설치 (U-Boot sup, 사양)",
             "install": "허용", "skip_same": "건너뜀", "reject_prefix": "차단 (prefix)",
             "reject_rc-4": "차단 (AR)", "reject_rc-9": "차단 (차단 목록)", "reject_any": "차단",
             "policy_only": "허용 (정책만)", "skip_crl": "건너뜀 (같은 BL)", "observe": "기록",
             "reboot_check": "재부팅해도 정책 그대로", "install_chain": "연속 설치",
             "reboot_same_skip": "파일 둔 채 재부팅: 설치 없음"}


def actual_ko(r: dict) -> str:
    if r.get("method") == "uboot":
        if not r.get("post_version"):
            return "판정 못 함"
        return "설치" if r["post_version"] != r.get("pre_version") else "변화 없음"
    f = r.get("found") or {}
    if f.get("install"):
        return "설치"
    if f.get("v2fail"):
        return f"차단 (rc={f['v2fail'][1]})"
    if f.get("unsupported"):
        return "차단 (형식)"
    if f.get("prefix"):
        return "차단 (prefix)"
    if f.get("crl"):
        return "정책 적용"
    return "변화 없음" if r.get("found") is not None else "실행 안 됨"


RE_RFV = re.compile(r"RecorderFWVersion\s*:\s*([^\s(]+)(\([^)]*\))?")
# XVM-189 이전 형식(XVM508-x.x.x)으로 보고하는 옛 FW. 불일치여도 기록만 하고 판정에는 안 씀
RFV_LEGACY = {"1.0.1", "1.1.0.RC2"}


def apply_rfv(res: dict, lines: list, con: "Console"):
    """XVM-205 11-27 요청: Initialize 의 RecorderFWVersion 앞부분이 FW 파일명(XVM508_<버전>)과 같은지.
    마지막 부팅의 마지막 줄 기준. 기대값 = 'XVM508_' + 끝난 뒤 /version."""
    val = full = None
    for ln in lines:
        m = RE_RFV.search(con.text(ln))
        if m:
            val, full = m.group(1), m.group(0)
    if val is None:
        # 판정 대기 끝과 로그인 사이에 찍혀 lines 에 안 들어온 경우(11-30 19단계):
        # 로그 파일 끝에서 마지막 부팅(Loader Start) 뒤의 RecorderFWVersion 을 찾는다
        try:
            tail = con._latest_log().read_text(encoding="utf-8", errors="replace").splitlines()[-6000:]
            last_boot = max((i for i, t in enumerate(tail) if RE_LOADER.search(t)), default=0)
            for t in tail[last_boot:]:
                m = RE_RFV.search(con.text(t))
                if m:
                    val, full = m.group(1), m.group(0)
            if val:
                res["notes"].append("RecorderFWVersion 은 로그인 뒤 로그에서 확인")
        except Exception as e:
            res["notes"].append(f"RecorderFWVersion 로그 재검색 실패 {e}")
    res["rfv"] = full
    ver = res.get("post_version")
    if not ver:
        return
    want = f"XVM508_{ver}"
    if val is None:
        res["rfv_ok"] = None
        res["notes"].append("RecorderFWVersion 줄 없음")
        return
    res["rfv_ok"] = (val == want)
    if not res["rfv_ok"]:
        res["notes"].append(f"RecorderFWVersion {val} != 파일명 {want}")
        if ver not in RFV_LEGACY and res.get("verdict") == "PASS":
            res["verdict"] = "FAIL"


RE_UB_PROMPT = re.compile(r"(crx3212|XVM-508)#|Unknown command")
PDU_URL = "http://127.0.0.1:8767/mcp/PDU"
PDU_CH = 5          # XVM508 ACC


def acc_cycle(con: Console, lines: list, off_wait=90, gap=5):
    """ACC OFF -> 종료 로그(POWER OFF info) 또는 off_wait 초 -> gap 초 -> ACC ON.
    소프트 reboot 로는 U-Boot 에서 SD(mmc0) 가 CMD8 timeout 으로 안 잡혀서 전원을 내린다."""
    sys.path.insert(0, r"C:\Users\HW-RACK\Desktop\새 폴더\crx-harness")
    from harness.pdu import PduClient
    pdu = PduClient(PDU_URL)
    pdu.set_channel(PDU_CH, False)
    say(f"ACC OFF (PDU {PDU_CH})")
    con.wait_for(re.compile(r"POWER OFF info|reboot: Power down|Power off"), off_wait, collect=lines)
    time.sleep(gap)
    pdu.set_channel(PDU_CH, True)
    say(f"ACC ON (PDU {PDU_CH})")


def run_uboot_step(con: Console, step: dict, img_dirs: list[Path], outdir: Path) -> dict:
    """U-Boot 경로: SD 최상단에 이미지 하나 -> reboot -> 진입 문자열 반복 입력 ->
    XVM-508# 에서 sup -> 끝나면 reset -> 부팅 후 버전 확인.
    진입 문자열은 secrets.yaml 의 dut_password 와 같은 값(문서에 적지 않음)."""
    sid = step["id"]
    res = {"id": sid, "image": step["image"], "expect": step["expect"], "method": "uboot",
           "start": now(), "verdict": "ERROR", "notes": []}
    src = next((d / step["image"] for d in img_dirs if (d / step["image"]).exists()), None)
    if src is None:
        res["notes"].append("이미지 파일 없음")
        return res
    if not con.login():
        res["notes"].append("로그인 실패")
        return res
    pre = device_state(con)
    res["pre_version"] = pre.get("version")
    if pre.get("bootdelay") == "-2":
        # XVM-293 잠금 상태면 U-Boot 진입이 안 됨 -> 셸에서 풀고 시작 (시험순서 R-4)
        con.sh("fw_setenv bootdelay 2; fw_printenv bootdelay", 20)
        res["notes"].append("bootdelay -2 -> 2 로 풀고 진행")
    con.sh(f"rm -f {SD}/program/*.img {SD}/XVM508_*.img; sync", 20)
    name, md5 = stage_image(src, None)
    say(f"[{sid}] (U-Boot) {step['image']} 받는 중")
    out = con.sh(f"rm -f {SD}/{TMP_NAME}; wget -q -O - http://{PC_IP}:{HTTP_PORT}/{name} | "
                 f"dd of={SD}/{TMP_NAME} bs=1M iflag=fullblock 2>&1 | tail -1; md5sum {SD}/{TMP_NAME}", 900) or []
    got = next((m.group(1) for t in out for m in [re.match(r"([0-9a-f]{32})\s", t)] if m), None)
    if got != md5:
        res["notes"].append(f"md5 불일치 장비 {got} / PC {md5}")
        return res
    method = step.get("sup", "all")
    con.sh(f"rm -f {SD}/{method}; mv {SD}/{TMP_NAME} {SD}/{method}; sync; ls -l {SD}/{method}", 30)

    lines: list[str] = []
    con.read_new()
    t_reboot = time.time()
    acc_cycle(con, lines)
    r, _ = con.wait_for(RE_LOADER, 180, collect=lines)
    if r != "ok":
        res["notes"].append("ACC ON 뒤 부팅 감지 못 함")
        (outdir / f"{sid}.log").write_text("\n".join(lines), encoding="utf-8")
        return res
    say(f"[{sid}] 부팅 감지, U-Boot 진입 시도")
    key = con.pw
    got_prompt = False
    t_end = time.time() + 30
    while time.time() < t_end and not got_prompt:
        con.sock.sendall((key + "\n").encode())
        time.sleep(0.15)
        for ln in con.read_new():
            lines.append(ln)
            if RE_UB_PROMPT.search(con.text(ln)):
                got_prompt = True
    if not got_prompt:
        res["notes"].append("U-Boot 프롬프트 진입 실패")
        (outdir / f"{sid}.log").write_text("\n".join(lines), encoding="utf-8")
        return res
    time.sleep(1.5)
    lines += con.read_new()
    # sup 전에 보낼 U-Boot 명령 (V04: dteg_v2test 가 꺼졌는지)
    res["uboot_cmds"] = {}
    for cmd in step.get("uboot_cmds", []):
        lines.append(f"=== send: {cmd} ===")
        con.send(cmd)
        got = []
        t_c = time.time() + 8
        while time.time() < t_c:
            for ln in con.read_new():
                lines.append(ln)
                got.append(con.text(ln))
            time.sleep(0.3)
        # 에코 줄은 빼고, 진입 키 반복 입력의 'Unknown command' 줄이 앞에 섞이므로 명령 이름이 든 응답을 먼저 둔다
        resp = [g for g in got if g and not g.rstrip().endswith(cmd)]
        mine = [g for g in resp if cmd in g]
        res["uboot_cmds"][cmd] = (mine + [g for g in resp if g not in mine and "Unknown command" not in g])[:6]
        say(f"[{sid}] U-Boot '{cmd}' -> {res['uboot_cmds'][cmd][:2]}")
    lines.append(f"=== send: sup {method} ===")
    con.send(f"sup {method}")
    sup_start = len(lines)
    t_end = time.time() + step.get("timeout_s", 1200)
    rebooted = False
    last_prompt = None
    while time.time() < t_end:
        for ln in con.read_new():
            lines.append(ln)
            t = con.text(ln)
            if RE_LOADER.search(t):
                rebooted = True
            if re.search(r"(crx3212|XVM-508)#", t) and "sup" not in t:
                last_prompt = time.time()
        if rebooted:
            break
        if last_prompt and time.time() - last_prompt > 5:   # sup 끝나고 프롬프트로 돌아옴
            lines.append("=== send: reset ===")
            con.send("reset")
            rebooted = True
            break
        time.sleep(0.3)
    res["sup_output"] = [con.text(x) for x in lines[sup_start:sup_start + 80]]
    # 부팅 완료 + 60초
    settle = None
    t_end = time.time() + 600
    pol = {}
    while time.time() < t_end:
        for ln in con.read_new():
            lines.append(ln)
            t = con.text(ln)
            if RE_LOADER.search(t):
                pol = {}
            for k, rx in (("ar", r"antiRollbackVersion=(\S+)"), ("ov", r"overallInternalVersion=(\S+)")):
                m = re.search(rx, t)
                if m:
                    pol[k] = m.group(1).rstrip(")")
            m = re.search(r"blacklistVersion=(\S+)\s+blacklist=(\d+)", t)
            if m:
                pol["bl"], pol["cnt"] = m.group(1), m.group(2)
            if RE_BOOT_DONE.search(t):
                settle = time.time()
        if settle and time.time() - settle > 25:
            break
        time.sleep(0.5)
    (outdir / f"{sid}.log").write_text("\n".join(lines), encoding="utf-8")
    res["policy"] = (f"{pol.get('ar','-')} / {pol.get('ov','-')} / {pol.get('bl','-')} / {pol.get('cnt','-')}"
                     if pol else "정책 없음")
    if not settle:
        res["notes"].append("부팅 완료(LogWriter BOOT) 못 봄 - 장비 확인 필요")
        return res
    # U-Boot 진입용으로 보낸 문자열이 로그인 입력에 섞일 수 있어 여러 번 시도
    logged = False
    for _ in range(4):
        time.sleep(10)
        if con.login():
            logged = True
            break
    if not logged:
        res["notes"].append("재부팅 후 로그인 실패")
        return res
    post = device_state(con)
    res["post_version"] = post.get("version")
    con.sh(f"rm -f {SD}/XVM508_*.img {SD}/{method} {SD}/program/*.img; sync", 20)
    res["found"] = {}
    # sup 은 U-Boot 에서 끝나 앱이 설치·거부를 기록할 기회가 없음 -> 판정 없이 기록만
    check_syslog(res, {**step, "syslog_check": False}, grab_syslog(con, sid, outdir, t_reboot), True)
    ev = step.get("expect_version")
    if step["expect"] == "u_install":
        ok = res["post_version"] == ev and res["post_version"] != res["pre_version"]
    elif step["expect"] == "u_reinstall":   # 같은 버전 sup: 건너뛰지 않고 다시 기록 (사양). 근거는 expect_sup 으로
        ok = res["post_version"] == ev
    elif step["expect"] == "u_reject":
        ok = res["post_version"] == res["pre_version"]
    else:
        res["verdict"] = "OBS"
        apply_rfv(res, lines, con)
        return res
    # sup 출력에 꼭 있어야 할 문구 (예: 'ARB OK', 'REJECTED: unsigned', 'image_check fail')
    sup_text = "\n".join(con.text(x) for x in lines[sup_start:])
    for rx in step.get("expect_sup", []):
        if not re.search(rx, sup_text):
            ok = False
            res["notes"].append(f"sup 출력에 '{rx}' 없음")
    for cmd, rx in step.get("expect_uboot_cmds", {}).items():
        if not re.search(rx, "\n".join(res["uboot_cmds"].get(cmd, []))):
            ok = False
            res["notes"].append(f"U-Boot '{cmd}' 결과에 '{rx}' 없음")
    ok = check_policy(res, step, ok)
    res["verdict"] = "PASS" if ok else "FAIL"
    apply_rfv(res, lines, con)
    return res


def fmt_row(r: dict) -> str:
    """절차서 결과 표 형식:
    순서 | 넣은 파일 | 기대 | 실제 | 일치 | 끝난 뒤 버전 | 장비 AR / Overall / BL / 차단 | 로그 근거"""
    f = r.get("found") or {}
    ev = []
    if len(f.get("installs") or []) > 1:
        ev.append("install " + " => ".join(f"{a} -> {b}" for a, b in f["installs"]))
    elif f.get("install"):
        ev.append(f"install {f['install'][0]} -> {f['install'][1]}")
    if r.get("boots") and r["boots"] > 1 and len(f.get("installs") or []) > 1:
        ev.append(f"부팅 {r['boots']}회")
    if len(f.get("installs") or []) > 1 and f.get("prefix_names"):
        ev.append("prefix not matching: " + ", ".join(f["prefix_names"]))
    elif f.get("prefix"):
        ev.append("prefix not matching")
    if f.get("v2fail"):
        ev.append(f"V2 FAIL {f['v2fail'][0]} rc={f['v2fail'][1]}")
    if f.get("policy_w"):
        ev.append(f"default policy written x{f['policy_w']}")
    if f.get("crl"):
        ev.append(f"CRL {f['crl'][0]}->{f['crl'][1]}")
    if f.get("unsupported"):
        ev.append(f"unsupported image format {f['unsupported']}")
    if f.get("upgrade_ok"):
        ev.append("Upgrade succeed")
    if f.get("qc_reset"):
        ev.append("QC RESET: policy blocks erased")
    if r.get("method") == "uboot":
        for cmd, out in (r.get("uboot_cmds") or {}).items():
            ev.append(f"{cmd}: {' / '.join(out[:2])}")
        keys = [t for t in r.get("sup_output", []) if re.search(r"(?i)fail|error|invalid|reject|ok|done|success|policy|version|prefix|ARB", t)]
        ev.append("sup: " + " / ".join(keys[:6]))
    if r.get("rfv"):
        ok = r.get("rfv_ok")
        ev.append(f"{r['rfv']} [{'파일명 일치' if ok else ('파일명 불일치' if ok is False else '-')}]")
    if r.get("notes"):
        ev.append("비고: " + "; ".join(r["notes"]))
    match ={"PASS": "O", "FAIL": "X", "OBS": "-", "DRY-OK": "-"}.get(r["verdict"], "?")
    img = r["image"] + (f" (변조 {r['tamper']})" if r.get("tamper") else "")
    return (f"| {r['id']} | {img} | {EXPECT_KO.get(r['expect'], r['expect'])} | {actual_ko(r)} | "
            f"{match} | {r.get('post_version', '')} | {r.get('policy', '')} | {'; '.join(ev)} |")


def publish(outdir: Path, dest: str | None):
    """결과 폴더 내용을 공유 폴더로 복사 (단계마다)."""
    if not dest:
        return
    d = Path(dest) / outdir.name
    try:
        d.mkdir(parents=True, exist_ok=True)
        for p in outdir.iterdir():
            shutil.copyfile(p, d / p.name)
    except OSError as e:
        say(f"공유 폴더 복사 실패: {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan")
    ap.add_argument("--from", dest="frm")
    ap.add_argument("--to")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-going", action="store_true", help="기대와 다르게 나와도 계속")
    ap.add_argument("--image", help="이미지 하나만 실행")
    ap.add_argument("--expect", default="install")
    ap.add_argument("--expect-version")
    ap.add_argument("--out", help="결과를 단계마다 복사할 공유 폴더")
    args = ap.parse_args()

    if args.image:
        p = Path(args.image)
        plan = {"image_dirs": [str(p.parent)],
                "steps": [{"id": "ONE", "image": p.name, "expect": args.expect,
                           "expect_version": args.expect_version}]}
    else:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    img_dirs = [Path(d) for d in plan["image_dirs"]]
    steps = plan["steps"]
    if args.frm:
        steps = steps[[s["id"] for s in steps].index(args.frm):]
    if args.to:
        steps = steps[:[s["id"] for s in steps].index(args.to) + 1]

    outdir = RESULTS / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    outdir.mkdir(parents=True, exist_ok=True)
    srv = start_http()
    con = Console()
    con.open()
    rows = []
    md = outdir / "result.md"
    out_dest = args.out or plan.get("out")
    md.write_text(f"# XVM-205 SD 자동 업데이트 시험 ({outdir.name})\n\n"
                  "| 순서 | 넣은 파일 | 기대 | 실제 | 일치 | 끝난 뒤 버전 | 장비 AR / Overall / BL / 차단 | 로그 근거 |\n"
                  "|---|---|---|---|---|---|---|---|\n", encoding="utf-8")
    try:
        sv = plan.get("start_version")
        if sv and not args.frm:
            if not con.login():
                raise SystemExit("로그인 실패")
            cur = device_state(con).get("version")
            if cur != sv:
                say(f"시작 상태가 아님: 지금 {cur}, 필요 {sv}. 중단")
                return
        for st in steps:
            if st.get("method") == "uboot":
                r = run_uboot_step(con, st, img_dirs, outdir)
            elif st.get("method") == "reboot":
                r = run_reboot_step(con, st, outdir)
            else:
                r = run_step(con, st, img_dirs, args.dry_run, outdir)
            rows.append(r)
            row = fmt_row(r)
            say(row)
            with md.open("a", encoding="utf-8") as f:
                f.write(row + "\n")
            (outdir / "result.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1),
                                                encoding="utf-8")
            publish(outdir, out_dest)
            if r["verdict"] not in ("PASS", "DRY-OK", "OBS") and not args.keep_going:
                say(f"[{st['id']}] 기대와 다름 -> 중단")
                break
    finally:
        con.close()
        srv.shutdown()
    say(f"결과 {md}")


if __name__ == "__main__":
    main()
