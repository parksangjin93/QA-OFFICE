# -*- coding: utf-8 -*-
"""XVD-302 용 TC 실행기 (회사 PC, adb 방식). 2026-12-14 회사 PC 세션이 새로 만든 것으로, 랙의 xvd302-harness 와는 다른 코드다.

  python xvd_run.py state <장비>                 읽기만: 버전, setting.ini md5, 지금 syslog 파일
  python xvd_run.py run   <장비> <spec.json>     TC 를 차례로 실행하고 실행 폴더에 로그와 결과를 남긴다
  python xvd_run.py preflight <장비>             읽기만: 검증을 시작해도 되는 상태인지 본다. 문제가 있으면 종료 코드 1
  python xvd_run.py psu_state                    읽기만: PSU 설정·측정값, 잠금 파일
  python xvd_run.py psu_recover                  앞 실행이 죽어서 전압이 내려간 채 남았으면 잠금에 적힌 처음 전압으로 되돌린다

장비: xvd302_xt (adb 0013605), xvd302_vz (adb 0014441)  회사 PC 벤치
      rack_xvd302_xt (adb 0011280, 랙 #4), rack_xvd302_vz (adb 0010506, 랙 #5)  랙 PC 검증1 전용(2026-12-29 배선)
PC 마다 다른 값(adb 경로, 로그 폴더, 릴레이 주소)은 이 파일 옆의 xvd_site.json 에 적는다. 없으면 회사 PC 값이다.
  {"adb": "C:\\adb\\adb.exe", "log_root": "C:\\qa-bench\\log", "pdu_url": "http://127.0.0.1:<포트>/mcp/PDU"}
  rack_ 장비는 xvd_site.json 에 pdu_url 이 있어야 ACC 를 건드린다(회사 PC 의 릴레이 주소로 잘못 보내지 않게).

spec.json
  {"cases": [{"id": "V01", "name": "설명", "steps": [
      {"do": "setting", "set": {"KEY": "VAL"}},          설정 변경(있는 키만). 뒤에 reboot 를 따로 둔다. TC 끝에 자동 원복 + 재부팅
      {"do": "setting", "set": {"NEWKEY": "VAL"}, "add": {"NEWKEY": "OLDKEY"}}   파일에 없는 NEWKEY 를 기존 키 OLDKEY 다음 줄에 넣는다. 원복하면 사라진다
      {"do": "reboot"},                                  adb 셸에서 sync 후 reboot, 부팅 완료((LogWriter) BOOT)까지 기다림
      {"do": "acc_cycle", "off_s": 20},                  릴레이로 ACC 를 끊었다 넣음(회사 PC 는 두 장비가 같은 CH1, 랙은 장비마다 다른 채널). spec 맨 위에 "allow_acc": true 가 있어야 한다
      {"do": "acc_off"},                                 ACC 만 끊고 기다리지 않는다(랙 장비 전용. 랙은 B+ 가 살아 있어 꺼지지 않고 Guard 로 간다). "allow_acc": true 필요
      {"do": "acc_on"},                                  ACC 를 다시 넣는다. 빼먹어도 TC 가 끝나면(실패해도) 실행기가 반드시 넣고 되읽어 확인한다
      {"do": "wait", "pattern": "정규식", "timeout": 120},  마지막 재부팅(없으면 TC 시작) 뒤 로그에 나올 때까지 기다림
      {"do": "absent", "pattern": "정규식"},              마지막 재부팅(없으면 TC 시작) 뒤 지금까지 로그에 없어야 함
      {"do": "shell", "cmd": "셸 명령", "expect": "정규식"}, 출력에 정규식이 있어야 함(expect 없으면 출력만 남김)
      {"do": "sleep", "seconds": 30},
      {"do": "tmpfile", "cmd": "mktemp", "expect": "^/tmp/", "reject": "^/data/local/tmp"},
                                                         mktemp 로 임시 파일(또는 -d 폴더)을 만들고 경로를 판정한 뒤, 방금 만든 빈 것만 지움
      {"do": "ishell", "send": ["env", "umask"], "prompt_expect": "정규식", "prompt_reject": "정규식", "expect": "정규식"},
                                                         명령 없이 adb shell 을 열어 프롬프트를 읽고, send 를 한 줄씩 보낸 뒤 exit
      {"do": "push_pull", "size_mib": 32, "remote_dir": "/tmp", "max_push_s": 60, "max_pull_s": 60}
                                                         PC 에서 만든 시험 파일을 올렸다 받아 해시를 대조하고, 올린 파일을 지움
      {"do": "psu", "volts": 11.5, "wait_s": 300}        전원공급기(PSU) 전압을 바꾼다(9.0~16.0V). spec 맨 위에 "allow_psu": true 가 있어야 한다.
                                                         이 PSU 는 XVD302 두 대와 IX3000, KP2 가 같이 쓴다. IX3000 검증1 이 돌고 있으면 wait_s 까지 기다렸다가 안 되면 미실행.
                                                         출력 ON/OFF 와 전류 제한은 건드리지 않는다. TC 가 끝나면(실패해도) 처음 전압으로 되돌리고 되읽어 확인한다
      {"do": "psu", "restore": true}                     TC 중간에 처음 전압으로 되돌린다
  ]}]}

실행 폴더: C:\\qa-bench\\log\\<XVD302_XT|XVD302_VZ>\\<시각>\\
  syslog.log    수집한 기기 syslog (줄 번호 = 근거에 쓰는 줄 번호). "#### " 로 시작하는 줄은 실행기가 넣은 표시
  events.jsonl  스텝마다 한 줄 (결과, 맞은 줄 번호, 셸 출력)
  summary.txt   TC 별 결과

로그는 기기의 /mnt/user0/syslog_<부팅 시각> 파일을 adb 로 따라 읽는다. 재부팅하면 파일이 바뀌고, 앞 파일은
/mnt/user0/syslog/ 에 gz 로 들어간다(종료 직전 줄은 거기서 이어 읽는다. 못 읽으면 표시 줄을 남긴다).
"""
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

def _site():
    try:
        d = json.loads((Path(__file__).resolve().parent / "xvd_site.json").read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


SITE = _site()
ADB = str(SITE.get("adb") or r"C:\adb\adb.exe")
# acc_ch / acc_alias: 이 장비의 ACC 릴레이 채널과 CoTerm 의 채널 이름(대조용). psu: 전원공급기 스텝을 쓸 수 있는지.
# 회사 PC: 2026-12-11 사용자 - XVD-302 ACC 는 CH1 만 쓴다(두 대 공통). CoTerm 별칭이 바뀌면 여기도 바꾼다.
# 랙 PC: 2026-12-29 배선 - #4(XT) CH1, #5(VZ) CH2. 전원은 6대 공통이고 VCC 릴레이가 없어서 전원공급기 스텝은 못 쓴다.
DUTS = {
    "xvd302_xt": {"serial": "0013605", "log": "XVD302_XT", "acc_ch": 1, "acc_alias": "OBD PRO", "psu": True},
    "xvd302_vz": {"serial": "0014441", "log": "XVD302_VZ", "acc_ch": 1, "acc_alias": "OBD PRO", "psu": True},
    "rack_xvd302_xt": {"serial": "0011280", "log": "RACK_XVD302_XT", "acc_ch": 1, "acc_alias": "검증 XT ACC", "psu": False, "rack": True},
    "rack_xvd302_vz": {"serial": "0010506", "log": "RACK_XVD302_VZ", "acc_ch": 2, "acc_alias": "검증 VZ ACC", "psu": False, "rack": True},
}
LOG_ROOT = Path(str(SITE.get("log_root") or r"C:\qa-bench\log"))
INI = "/mnt/user0/config/setting.ini"
INI_SD = "/mnt/mmc0/config/setting.ini"
BAK = "/mnt/user0/setting.ini.bench_bak"
BAK_SD = "/mnt/user0/setting.ini.bench_bak_sd"
BOOT_DONE = r"\(LogWriter:\d+\) BOOT"
PDU_URL = str(SITE.get("pdu_url") or "http://127.0.0.1:8767/mcp/PDU")
# 넣지 않는 설정: 소리(0 만 허용), 네트워크·서버·계정(시험 환경을 깨거나 FW 를 받을 길이 없어질 수 있다)
PSU_URL = "http://127.0.0.1:8767/mcp/PSU"   # XVD302 두 대 + IX3000 + KP2 가 같이 쓰는 전원공급기
PSU_MODEL = "SPE6103"
PSU_MIN, PSU_MAX = 9.0, 16.0                 # 스텝이 넣을 수 있는 전압 범위
PSU_HOME = (12.0, 15.0)                      # 시작할 때 설정 전압이 이 안이 아니면(사람이 다른 시험 중) 건드리지 않는다
PSU_LOCK = Path(r"C:\qa-bench\log\psu_8767.lock")     # 전압을 바꿔 둔 동안 있는 파일. verify_trigger 가 IX3000 검증1 을 시작하기 전에 본다
PSU_MATE_LOCKS = {"ix3000": Path(r"\\fs2\TEAM_ds1\FW팀\박상진\검토함\status\verify_trigger_v1_D.lock")}
PSU_MIN_UPTIME_S = 120    # 부팅 뒤 이만큼 지나야 전압을 내린다
PSU_MIN_LOW_S = 60        # 전압을 내린 뒤 이만큼 지나야 되돌린다
# 2026-12-21 XVD302-759: 부팅 39초 만에 Guard 에 들어갔다가 13초 뒤 복귀하자 장비는 정상인데 adb 용 USB 만 죽었다
# (커널 `UsbFfs-worker: page allocation failure` 뒤 `read descriptors` 반복). 그래서 두 대기를 둔다.
PSU_MATE_MAX_MIN = 420                       # 이보다 오래된 검증1 잠금은 죽은 것으로 본다

RE_SOUND = re.compile(r"SOUND|SPEAKER|VOLUME|BEEP|BUZZ", re.I)
RE_FORBID = re.compile(r"WIFI|APN|PASS|SERVER|URL|SSID|_IP$|PORT$|DRID|VEHICLE", re.I)
RE_KEY = re.compile(r"^[A-Za-z0-9_]+$")
# 가짜 WebSocket 서버 (tools\fake_dms_ws.py). 장비는 adb reverse 로 USB 를 거쳐 PC 의 이 포트에 붙는다.
WS_PORT = 18080
WS_URL = f"ws://127.0.0.1:{WS_PORT}/dms7ws"
WS_KEY = "NET_URL"                  # 이 키는 fake_ws 스텝만, 위 주소로만 바꾼다
WS_SERVER = Path(__file__).resolve().parent.parent / "tools" / "fake_dms_ws.py"
WS_OPTS = {"ver": str, "ping_every": float, "ping_payload": int, "redirect": str, "redirect_count": int, "status": int,
           "bad_accept": bool, "close_after": float, "close_code": int, "no_pong": bool}
# 2026-12-18 사용자 허용: 임시 파일 만들고 지우기, 대화형 adb shell, 시험 파일 push/pull. 실행기가 만든 것만 지운다.
RE_TMP_CMD = re.compile(r"^mktemp( -d)?( -p /[A-Za-z0-9_./-]+)?( [A-Za-z0-9_./-]*X{6,})?$")
RE_TMP_PATH = re.compile(r"^/[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)+$")
PP_DIRS = ("/tmp", "/data/local/tmp", "/mnt/mmc0")
RE_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Za-z0-9]|\r")
RE_WS_REDIRECT = re.compile(rf"^(/[A-Za-z0-9_./-]*|ws://127\.0\.0\.1:{WS_PORT}/[A-Za-z0-9_./-]*)$")


def say(*a):
    print(f"[{time.strftime('%H:%M:%S')}]", *a, flush=True)


class Adb:
    def __init__(self, serial):
        self.serial = serial

    def run(self, *args, timeout=60, raw=False):
        try:
            p = subprocess.run([ADB, "-s", self.serial, *args], capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, b"" if raw else ""
        out = p.stdout + p.stderr
        return p.returncode, out if raw else out.decode("utf-8", "replace").replace("\r\n", "\n")

    def sh(self, cmd, timeout=60):
        """셸 명령. (종료 코드, 출력). 종료 코드는 명령 끝에 붙인 표시로 읽는다(adb 종료 코드는 믿지 않는다)."""
        rc, out = self.run("shell", cmd + "; echo __RC__$?", timeout=timeout)
        m = re.search(r"__RC__(\d+)\s*$", out)
        if not m:
            return 255, out
        return int(m.group(1)), out[:m.start()].rstrip("\n")

    def alive(self):
        rc, out = self.run("get-state", timeout=15)
        return rc == 0 and out.strip() == "device"

    def raw(self, cmd, timeout=60):
        rc, out = self.run("exec-out", cmd, timeout=timeout, raw=True)
        return out if rc == 0 else b""


class Collector(threading.Thread):
    """기기 syslog 를 따라 읽어 syslog.log 에 쌓는다. lines 는 (줄 번호, 본문) 을 메모리에도 둔다."""

    def __init__(self, adb, out_path):
        super().__init__(daemon=True)
        self.adb, self.out_path = adb, out_path
        self.lines = []                 # 본문만. 줄 번호 = 인덱스 + 1
        self.lock = threading.Lock()
        self.stop_flag = False
        self.cur, self.off = None, 0    # 따라 읽는 기기 파일 이름, 읽은 바이트 수
        self._part = b""
        self.fh = open(out_path, "w", encoding="utf-8", newline="\n")

    def mark(self, text):
        self._emit(["#### " + text])

    def _emit(self, texts):
        with self.lock:
            for t in texts:
                self.lines.append(t)
                self.fh.write(t + "\n")
            self.fh.flush()

    def _feed(self, data):
        if not data:
            return
        data = self._part + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._part = data
            return
        self._part = data[cut + 1:]
        self._emit([x.rstrip("\r") for x in data[:cut].decode("utf-8", "replace").split("\n")])

    def _newest(self):
        rc, out = self.adb.sh("ls -t /mnt/user0/syslog_2* 2>/dev/null | grep -v '\\.[0-9]*$' | head -1", 20)
        name = out.strip().split("\n")[-1].strip() if rc == 0 else ""
        return name if name.startswith("/mnt/user0/syslog_") else None

    def _size(self, path):
        rc, out = self.adb.sh(f"wc -c < {path} 2>/dev/null", 20)
        return int(out.strip()) if rc == 0 and out.strip().isdigit() else None

    def poll(self):
        if not self.adb.alive():
            return
        new = self._newest()
        if not new:
            return
        if self.cur is None:
            self.cur, self.off = new, self._size(new) or 0      # 실행 전부터 쌓인 줄은 건너뛴다
            self.mark(f"수집 시작: {new} (앞 {self.off} 바이트는 실행 전 로그라 건너뜀)")
            return
        if new != self.cur:
            # 재부팅으로 파일이 바뀜. 앞 파일의 나머지를 gz 보관본에서 이어 읽는다.
            base = self.cur.rsplit("/", 1)[1]
            got, total = b"", None      # total: 보관본을 푼 크기. None 이면 보관본을 못 찾은 것
            for _ in range(4):          # 보관본(gz)은 부팅 뒤 조금 있다가 생긴다
                for gz in (f"/mnt/user0/syslog/{base}.gz", f"/mnt/user0/syslog/{base}_crashed.gz"):
                    n = self.adb.sh(f"zcat {gz} 2>/dev/null | wc -c", 60)[1].strip()
                    if n.isdigit() and int(n) > 0:
                        total = max(total or 0, int(n))
                    d = self.adb.raw(f"zcat {gz} 2>/dev/null | tail -c +{self.off + 1}", 60)
                    if len(d) > len(got):
                        got = d
                if got or total is not None:
                    break
                time.sleep(3)
            self._feed(got)
            if self._part:
                self._emit([self._part.decode("utf-8", "replace")])
                self._part = b""
            # 보관본은 있는데 이어 읽을 것이 없으면 앞 파일을 끝까지 이미 읽은 것이다(빠진 줄 없음). 2026-12-29 랙 #4 에서
            # adb reboot 직전에 더 찍힌 줄이 없던 두 번이 "읽지 못함"으로 잘못 나왔다. 보관본을 못 찾은 경우만 그렇게 적는다.
            why = "" if got else (" (앞 파일은 끝까지 이미 읽음. 보관본 %d 바이트, 읽은 곳 %d)" % (total, self.off) if total is not None
                                  else " (앞 파일의 나머지를 보관본에서 읽지 못함: 보관본을 찾지 못함)")
            self.mark(f"로그 파일 바뀜: {self.cur} -> {new}" + why)
            self.cur, self.off = new, 0
        size = self._size(self.cur)
        if size is None:
            return
        if size < self.off:
            # 5MB 에서 파일이 돌아갔으면(.0 으로 밀림) 밀린 파일의 나머지를 읽고 처음부터 다시 읽는다.
            # .0 이 없는데 줄어든 것은 종료 중에 파일이 치워지는 것이다(2026-12-14 ACC 차단 때 실측).
            # 그때 처음부터 다시 읽으면 앞 부팅의 줄이 한 번 더 들어가 판정이 틀어지므로, 아무것도 읽지 않고 파일이 바뀌기를 기다린다.
            old = self._size(self.cur + ".0")
            if old is None or old < self.off:
                return
            self._feed(self.adb.raw(f"tail -c +{self.off + 1} {self.cur}.0 2>/dev/null", 60))
            self.mark(f"로그 파일 회전: {self.cur}")
            self.off = 0
        if size > self.off:
            d = self.adb.raw(f"tail -c +{self.off + 1} {self.cur}", 60)
            self.off += len(d)
            self._feed(d)

    def run(self):
        while not self.stop_flag:
            try:
                self.poll()
            except Exception as e:                      # noqa: BLE001
                self.mark(f"수집 오류: {e}")
            time.sleep(1.5)

    def count(self):
        with self.lock:
            return len(self.lines)

    def find(self, rx, start):
        """start(0 기준 인덱스) 뒤에서 처음 맞는 (줄 번호, 본문). 실행기 표시 줄은 보지 않는다."""
        with self.lock:
            for i in range(start, len(self.lines)):
                t = self.lines[i]
                if not t.startswith("#### ") and rx.search(t):
                    return i + 1, t
        return None

    def find_mark(self, text, start):
        """start 뒤에서 실행기 표시 줄 중 text 가 든 첫 줄의 인덱스. 없으면 None."""
        with self.lock:
            for i in range(start, len(self.lines)):
                if self.lines[i].startswith("#### ") and text in self.lines[i]:
                    return i
        return None

    def close(self):
        self.stop_flag = True
        self.join(10)
        self.fh.close()


def pdu(name, args=None, url=None):
    req = urllib.request.Request(url or PDU_URL, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": name, "arguments": args or {}}}).encode(),
                                 {"Content-Type": "application/json"})
    d = json.loads(urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "replace"), strict=False)
    return d["result"]["content"][0]["text"]


def acc_channel(name):
    """이 장비의 ACC 채널 상태(power_status 의 한 칸). 채널 이름이 기대와 다르면 예외. 읽기만 한다."""
    d = DUTS[name]
    if d.get("rack") and not SITE.get("pdu_url"):
        raise RuntimeError("xvd_site.json 에 pdu_url 이 없음 -> 랙 장비의 ACC 를 건드리지 않음")
    st = json.loads(pdu("power_status"), strict=False)
    ch = next(c for c in st["ch"] if c["n"] == d["acc_ch"])
    if d["acc_alias"].replace(" ", "").upper() not in ch.get("alias", "").replace(" ", "").upper():
        raise RuntimeError(f"CH{d['acc_ch']} 별칭이 '{ch.get('alias')}' (기대 '{d['acc_alias']}') -> ACC 를 건드리지 않음")
    return ch


def acc_set(on, name):
    ACC_CH, ACC_ALIAS = DUTS[name]["acc_ch"], DUTS[name]["acc_alias"]
    if DUTS[name].get("rack") and not SITE.get("pdu_url"):
        raise RuntimeError("xvd_site.json 에 pdu_url 이 없음 -> 랙 장비의 ACC 를 건드리지 않음")
    st = json.loads(pdu("power_status"), strict=False)
    ch = next(c for c in st["ch"] if c["n"] == ACC_CH)
    # 별칭은 띄어쓰기·대소문자를 빼고 대조한다(2026-12-21: CoTerm 별칭이 'OBDPRO' 로 바뀌어 'OBD PRO' 와 안 맞아 acc_cycle 이 거부됐다)
    if ACC_ALIAS.replace(" ", "").upper() not in ch.get("alias", "").replace(" ", "").upper():
        raise RuntimeError(f"CH{ACC_CH} 별칭이 '{ch.get('alias')}' (기대 '{ACC_ALIAS}') -> ACC 를 건드리지 않음")
    for _ in range(3):
        pdu("pdu_set", {"ch": ACC_CH, "on": bool(on)})
        time.sleep(1.5)
        st = json.loads(pdu("power_status"), strict=False)
        if next(c for c in st["ch"] if c["n"] == ACC_CH)["on"] == bool(on):
            return
    raise RuntimeError(f"CH{ACC_CH} 가 {'ON' if on else 'OFF'} 로 바뀌지 않음")


def psu_sample():
    """PSU 의 지금 상태. 연결이 안 돼 있거나 응답이 없으면 예외."""
    st = json.loads(pdu("power_status", url=PSU_URL), strict=False)
    sm = st.get("sample") or {}
    if not (st.get("connected") and sm.get("ok")):
        raise RuntimeError("PSU 가 연결돼 있지 않거나 응답이 없음")
    return {"model": st.get("model"), "vset": sm.get("vset"), "v": sm.get("v"), "i": sm.get("i"), "iset": sm.get("iset"),
            "out": sm.get("out"), "mode": sm.get("mode"), "t": sm.get("t")}


def psu_apply(volts):
    """전압만 바꾸고, 설정값과 측정값이 따라올 때까지(최대 10초) 되읽는다. (됐는지, 마지막 상태)"""
    pdu("psu_set", {"voltage": float(volts)}, url=PSU_URL)
    sm, end = {}, time.time() + 10
    while time.time() < end:
        time.sleep(1.2)
        sm = psu_sample()
        if abs(float(sm["vset"]) - volts) < 0.06 and abs(float(sm["v"]) - volts) < 0.3 and sm["out"]:
            return True, sm
    return False, sm


def pid_alive(pid):
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))     # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return code.value == 259                                             # STILL_ACTIVE


def psu_lock_read():
    try:
        return json.loads(PSU_LOCK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def psu_mate_busy():
    """같은 PSU 를 쓰는 다른 장비의 검증1 이 돌고 있으면 그 장비 이름들."""
    busy = []
    for dev, lock in PSU_MATE_LOCKS.items():
        try:
            if (time.time() - lock.stat().st_mtime) / 60 < PSU_MATE_MAX_MIN:
                busy.append(dev)
        except OSError:
            pass
    return busy


def psu_recover():
    """잠금이 남아 있는데 잡은 프로세스가 죽었으면 잠금에 적힌 처음 전압으로 되돌린다. 돌려준 글은 한 줄 설명."""
    cur = psu_lock_read()
    if cur is None:
        return "잠금 없음"
    if pid_alive(cur.get("pid", 0)):
        return f"잠금을 잡은 실행이 살아 있음(pid {cur.get('pid')}, {cur.get('dut')}) -> 건드리지 않음"
    home = float(cur["home"])
    if not PSU_HOME[0] <= home <= PSU_HOME[1]:
        return f"잠금에 적힌 처음 전압 {home}V 가 이상함 -> 건드리지 않음(사람이 확인)"
    ok, sm = psu_apply(home)
    if ok:
        PSU_LOCK.unlink()
        return f"죽은 실행(pid {cur.get('pid')})이 남긴 전압을 {home}V 로 되돌림(측정 {sm['v']}V). 잠금을 지움"
    return f"{home}V 로 되돌리지 못함(지금 설정 {sm.get('vset')}V, 측정 {sm.get('v')}V). 잠금을 남겨 둠"


class Runner:
    def __init__(self, name, spec_path):
        self.name = name
        self.adb = Adb(DUTS[name]["serial"])
        self.spec = json.loads(Path(spec_path).read_text(encoding="utf-8-sig"))
        self.dir = LOG_ROOT / DUTS[name]["log"] / time.strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True)
        self.col = Collector(self.adb, self.dir / "syslog.log")
        self.ev = open(self.dir / "events.jsonl", "w", encoding="utf-8", newline="\n")
        self.results = []
        self.backed_up = None       # {"md5": ..., "sd": bool}
        self.ws = None              # 가짜 서버가 떠 있으면 {"proc", "log", "stop"}
        self.psu_home = None        # psu 스텝이 전압을 바꿨으면 처음 설정 전압
        self.psu_low_at = None      # 전압을 처음 전압보다 내린 시각
        self.acc_off_at = None      # acc_off 스텝이 ACC 를 끊어 둔 시각(다시 넣으면 None)

    def event(self, **kw):
        kw["at"] = time.strftime("%H:%M:%S")
        self.ev.write(json.dumps(kw, ensure_ascii=False) + "\n")
        self.ev.flush()

    # ---- 기기 동작
    def version(self):
        return self.adb.sh("cat /version", 20)[1].strip().replace("VERSION=", "")

    def md5(self, path):
        rc, out = self.adb.sh(f"md5sum {path}", 30)
        m = re.match(r"^([0-9a-f]{32})\s", out.strip())
        return m.group(1) if rc == 0 and m else None

    def wait_boot(self, start, timeout=360):
        """재부팅 뒤 새 로그에서 부팅 완료 줄이 나올 때까지. (줄 번호, 본문) 또는 None."""
        # 새 부팅의 줄만 본다: 로그 파일이 바뀌었다는 표시가 나온 뒤에서 찾는다(앞 부팅의 BOOT 줄을 잡지 않게).
        rx = re.compile(BOOT_DONE)
        end = time.time() + timeout
        while time.time() < end:
            sw = self.col.find_mark("로그 파일 바뀜", start)
            if sw is not None:
                hit = self.col.find(rx, sw)
                if hit:
                    return hit
            time.sleep(2)
        return None

    # ---- 가짜 WebSocket 서버
    def ws_reverse(self, seconds=0):
        """adb reverse 를 건다. 재부팅하면 풀리므로, seconds 를 주면 그동안 2초마다 다시 건다(백그라운드)."""
        def once():
            try:
                return self.adb.run("reverse", f"tcp:{WS_PORT}", f"tcp:{WS_PORT}", timeout=10)[0] == 0
            except Exception:                           # noqa: BLE001
                return False
        if not seconds:
            return once()
        stop = self.ws["stop"]

        def loop():
            end = time.time() + seconds
            while time.time() < end and not stop.is_set():
                once()
                time.sleep(2)
        threading.Thread(target=loop, daemon=True).start()
        return True

    def ws_start(self, cid, opts):
        """가짜 서버를 띄우고 NET_URL 을 그 주소로 바꾼다(다음 재부팅부터 적용). 원복은 TC 끝의 설정 원복이 한다."""
        if self.ws:
            return False, "가짜 서버가 이미 떠 있음(한 TC 에 한 번)"
        args = []
        for k, v in (opts or {}).items():
            if k not in WS_OPTS:
                return False, f"모르는 가짜 서버 옵션: {k}"
            if k == "redirect" and not RE_WS_REDIRECT.match(str(v)):
                return False, "redirect 는 /경로 또는 이 가짜 서버 주소만 된다"
            if WS_OPTS[k] is bool:
                if v:
                    args.append("--" + k.replace("_", "-"))
            else:
                args += ["--" + k.replace("_", "-"), str(WS_OPTS[k](v))]
        log = self.dir / f"ws_{cid}.jsonl"
        out = open(self.dir / f"ws_{cid}_stdout.txt", "w", encoding="utf-8")
        proc = subprocess.Popen([sys.executable, str(WS_SERVER), "--port", str(WS_PORT), "--log", str(log)] + args,
                                stdout=out, stderr=subprocess.STDOUT)
        time.sleep(1.5)
        if proc.poll() is not None:
            return False, f"가짜 서버가 뜨지 않음(포트 {WS_PORT} 사용 중일 수 있다)"
        self.ws = {"proc": proc, "log": log, "stop": threading.Event(), "out": out}
        self.col.mark(f"가짜 WS 서버 시작: 포트 {WS_PORT}, 옵션 {opts or {}}")
        ok, note = self.setting_apply({WS_KEY: WS_URL}, allow_ws=True)
        if not ok:
            self.ws_stop()
            return False, note
        self.ws_reverse()
        return True, ""

    def ws_stop(self):
        if not self.ws:
            return
        w, self.ws = self.ws, None
        w["stop"].set()
        try:
            w["proc"].terminate()
            w["proc"].wait(timeout=10)
        except Exception:                               # noqa: BLE001
            pass
        w["out"].close()
        try:
            self.adb.run("reverse", "--remove", f"tcp:{WS_PORT}", timeout=10)
        except Exception:                               # noqa: BLE001
            pass
        self.col.mark("가짜 WS 서버 끝")

    def ws_events(self):
        """가짜 서버 기록을 [(줄 번호, dict)] 로."""
        out = []
        try:
            with open(self.ws["log"], encoding="utf-8") as f:
                for no, line in enumerate(f, 1):
                    try:
                        out.append((no, json.loads(line)))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out

    def ws_match(self, st):
        """st 의 ev 와 match(필드: 정규식)에 맞는 사건들."""
        want = st.get("match") or {}
        hits = []
        for no, e in self.ws_events():
            if e.get("ev") != st["ev"]:
                continue
            if all(re.search(str(rx), str(e.get(k, ""))) for k, rx in want.items()):
                hits.append((no, e))
        return hits

    def reboot(self):
        start = self.col.count()
        self.col.mark("reboot 보냄")
        self.adb.run("shell", "sync; reboot", timeout=30)
        if self.ws:
            self.ws_reverse(120)        # 재부팅하면 adb reverse 가 풀린다. 앱이 붙기 전에 다시 걸리게 한다
        hit = self.wait_boot(start)
        # 수집이 1.5초 늦어서 'reboot 보냄' 표시 뒤에도 앞 부팅의 줄이 들어온다(2026-12-15 XVD302-715 TC-08 에서
        # 앞 부팅의 실서버 접속 줄이 absent 에 걸림). wait/absent 는 새 부팅의 줄만 보게 파일이 바뀐 표시 뒤로 옮긴다.
        sw = self.col.find_mark("로그 파일 바뀜", start)
        if sw is not None:
            start = sw + 1
        time.sleep(10)              # 부팅 완료 직후는 셸 명령이 느리다
        return start, hit

    def acc_cycle(self, off_s):
        start = self.col.count()
        self.col.mark(f"ACC OFF (CH{DUTS[self.name]['acc_ch']}, {off_s}초)")
        acc_set(False, self.name)
        try:
            time.sleep(off_s)
        finally:
            acc_set(True, self.name)
            self.col.mark("ACC ON")
        hit = self.wait_boot(start, 240)
        return start, hit

    def acc_back(self):
        """acc_off 로 끊어 둔 ACC 를 다시 넣고 되읽어 확인한다. (됐는지, 끊겨 있던 초)"""
        off_s = round(time.time() - self.acc_off_at) if self.acc_off_at else 0
        ch = DUTS[self.name]["acc_ch"]
        try:
            acc_set(True, self.name)
            ok, err = True, ""
        except Exception as e:          # noqa: BLE001
            ok, err = False, str(e)
        self.event(kind="acc_restore", ok=ok, ch=ch, off_s=off_s, error=err)
        self.col.mark(f"ACC ON (CH{ch}, {off_s}초 끊겨 있었음): {'OK' if ok else 'NG ' + err}")
        if ok:
            self.acc_off_at = None
        return ok, off_s

    # ---- 설정
    def setting_apply(self, kv, allow_ws=False, add=()):
        """add: {새 키: 그 뒤에 끼워 넣을 기존 키} (2026-12-21). 파일에 없는 키를, 코드에서 바로 앞에 있는 기존 키의 다음 줄에
        넣는다(setting.ini 는 [섹션]이 있어 끝에 붙이면 엉뚱한 섹션에 들어간다). 그 밖의 키는 지금처럼 있는 것만 바꾼다."""
        add = dict(add or {})
        for a, after in add.items():
            if a not in kv or not RE_KEY.match(str(after)) or RE_FORBID.search(str(after)):
                return False, f"add 형식이 안 맞음: {a} (set 에 있는 키: 뒤에 넣을 기존 키)"
        for k, v in kv.items():
            if not RE_KEY.match(k) or "\n" in str(v) or "'" in str(v) or "|" in str(v):
                return False, f"키·값 형식이 안 맞음: {k}"
            if RE_SOUND.search(k) and str(v) != "0":
                return False, f"소리 관련 키는 0 만 넣는다: {k}"
            if allow_ws and k == WS_KEY and str(v) == WS_URL:
                continue                # fake_ws 스텝이 넣는 한 가지 값만 예외
            if RE_FORBID.search(k):
                return False, f"넣지 않기로 한 키(네트워크·서버·계정): {k}"
        if not self.backed_up:
            sd = self.adb.sh(f"ls {INI_SD}", 20)[0] == 0
            rc, _ = self.adb.sh(f"cp -p {INI} {BAK}" + (f" && cp -p {INI_SD} {BAK_SD}" if sd else "") + " && sync", 30)
            want = self.md5(INI)
            if rc != 0 or not want or self.md5(BAK) != want:
                self.adb.sh(f"rm -f {BAK} {BAK_SD}; sync", 20)
                return False, "설정 백업 실패"
            self.backed_up = {"md5": want, "sd": sd, "md5_sd": self.md5(INI_SD) if sd else None}
            self.event(kind="setting_backup", **self.backed_up)
        files = [INI] + ([INI_SD] if self.backed_up["sd"] else [])
        for k, v in kv.items():
            for f in files:
                rc, out = self.adb.sh(f"grep -c '^{k}=' {f}", 20)
                if out.strip() == "0" and k in add:
                    after = add[k]
                    if self.adb.sh(f"grep -c '^{after}=' {f}", 20)[1].strip() != "1":
                        return False, f"{f} 에 기준 키 {after} 가 1개가 아니라 {k} 를 넣지 않음"
                    cr = self.adb.sh(f"grep '^{after}=' {f} | od -An -c | grep -c '\\\\r'", 20)[1].strip() not in ("0", "")
                    self.adb.sh(f"sed -i '/^{after}=/a {k}={v}" + ("\\r" if cr else "") + f"' {f} && sync", 30)
                    self.event(kind="setting_add", key=k, after=after, file=f)
                    rc, out = self.adb.sh(f"grep -c '^{k}=' {f}", 20)
                if out.strip() != "1":
                    return False, f"{f} 에 {k} 가 {out.strip() or '?'}개 (1개여야 함)"
            for f in files:
                self.adb.sh(f"sed -i 's|^{k}=[^\\r]*|{k}={v}|' {f} && sync", 30)
                rc, out = self.adb.sh(f"grep '^{k}=' {f}", 20)
                if out.strip().rstrip("\r") != f"{k}={v}":
                    return False, f"{f} 에 {k} 적용 직후 값이 [{out.strip()}]"
        return True, ""

    def setting_restore(self):
        """백업으로 되돌리고 md5 를 대조한다. 되돌렸으면 True."""
        if not self.backed_up:
            return True
        b = self.backed_up
        ok = False
        for _ in (1, 2):
            self.adb.sh(f"cp -p {BAK} {INI}" + (f" && cp -p {BAK_SD} {INI_SD}" if b["sd"] else "") + " && sync", 30)
            ok = self.md5(INI) == b["md5"] and (not b["sd"] or self.md5(INI_SD) == b["md5_sd"])
            if ok:
                break
        self.event(kind="setting_restore", ok=ok, md5=self.md5(INI), want=b["md5"])
        if ok:
            self.adb.sh(f"rm -f {BAK} {BAK_SD}; sync", 20)
            self.backed_up = None
        return ok

    # ---- 실행
    def tmpfile(self, st):
        """mktemp 로 만들고, 방금 만든 빈 파일·빈 폴더만 지운다. (ok, note, 기록)"""
        cmd = st.get("cmd", "mktemp")
        if not RE_TMP_CMD.match(cmd):
            return False, "허용하지 않는 명령(mktemp [-d] [-p 경로] [틀XXXXXX] 만)", {"cmd": cmd}
        rc, out = self.adb.sh(cmd, 30)
        rec = {"cmd": cmd, "rc": rc, "output": out[:1000]}
        lines = [x for x in out.split("\n") if x.strip()]
        if rc != 0 or len(lines) != 1 or not RE_TMP_PATH.match(lines[0].strip()):
            return False, "mktemp 가 경로 한 줄을 내지 않음", rec
        path = lines[0].strip()
        rec["path"] = path
        _, rec["ls"] = self.adb.sh(f"ls -ld '{path}'", 20)
        ok, note = True, ""
        if st.get("expect") and not re.search(st["expect"], path):
            ok, note = False, "경로가 기대와 다름"
        if st.get("reject") and re.search(st["reject"], path):
            ok, note = False, "경로가 나오면 안 되는 곳임"
        # 비어 있을 때만 지운다(내용이 있으면 이 실행기가 만든 것이 아닐 수 있다)
        self.adb.sh(f"if [ -d '{path}' ]; then rmdir '{path}'; elif [ -f '{path}' ] && [ ! -s '{path}' ]; then rm '{path}'; fi", 20)
        gone = self.adb.sh(f"[ -e '{path}' ] && echo LEFT || echo GONE", 20)[1].strip()
        rec["removed"] = gone == "GONE"
        if gone != "GONE":
            ok, note = False, f"만든 임시 파일을 지우지 못함: {path}"
        return ok, note, rec

    def ishell(self, st):
        """명령 없이 adb shell 을 연다(-tt 로 터미널을 붙인다). 프롬프트를 읽고 send 를 한 줄씩 보낸 뒤 exit."""
        quiet, limit = float(st.get("quiet", 1.5)), float(st.get("timeout", 30))
        p = subprocess.Popen([ADB, "-s", self.adb.serial, "shell", "-tt"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        buf, last = bytearray(), [time.time()]

        def pump():
            while True:
                d = p.stdout.read1(4096)
                if not d:
                    return
                buf.extend(d)
                last[0] = time.time()
        threading.Thread(target=pump, daemon=True).start()

        def settle(need=1):
            end, size = time.time() + limit, len(buf)
            while time.time() < end:
                if len(buf) - size >= need and time.time() - last[0] >= quiet:
                    return True
                if p.poll() is not None:
                    return False
                time.sleep(0.2)
            return False

        def text(frm=0):
            return RE_ANSI.sub("", bytes(buf[frm:]).decode("utf-8", "replace"))
        rec, ok, note = {"send": list(st.get("send") or [])}, True, ""
        try:
            if not settle():
                return False, "프롬프트가 안 나옴", {**rec, "transcript": text()[:4000]}
            prompt = text().split("\n")[-1]
            rec["prompt"] = prompt
            for line in rec["send"]:
                p.stdin.write((line + "\n").encode("utf-8"))
                p.stdin.flush()
                if not settle(len(line)):
                    ok, note = False, f"명령 뒤 출력이 멈추지 않거나 셸이 끝남: {line}"
                    break
            p.stdin.write(b"exit\n")
            p.stdin.flush()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                ok, note = False, "exit 뒤에도 셸이 안 끝나 강제 종료함"
        finally:
            if p.poll() is None:
                p.kill()
        full = text()
        rec.update(transcript=full[:8000], exit_code=p.returncode)
        if ok and st.get("prompt_expect") and not re.search(st["prompt_expect"], prompt):
            ok, note = False, "프롬프트가 기대와 다름"
        if ok and st.get("prompt_reject") and re.search(st["prompt_reject"], full):
            ok, note = False, "나오면 안 되는 프롬프트 문자열이 나옴"
        if ok and st.get("expect") and not re.search(st["expect"], full, re.M):
            ok, note = False, "출력에 기대 문자열이 없음"
        return ok, note, rec

    def push_pull(self, st):
        """PC 에서 만든 시험 파일을 올렸다 받아 해시를 대조한다. 올린 파일과 PC 쪽 파일은 끝나면 지운다."""
        import os
        size, rdir = int(st.get("size_mib", 32)), st.get("remote_dir", "/tmp")
        if not 1 <= size <= 64 or rdir not in PP_DIRS:
            return False, f"크기는 1~64 MiB, 경로는 {PP_DIRS} 만", {"size_mib": size, "remote_dir": rdir}
        rec = {"size_mib": size, "remote_dir": rdir}
        free = self.adb.sh(f"df -k {rdir} | tail -1", 20)[1].split()
        try:
            rec["free_kb"] = int(free[3])
        except (IndexError, ValueError):
            return False, "남은 공간을 읽지 못함", rec
        if rec["free_kb"] < size * 1024 * 2:
            return False, f"남은 공간이 모자람({rec['free_kb']} KiB)", rec
        local, back = self.dir / "pp_local.bin", self.dir / "pp_back.bin"
        remote = f"{rdir}/bench_pp_{time.strftime('%H%M%S')}.bin"
        data = os.urandom(size * 1024 * 1024)
        local.write_bytes(data)
        want = hashlib.sha256(data).hexdigest()
        ok, note = True, ""
        try:
            t = time.time()
            rc, out = self.adb.run("push", str(local), remote, timeout=600)
            rec.update(remote=remote, push_s=round(time.time() - t, 2), push_out=out.strip()[-300:])
            if rc != 0 or "adb: error" in out:
                return False, "push 실패", rec
            t = time.time()
            rc, out = self.adb.run("pull", remote, str(back), timeout=600)
            rec.update(pull_s=round(time.time() - t, 2), pull_out=out.strip()[-300:])
            if rc != 0 or "adb: error" in out or not back.exists():
                return False, "pull 실패", rec
            rec["hash_same"] = hashlib.sha256(back.read_bytes()).hexdigest() == want
            if not rec["hash_same"]:
                ok, note = False, "받은 파일의 해시가 다름"
            for key in ("push", "pull"):
                lim = st.get(f"max_{key}_s")
                if ok and lim and rec[f"{key}_s"] > float(lim):
                    ok, note = False, f"{key} 가 {lim}초를 넘음({rec[key + '_s']}초)"
        finally:
            if "remote" in rec:
                self.adb.sh(f"rm -f '{remote}'", 30)
                rec["removed"] = self.adb.sh(f"[ -e '{remote}' ] && echo LEFT || echo GONE", 20)[1].strip() == "GONE"
                if not rec["removed"]:
                    ok, note = False, f"올린 파일을 지우지 못함: {remote}"
            for f in (local, back):
                if f.exists():
                    f.unlink()
        return ok, note, rec

    # ---- 전원공급기
    def psu(self, st):
        if not DUTS[self.name].get("psu"):
            return False, "이 장비는 전원공급기 스텝을 쓰지 않음(랙은 전원이 6대 공통이라 전압을 못 바꾼다). 회사 PC 벤치에서 돌린다", {}
        if not self.spec.get("allow_psu"):
            return False, "spec 에 allow_psu 가 없음(PSU 는 XVD302 두 대와 IX3000, KP2 가 같이 쓴다)", {}
        if st.get("restore"):
            if self.psu_home is None:
                return True, "바꾼 적이 없어서 그대로 둠", {}
            ok, sm = self.psu_back()
            if not ok:
                return False, "처음 전압으로 되돌리지 못함", {"after": sm}
            lost = self.psu_adb_check()
            return (not lost), lost, {"after": sm, "adb_lost": bool(lost)}
        volts = round(float(st["volts"]), 2)
        if not PSU_MIN <= volts <= PSU_MAX:
            return False, f"전압 {volts}V 는 허용 범위({PSU_MIN}~{PSU_MAX}V) 밖", {}
        before = psu_sample()
        rec = {"volts": volts, "before": before}
        if self.psu_home is None:
            if before["model"] != PSU_MODEL or not before["out"] or before["mode"] != "cv":
                return False, f"PSU 상태가 예상과 다름(모델 {before['model']}, 출력 {before['out']}, 모드 {before['mode']}) -> 건드리지 않음", rec
            if not PSU_HOME[0] <= float(before["vset"]) <= PSU_HOME[1]:
                return False, f"시작 설정 전압이 {before['vset']}V (기대 {PSU_HOME[0]}~{PSU_HOME[1]}V). 사람이 쓰는 중일 수 있어 건드리지 않음", rec
            # 잠금을 먼저 만들고 나서 다른 장비를 본다(verify_trigger 는 반대로 자기 잠금을 잡은 뒤 이 파일을 본다. 그래야 틈이 없다)
            try:
                fd = os.open(PSU_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except OSError:
                return False, f"PSU 잠금이 이미 있음: {psu_lock_read()}", rec
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "dut": self.name, "home": before["vset"], "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "run": str(self.dir)}, f, ensure_ascii=False)
            end = time.time() + float(st.get("wait_s", 300))
            busy = psu_mate_busy()
            while busy and time.time() < end:
                time.sleep(10)
                busy = psu_mate_busy()
            if busy:
                PSU_LOCK.unlink()
                return False, "같은 PSU 를 쓰는 장비의 검증1 이 도는 중: " + ", ".join(busy), rec
            self.psu_home = float(before["vset"])
        if volts < self.psu_home - 0.5 and self.psu_low_at is None:
            up = self.uptime()
            if up is not None and up < PSU_MIN_UPTIME_S:
                rec["waited_uptime_s"] = round(PSU_MIN_UPTIME_S - up)
                self.col.mark(f"부팅 뒤 {up:.0f}초라 전압을 내리기 전에 {PSU_MIN_UPTIME_S - up:.0f}초 기다림")
                time.sleep(PSU_MIN_UPTIME_S - up)
        ok, after = psu_apply(volts)
        rec["after"] = after
        if ok and volts < self.psu_home - 0.5 and self.psu_low_at is None:
            self.psu_low_at = time.time()
        return ok, "" if ok else f"전압이 {volts}V 로 따라오지 않음", rec

    def uptime(self):
        rc, out = self.adb.sh("cat /proc/uptime", 15)
        try:
            return float(out.split()[0]) if rc == 0 else None
        except (ValueError, IndexError):
            return None

    def psu_adb_check(self, wait_s=90):
        """전압을 되돌린 뒤 adb 가 살아 있는지 본다. 살아 있으면 "". 끊겼으면 설명(복구했으면 그 결과까지)."""
        end = time.time() + wait_s
        while time.time() < end:
            if self.adb.alive():
                return ""
            time.sleep(5)
        self.col.mark(f"PSU 복귀 뒤 {wait_s}초 동안 adb 가 안 붙음")
        self.event(kind="adb_lost_after_psu")
        if not self.spec.get("allow_acc"):
            return f"전압 복귀 뒤 adb 끊김({wait_s}초). 장비가 멈춘 것인지 adb 용 USB 만 죽은 것인지는 이 로그로 알 수 없음. spec 에 allow_acc 가 없어 복구하지 않음"
        _, hit = self.acc_cycle(25)
        back = self.adb.alive()
        self.event(kind="adb_recover", booted=bool(hit), adb=back)
        return (f"전압 복귀 뒤 adb 끊김({wait_s}초). 장비가 멈춘 것인지 adb 용 USB 만 죽은 것인지는 이 로그로 알 수 없음. "
                f"ACC 사이클(CH{DUTS[self.name]['acc_ch']}, 다른 장비도 같이 재부팅됨)로 복구: " + ("adb 다시 붙음" if back else "실패"))

    def psu_back(self):
        """처음 전압으로 되돌리고 잠금을 지운다. 못 되돌리면 잠금을 남겨 둔다(다른 장비 검증이 시작하지 않게)."""
        if self.psu_low_at is not None:
            left = PSU_MIN_LOW_S - (time.time() - self.psu_low_at)
            if left > 0:
                self.col.mark(f"전압을 내린 지 {PSU_MIN_LOW_S - left:.0f}초라 되돌리기 전에 {left:.0f}초 기다림")
                time.sleep(left)
            self.psu_low_at = None
        ok, sm = psu_apply(self.psu_home)
        self.event(kind="psu_restore", ok=ok, home=self.psu_home, after=sm)
        self.col.mark(f"PSU 원복 {self.psu_home}V: {'OK' if ok else 'NG'} (설정 {sm.get('vset')}V, 측정 {sm.get('v')}V)")
        if ok:
            self.psu_home = None
            try:
                PSU_LOCK.unlink()
            except OSError:
                pass
        return ok, sm

    def run_case(self, case):
        cid = case["id"]
        base = self.col.count()         # wait/absent 가 보는 시작 줄(마지막 재부팅이 있으면 그 뒤로 옮긴다)
        self.col.mark(f"TC {cid} 시작: {case.get('name', '')}")
        self.event(kind="tc_start", tc=cid, name=case.get("name", ""), line=base + 1)
        outcome, steps, changed = "통과", [], False
        for no, st in enumerate(case["steps"], 1):
            do, rec = st["do"], {"kind": "step", "tc": cid, "no": no, "do": st["do"]}
            ok, note = True, ""
            try:
                if do == "setting":
                    ok, note = self.setting_apply(st["set"], add=st.get("add"))
                    changed = changed or bool(self.backed_up)
                    rec["set"] = st["set"]
                    if st.get("add"):
                        rec["add"] = st["add"]
                elif do == "reboot":
                    start, hit = self.reboot()
                    base, ok = start, bool(hit)
                    rec.update(boot_line=hit[0] if hit else None, version=self.version() if hit else "")
                    note = "" if hit else "부팅 완료 줄이 안 나옴"
                elif do == "acc_cycle":
                    if DUTS[self.name].get("rack"):
                        # 랙은 B+ 가 살아 있어 ACC 를 끊어도 꺼지지 않고 Guard 로 간다(2026-12-29 실측). 부팅 완료를 기다리는 이 스텝은 못 쓴다
                        ok, note = False, "이 장비는 acc_cycle 을 쓰지 않음(랙은 ACC 를 끊어도 꺼지지 않아 재부팅이 없다). 회사 PC 벤치에서 돌린다"
                    elif not self.spec.get("allow_acc"):
                        ok, note = False, "spec 에 allow_acc 가 없음(ACC 는 두 장비가 같은 채널)"
                    else:
                        start, hit = self.acc_cycle(int(st.get("off_s", 20)))
                        base, ok = start, bool(hit)
                        rec.update(boot_line=hit[0] if hit else None)
                        note = "" if hit else "ACC 를 넣은 뒤 부팅 완료 줄이 안 나옴(꺼지지 않았을 수도 있다)"
                elif do == "acc_off":
                    if not DUTS[self.name].get("rack"):
                        ok, note = False, "이 장비는 acc_off 를 쓰지 않음(회사 PC 벤치는 두 장비가 같은 ACC 채널). 랙 장비 전용"
                    elif not self.spec.get("allow_acc"):
                        ok, note = False, "spec 에 allow_acc 가 없음"
                    elif self.acc_off_at is not None:
                        ok, note = False, "ACC 가 이미 끊겨 있음(acc_on 없이 acc_off 를 두 번)"
                    else:
                        base = self.col.count()
                        self.col.mark(f"ACC OFF (CH{DUTS[self.name]['acc_ch']}, 기다리지 않음)")
                        acc_channel(self.name)              # 채널 이름이 다르면 여기서 멈춘다(아직 아무것도 안 건드림)
                        self.acc_off_at = time.time()       # 끊는 도중 오류가 나도 TC 끝에서 다시 넣도록 먼저 적는다
                        acc_set(False, self.name)
                        rec.update(ch=DUTS[self.name]["acc_ch"])
                elif do == "acc_on":
                    if self.acc_off_at is None:
                        note = "끊은 적이 없어서 그대로 둠"
                    else:
                        ok, off_s = self.acc_back()
                        rec.update(ch=DUTS[self.name]["acc_ch"], off_s=off_s)
                        note = "" if ok else "ACC 를 다시 넣지 못함"
                elif do == "wait":
                    rx, end, hit = re.compile(st["pattern"]), time.time() + float(st.get("timeout", 60)), None
                    while time.time() < end and not hit:
                        hit = self.col.find(rx, base)
                        if not hit:
                            time.sleep(1.5)
                    ok = bool(hit)
                    rec.update(pattern=st["pattern"], line=hit[0] if hit else None, text=hit[1][:300] if hit else "",
                               from_line=base + 1)
                    note = "" if hit else f"{st.get('timeout', 60)}초 안에 안 나옴"
                elif do == "absent":
                    time.sleep(3)
                    hit = self.col.find(re.compile(st["pattern"]), base)
                    ok = not hit
                    rec.update(pattern=st["pattern"], line=hit[0] if hit else None, text=hit[1][:300] if hit else "",
                               from_line=base + 1, to_line=self.col.count())
                    note = "" if ok else "나오면 안 되는 줄이 나옴"
                elif do == "shell":
                    rc, out = self.adb.sh(st["cmd"], int(st.get("timeout", 60)))
                    rec.update(cmd=st["cmd"], rc=rc, output=out[:4000])
                    self.col.mark(f"TC {cid} 스텝 {no} 셸: {st['cmd']}")
                    for ln in out.split("\n")[:200]:
                        self.col.mark("  | " + ln)
                    if st.get("expect"):
                        ok = bool(re.search(st["expect"], out))
                        rec["expect"] = st["expect"]
                        note = "" if ok else "출력에 기대 문자열이 없음"
                elif do == "sleep":
                    time.sleep(float(st["seconds"]))
                    rec["seconds"] = st["seconds"]
                elif do in ("tmpfile", "ishell", "push_pull"):
                    ok, note, more = getattr(self, do)(st)
                    rec.update(more)
                    self.col.mark(f"TC {cid} 스텝 {no} {do}: " + json.dumps(
                        {k: v for k, v in more.items() if k not in ("transcript", "output")}, ensure_ascii=False)[:600])
                    for ln in str(more.get("transcript") or "").split("\n")[:200]:
                        self.col.mark("  | " + ln)
                elif do == "psu":
                    ok, note, more = self.psu(st)
                    rec.update(more)
                    if st.get("restore"):
                        rec["restore"] = True
                    self.col.mark(f"TC {cid} 스텝 {no} psu: " + json.dumps(more, ensure_ascii=False)[:600])
                elif do == "fake_ws":
                    ok, note = self.ws_start(cid, st.get("opts"))
                    changed = changed or bool(self.backed_up)
                    rec.update(opts=st.get("opts") or {}, url=WS_URL, log=str(self.ws["log"]) if self.ws else "")
                elif do in ("ws_wait", "ws_absent"):
                    if not self.ws:
                        ok, note = False, "fake_ws 스텝이 먼저 있어야 함"
                    elif do == "ws_wait":
                        need, end, hits = int(st.get("count", 1)), time.time() + float(st.get("timeout", 60)), []
                        while time.time() < end:
                            hits = self.ws_match(st)
                            if len(hits) >= need:
                                break
                            time.sleep(1.5)
                        ok = len(hits) >= need
                        rec.update(ev=st["ev"], match=st.get("match") or {}, need=need, found=len(hits),
                                   ws_lines=[n for n, _ in hits[:20]], first=hits[0][1] if hits else None)
                        note = "" if ok else f"{st.get('timeout', 60)}초 안에 {need}건이 안 됨(나온 것 {len(hits)}건)"
                    else:
                        time.sleep(float(st.get("after", 3)))
                        hits = self.ws_match(st)
                        ok = not hits
                        rec.update(ev=st["ev"], match=st.get("match") or {}, found=len(hits), ws_lines=[n for n, _ in hits[:20]],
                                   first=hits[0][1] if hits else None, total_lines=len(self.ws_events()))
                        note = "" if ok else "나오면 안 되는 사건이 나옴"
                else:
                    ok, note = False, f"모르는 스텝: {do}"
            except Exception as e:                      # noqa: BLE001
                ok, note = False, f"실행 오류: {e}"
            rec.update(ok=ok, note=note)
            self.event(**rec)
            steps.append(rec)
            say(f"  {cid} 스텝 {no} {do}: {'OK' if ok else 'NG ' + note}")
            if not ok:
                outcome = "미실행" if do in ("setting", "reboot", "acc_cycle", "acc_off", "acc_on", "fake_ws", "psu") else "실패"
                if rec.get("adb_lost"):
                    outcome = "확인 필요"      # 판정 스텝은 끝났을 수 있다. 장비 문제인지 adb 문제인지 사람이 본다
                break
        self.ws_stop()                  # 가짜 서버를 내리고 adb reverse 를 푼다(설정 원복은 아래에서)
        restore_note = ""
        if self.acc_off_at is not None:  # ACC 부터 다시 넣는다(설정 원복의 재부팅은 ACC 가 들어온 상태에서 해야 한다)
            ok, off_s = self.acc_back()
            if ok:
                restore_note = f"ACC 다시 넣음({off_s}초 끊겨 있었음). "
                time.sleep(15)          # Guard 에서 Active 로 돌아올 시간
            else:
                restore_note = f"ACC 원복 실패(CH{DUTS[self.name]['acc_ch']} 가 꺼진 채일 수 있음). "
                outcome = "확인 필요"
        if self.psu_home is not None:   # 전압부터 되돌린다(설정 원복의 재부팅은 정상 전압에서 해야 한다)
            home = self.psu_home
            if self.psu_back()[0]:
                lost = self.psu_adb_check(240)      # 전압이 낮아 꺼졌던 장비가 다시 올라와 adb 가 붙을 때까지
                restore_note = f"PSU {home}V 원복 확인, " + ("adb 연결됨. " if not lost else lost + ". ")
                if lost:
                    outcome = "확인 필요"
            else:
                restore_note = f"PSU 원복 실패(처음 {home}V). 잠금 {PSU_LOCK} 을 남겨 둠. "
                outcome = "확인 필요"
        if self.backed_up:
            if self.setting_restore():
                _, hit = self.reboot()
                restore_note += "설정 원복 md5 일치, 재부팅 " + ("완료" if hit else "뒤 부팅 완료 줄 없음")
            else:
                restore_note += f"설정 원복 실패. 백업 {BAK} 을 남겨 둠"
                outcome = "확인 필요"
        self.col.mark(f"TC {cid} 끝: {outcome}")
        self.event(kind="tc_done", tc=cid, outcome=outcome, restore=restore_note, line=self.col.count())
        self.results.append({"id": cid, "name": case.get("name", ""), "outcome": outcome, "steps": steps, "restore": restore_note})
        return "원복 실패" not in restore_note

    def run(self):
        if not self.adb.alive():
            raise SystemExit(f"{self.name} adb 연결 없음")
        if self.adb.sh(f"ls {BAK}", 20)[0] == 0:
            raise SystemExit(f"앞 실행의 설정 백업 {BAK} 이 남아 있음 -> 시작하지 않음(사람이 확인)")
        if self.spec.get("allow_psu") and DUTS[self.name].get("psu"):
            left = psu_recover()
            if left != "잠금 없음":
                say("PSU: " + left)
            if PSU_LOCK.exists():
                raise SystemExit(f"PSU 잠금 {PSU_LOCK} 이 남아 있음 -> 시작하지 않음")
        pre = {"version": self.version(), "md5": self.md5(INI)}
        say(f"{self.name} 시작: 버전 {pre['version']}, setting.ini {pre['md5']}, 실행 폴더 {self.dir}")
        self.event(kind="run_start", dut=self.name, **pre)
        self.col.start()
        t_end = time.time() + 30
        while self.col.cur is None and time.time() < t_end:
            time.sleep(1)
        try:
            for case in self.spec["cases"]:
                if not self.run_case(case):
                    say("원복 실패 -> 남은 TC 를 돌리지 않음")
                    break
        finally:
            self.ws_stop()
            if self.acc_off_at is not None:     # TC 도중에 끊겨도 ACC 는 다시 넣는다
                try:
                    self.acc_back()
                except Exception as e:          # noqa: BLE001
                    say(f"ACC 원복 중 오류: {e}")
            if self.psu_home is not None:       # TC 도중에 끊겨도 전압은 되돌린다
                try:
                    self.psu_back()
                except Exception as e:          # noqa: BLE001
                    say(f"PSU 원복 중 오류: {e}")
            time.sleep(3)
            post = {"version": self.version(), "md5": self.md5(INI)}
            self.event(kind="run_end", **post)
            self.col.close()
            self.ev.close()
            lines = [f"{self.name}  {self.dir.name}", f"버전: 시작 {pre['version']} / 끝 {post['version']}",
                     f"setting.ini md5: 시작 {pre['md5']} / 끝 {post['md5']} ({'같음' if pre['md5'] == post['md5'] else '다름'})", ""]
            for r in self.results:
                lines.append(f"{r['id']}  {r['outcome']}  {r['name']}")
                for s in r["steps"]:
                    extra = ""
                    if s.get("line"):
                        extra = f" L{s['line']}"
                    elif s.get("boot_line"):
                        extra = f" 부팅 완료 L{s['boot_line']}"
                    elif s.get("ws_lines"):
                        extra = f" ws_{r['id']}.jsonl L" + ",L".join(str(n) for n in s["ws_lines"][:6]) + f" ({s.get('found')}건)"
                    lines.append(f"    {s['no']}. {s['do']} {'OK' if s['ok'] else 'NG'}{extra} {s.get('note', '')}".rstrip())
                if r["restore"]:
                    lines.append(f"    원복: {r['restore']}")
            (self.dir / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
            print("\n".join(lines))
            print("RUN_DIR", self.dir)


def cmd_state(name):
    a = Adb(DUTS[name]["serial"])
    if not a.alive():
        raise SystemExit(f"{name} adb 연결 없음")
    rc, out = a.sh(f"cat /version; md5sum {INI}; ls -t /mnt/user0/syslog_2* | head -1; ls {BAK} 2>&1 | head -1", 30)
    print(out)


def cmd_preflight(name):
    """검증1 을 시작하기 전에 보는 장비 상태. 읽기만 하고 아무것도 바꾸지 않는다.
    결과는 JSON 한 줄({"ok", "problems", "version"})로 찍고, 문제가 있으면 종료 코드 1."""
    problems, version = [], ""
    a = Adb(DUTS[name]["serial"])
    if not a.alive():
        problems.append("adb 연결 없음(%s). 전원과 USB 를 확인" % DUTS[name]["serial"])
    else:
        rc, out = a.sh("cat /version", 20)
        version = out.strip().splitlines()[0][:60] if rc == 0 and out.strip() else ""
        if not version:
            problems.append("버전을 읽지 못함. 부팅이 끝났는지 확인")
        rc, out = a.sh(f"ls {BAK} {BAK_SD} 2>/dev/null", 20)
        left = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("/")]
        if left:
            problems.append("앞 실행의 설정 백업이 남아 있음(%s). 설정 원복이 안 끝난 상태" % ", ".join(left))
        rc, out = a.sh(f"grep -c '^{WS_KEY}=.*:{WS_PORT}/' {INI}", 20)
        if out.strip().splitlines()[-1:] not in ([], ["0"]) and rc == 0:
            problems.append("%s 이 시험용 가짜 서버 주소로 남아 있음" % WS_KEY)
        rc, out = a.sh(f"[ -s {INI} ] && echo OK", 20)
        if "OK" not in out:
            problems.append("setting.ini 가 없거나 비어 있음")
    if DUTS[name].get("psu") and PSU_LOCK.exists():
        problems.append("전원공급기 전압을 바꿔 둔 잠금이 남아 있음(%s)" % PSU_LOCK.name)
    if DUTS[name].get("rack"):
        # 랙 장비는 ACC 릴레이가 장비마다 따로다. 채널 이름이 맞고 켜져 있는지 읽기만 한다.
        try:
            if not acc_channel(name).get("on"):
                problems.append("ACC 릴레이 CH%d 가 꺼져 있음" % DUTS[name]["acc_ch"])
        except Exception as e:
            problems.append("ACC 릴레이 확인 실패: %s" % str(e)[:160])
    print(json.dumps({"ok": not problems, "dut": name, "version": version, "problems": problems}, ensure_ascii=False))
    raise SystemExit(0 if not problems else 1)


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "psu_state":
        print(json.dumps({"psu": psu_sample(), "lock": psu_lock_read(), "mate_busy": psu_mate_busy()}, ensure_ascii=False, indent=1))
        raise SystemExit(0)
    if len(sys.argv) == 2 and sys.argv[1] == "psu_recover":
        print(psu_recover())
        raise SystemExit(0)
    if len(sys.argv) < 3 or sys.argv[2] not in DUTS:
        raise SystemExit(__doc__)
    if sys.argv[1] == "state":
        cmd_state(sys.argv[2])
    elif sys.argv[1] == "preflight":
        cmd_preflight(sys.argv[2])
    elif sys.argv[1] == "run":
        Runner(sys.argv[2], sys.argv[3]).run()
    else:
        raise SystemExit(__doc__)
