# -*- coding: utf-8 -*-
"""완료된 일감의 검증 TC 를 랙 하네스용 회귀 시트로 내보낸다.

    python make_regress.py            CRX_regress.xlsx 를 만들고 검사한다
    python make_regress.py --publish  검사를 통과하면 검토함 rack_export\\regress\\ 에도 올린다

넣는 기준: 검증1 통과 + 검증2 동의인 TC 만. 직접 시험·미실행·반박은 넣지 않는다.
검증1 스펙을 그대로 복사하지 않는다. 검증1 스펙의 SHELL_CHECK 기대값은 "명령이 돌았다"는 완료 표시라서
(판정은 사람이 uart.log 를 읽고 했다) 그대로 두면 회귀 시험이 항상 통과한다. 여기서는 기대값을
하네스가 스스로 판정할 수 있는 문자열로 다시 적는다. 다시 적은 스텝은 비고에 적는다.
열 구성은 랙 정기 시트 spec_v2.xlsx 와 같다. 랙 원본 시트는 건드리지 않는다(편입은 랙 PC 세션이 한다).
"""
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC_V2 = os.path.join(os.path.dirname(HERE), "spec", "spec_v2.xlsx")
EXPORT = os.environ.get("QA_REGRESS_EXPORT") or r"\\fs2\TEAM_ds1\FW팀\박상진\검토함\rack_export\regress"   # 환경변수는 시험용
HEADERS = ["출처", "TC_ID", "PRODUCT", "TC_NAME", "TEST_PURPOSE", "STEP", "TEST_METHOD", "TYPE", "VALUE",
           "FAIL", "TIMEOUT", "TIMEOUT_FROM", "MATCH", "ORDERED", "SCOPE", "TAG", "CAPTURE", "BLOCKED_BY", "비고"]
RE_SOUND = re.compile(r"SOUND|SPEAKER|VOLUME|BEEP|BUZZ", re.I)


def A(action):
    return (0, "자극: " + action, "ACTION", action, None, None, None, None)


def C(no, value, timeout, method="", match="CONTAINS"):
    return (no, method or value, "CHECK", value, timeout, "ACTION", match, None)


def N(no, value, method=""):
    return (no, method or "없어야 함: " + value, "ABSENT", value, None, "ACTION", "CONTAINS", "TC")


def SC(no, cmd, expect, method=""):
    return (no, method or cmd, "SHELL_CHECK", "%s::%s" % (cmd, expect), 30, "ACTION", "REGEX", None)


# 일감 번호만 쓰면 프로젝트가 달라도 번호가 겹친다(IX-163 과 CRX3212-163). CRX3212 는 예전 그대로 두고 나머지는 글자를 붙인다.
ID_PREFIX = {"CRX3212": "", "XVD302": "X", "IX": "I", "TRX": "T", "XVM": "M", "PNX": "P"}


def make_id(issue, n):
    proj, _, num = str(issue).rpartition("-")
    return "J%s%s_%02d" % (ID_PREFIX.get(proj, proj[:1].upper()), re.sub(r"\D", "", num), int(n))


def case(issue, n, product, name, purpose, steps, note):
    """한 TC 의 행들. TC_ID 는 J<일감 숫자>_<두 자리>. 비고는 첫 행에만 적는다."""
    tc_id = make_id(issue, n)
    tag = "regression,jira,%s" % issue
    rows = []
    for i, (no, method, typ, value, timeout, tfrom, match, scope) in enumerate(steps):
        rows.append(["Jira", tc_id, product, name, purpose, no, method, typ, value, None, timeout, tfrom, match,
                     "Y", scope, tag, None, None, note if i == 0 else None])
    return rows


CASES = []
# 손으로 적은 일감의 수정 커밋과 통과를 확인한 펌웨어(자동 반영분은 store 에서 온다)
NEEDS = {"CRX3212-705": {"commit": "a5609610", "verifiedOn": "trx3208", "verifiedFw": "X705.1"}}

# ---- CRX3212-705 (USB ADB, 커밋 a5609610). 검증1 2026-12-15 회사 PC trx3208 X705.1, 검증2 동의.
I705 = "CRX3212-705"
B705 = "CRX3212-705 커밋 a5609610 / 검증1 2026-12-15 회사 PC trx3208 X705.1 통과, 검증2 동의 / 원래 TC %s / "
P705 = "[CRX3212-705] USB ADB 패키지 추가 뒤에도 %s"
CASES += case(I705, 1, "CRX,TRX", "USB_ADB_인자_없이_부팅하면_legacy_tacho", P705 % "bootargs 에 usb_mode 가 없으면 기존 tacho 모드로 뜨는지", [
    A("HARD_REBOOT"),
    C(1, "RecorderFWVersion", 300, "부팅 완료(버전 줄)"),
    SC(2, "grep -q 'crx3212\\.usb_mode' /proc/cmdline && echo UMODE_PRESENT || echo UMODE_ABSENT", "UMODE_ABSENT",
       "전제: 커널 인자에 crx3212.usb_mode 없음"),
    SC(3, "/opt/usb-adb/usb-adb status", "USB mode: legacy tacho", "usb-adb status: legacy tacho"),
    SC(4, "/opt/usb-adb/usb-adb status", "USB ADB: stopped", "usb-adb status: ADB 꺼짐"),
    SC(5, "[ -f /run/usb-adb.active ] && echo ACTIVE_PRESENT || echo ACTIVE_ABSENT", "ACTIVE_ABSENT",
       "/run/usb-adb.active 없음"),
    N(6, "USB ADB: daemon did not become ready"),
    N(7, "USB ADB: kernel/module version mismatch"),
    N(8, "USB ADB: tacho serial is active"),
], B705 % "TC-01" + "스텝 2 는 판정형으로 다시 적음(원래 cat /proc/cmdline 을 사람이 읽음), 이 명령은 장비에서 아직 안 돌림 / "
   "스텝 3~5 는 원래 명령 그대로, 기대값만 통과 때 실제 출력으로 바꿈 / 랙 bootargs 에 usb_mode 가 있으면 스텝 2 에서 실패하는 것이 맞다(전제 불일치)")
CASES += case(I705, 4, "CRX,TRX", "USB_ADB_커널_릴리스와_가젯_모듈", P705 % "커널 릴리스가 패키지와 같고 가젯 모듈이 있는지", [
    SC(1, '[ "$(uname -r)" = "$(cat /opt/usb-adb/kernel.release)" ] && echo KREL_MATCH || echo KREL_MISMATCH', "KREL_MATCH",
       "uname -r 과 kernel.release 가 같음"),
    SC(2, "find /lib/modules/$(uname -r) -name usb_f_fs.ko", r"/usb_f_fs\.ko", "usb_f_fs.ko 있음"),
    SC(3, "find /lib/modules/$(uname -r) -name g_ffs.ko", r"/g_ffs\.ko", "g_ffs.ko 있음"),
], B705 % "TC-04" + "명령은 원래와 같고(끝의 완료 표시 echo 만 뺌) 기대값을 통과 때 실제 출력으로 바꿈")
CASES += case(I705, 6, "CRX,TRX", "USB_ADB_기존_g_serial_모듈_유지", P705 % "기존 g_serial.ko 가 남아 있는지", [
    SC(1, "find /lib/modules/$(uname -r) -name g_serial.ko", r"/g_serial\.ko", "g_serial.ko 있음"),
], B705 % "TC-06" + "명령은 원래와 같고(끝의 완료 표시 echo 만 뺌) 기대값을 통과 때 실제 출력으로 바꿈")
CASES += case(I705, 8, "CRX,TRX", "USB_ADB_이더넷_ADB_없음", P705 % "이더넷 ADB 실행 파일·부팅 훅이 들어가지 않았는지", [
    SC(1, "[ -e /usr/sbin/adbd_eth ] && echo ETH_PRESENT || echo ETH_ABSENT", "ETH_ABSENT", "/usr/sbin/adbd_eth 없음"),
    SC(2, "[ -e /etc/init.d/S99ethernet-adb ] && echo ETHHOOK_PRESENT || echo ETHHOOK_ABSENT", "ETHHOOK_ABSENT",
       "S99ethernet-adb 없음"),
], B705 % "TC-08" + "명령은 원래와 같고 기대값을 통과 때 실제 출력으로 바꿈")
CASES += case(I705, 9, "CRX,TRX", "USB_ADB_수동_설치_훅_없음", P705 % "수동 설치 때의 부팅 훅·폴더가 남아 있지 않은지", [
    SC(1, "grep -q '^# USB-ADB legacy boot hook$' /etc/init.d/S50mosquitto 2>/dev/null && echo LEGACYHOOK_PRESENT || echo LEGACYHOOK_ABSENT",
       "LEGACYHOOK_ABSENT", "S50mosquitto 에 legacy boot hook 줄 없음"),
    SC(2, "[ -e /mnt/user0/usb-adb ] && echo MANUAL_PRESENT || echo MANUAL_ABSENT", "MANUAL_ABSENT", "/mnt/user0/usb-adb 없음"),
], B705 % "TC-09" + "스텝 1 은 판정형으로 다시 적음(원래 grep -h 출력을 사람이 읽음), 이 명령은 장비에서 아직 안 돌림 / "
   "스텝 2 는 원래 명령 그대로. 주의: 수동 설치 이력이 있는 랙 장비는 실패할 수 있다(FW 결함이 아니라 장비 상태)")


# ---- 승인된 자동 후보 (store\*.json). 현황판에서 "회귀에 넣기"를 누르면 검토함 서버가 여기에 적는다.
#      기대값은 검증1 때의 실제 출력으로 검산된 것이다(qa-review\regress_candidates.py).
STORE = os.path.join(HERE, "store")
RACK_PRODUCT = {"crx3212": "CRX", "trx3208": "TRX", "vmc8pro": "VMC", "xvm508": "XVM"}     # 랙 하네스가 도는 제품만
XVD_OUT = os.path.join(HERE, "XVD_regress.json")


def tc_id(issue, no):
    return make_id(issue, int(re.sub(r"\D", "", str(no)) or 0))


def safe_name(text):
    return re.sub(r"_+", "_", re.sub(r"[^0-9A-Za-z가-힣]+", "_", str(text or ""))).strip("_")[:60] or "이름_없음"


def load_store():
    out = []
    if os.path.isdir(STORE):
        for name in sorted(os.listdir(STORE)):
            if name.endswith(".json"):
                with open(os.path.join(STORE, name), encoding="utf-8") as f:
                    out.append(json.load(f))
    return out


def store_rows(taken):
    """승인된 하네스 후보를 시트 행으로. (행들, 건너뛴 것 설명들)"""
    rows, skipped = [], []
    for st in load_store():
        if st.get("harness") != "bench":
            continue
        product = RACK_PRODUCT.get(str(st.get("device")))
        for c in st.get("cases") or []:
            tid = tc_id(st["issueKey"], c["no"])
            if not product:
                skipped.append("%s: 장비 %s 는 랙 하네스 대상이 아님" % (tid, st.get("device")))
                continue
            if tid in taken:
                skipped.append("%s: 손으로 적은 같은 번호가 이미 있어 자동 후보는 넣지 않음" % tid)
                continue
            steps, n, bad = [], 0, ""
            for s in c.get("steps") or []:
                do = s.get("do")
                if do == "ACTION":
                    steps.append(A(str(s.get("action"))))
                    continue
                n += 1
                if do == "CHECK":
                    steps.append(C(n, s["pattern"], int(float(s.get("timeout") or 300)), match=s.get("match") or "CONTAINS"))
                elif do == "ABSENT":
                    steps.append(N(n, s["pattern"]))
                elif do == "SHELL_CHECK":
                    steps.append(SC(n, s["cmd"], s["expect"]))
                else:
                    bad = "스텝 종류 %s 는 아직 자동으로 시트에 못 넣음" % do
                    break
            if bad or not steps:
                skipped.append("%s: %s" % (tid, bad or "스텝 없음"))
                continue
            if st.get("origin") == "escape":
                note = "자동 반영(유출 결함): %s 재발 방지 TC / 초안은 Claude 가 일감과 수정 커밋으로 작성 / 회사 PC %s 에서 한 번 돌려 통과(FW %s), 기대값은 그때 출력으로 검산 / 수정 전 펌웨어에서 실패하는지는 확인 안 함 / 승인 %s" % (
                    st["issueKey"], st.get("device"), st.get("fw") or "모름", str(st.get("approvedAt"))[:10])
            else:
                note = "자동 반영: %s 커밋 %s / 검증1 %s 통과, 검증2 동의 / 원래 %s / 명령은 검증1 그대로, 기대값은 그때의 실제 출력으로 검산 / 승인 %s" % (
                    st["issueKey"], str(st.get("sha"))[:8], st.get("device"), c["no"], str(st.get("approvedAt"))[:10])
            new = case(st["issueKey"], int(re.sub(r"\D", "", c["no"])), product, safe_name(c.get("name")),
                       "[%s] %s" % (st["issueKey"], c.get("purpose") or ""), steps, note)
            errs = check(new, quiet_base=True)
            if errs:
                skipped.append("%s: 검사에서 걸림 — %s" % (tid, errs[0]))
                continue
            rows += new
            taken.add(tid)
    return rows, skipped


def build_xvd():
    """승인된 XVD 후보를 회사 PC 실행기(xvd_run.py)용 spec 으로. 랙으로는 보내지 않는다."""
    cases, skipped, need_psu = [], [], False
    for st in load_store():
        if st.get("harness") != "xvd":
            continue
        for c in st.get("cases") or []:
            tid, steps, bad = tc_id(st["issueKey"], c["no"]), [], ""
            for s in c.get("steps") or []:
                do = s.get("do")
                if do == "shell":
                    steps.append({"do": "shell", "cmd": s["cmd"], "expect": s["expect"]})
                elif do == "wait":
                    d = {"do": "wait", "pattern": s["pattern"], "timeout": int(float(s.get("timeout") or 120))}
                    m = re.match(r"^([A-Z][a-z]{2} +\d+ [\d:]{8}) ", str(s.get("matched") or ""))
                    if m:
                        d["seen"] = m.group(1)       # 검증1 때 그 줄이 찍힌 시각(초). 실행기는 안 읽고, 랙으로 옮길 때 쓴다
                    steps.append(d)
                elif do == "absent":
                    steps.append({"do": "absent", "pattern": s["pattern"]})
                elif do == "reboot":
                    steps.append({"do": "reboot"})
                elif do == "setting":
                    d = {"do": "setting", "set": s.get("set") or {}}
                    if s.get("add"):
                        d["add"] = s["add"]
                    steps.append(d)
                elif do == "psu":
                    if s.get("restore"):
                        steps.append({"do": "psu", "restore": True})
                    elif s.get("volts") is not None:
                        steps.append({"do": "psu", "volts": float(s["volts"])})
                    else:
                        bad = "psu 스텝에 전압 값이 없음(후보를 다시 만들어야 함)"
                        break
                    need_psu = True
                elif do == "sleep":
                    steps.append({"do": "sleep", "seconds": float(s.get("seconds") or 10)})
                elif do == "fake_ws":
                    steps.append({"do": "fake_ws", "opts": s.get("opts") or {}})
                elif do in ("ws_wait", "ws_absent"):
                    d = {"do": do, "ev": s.get("ev"), "match": s.get("match") or {}}
                    if do == "ws_wait":
                        d.update(count=int(s.get("need") or 1), timeout=90)
                    steps.append(d)
                else:
                    bad = "스텝 종류 %s 는 회귀 spec 에 못 넣음" % do
                    break
            if bad or not steps:
                skipped.append("%s: %s" % (tid, bad or "스텝 없음"))
                continue
            cases.append({"id": tid, "name": "%s %s" % (st["issueKey"], c.get("name") or ""), "issue": st["issueKey"],
                          "device": st.get("device"), "purpose": c.get("purpose") or "", "flags": c.get("flags") or [], "steps": steps})
    if cases or os.path.isfile(XVD_OUT):
        with open(XVD_OUT, "w", encoding="utf-8", newline="\n") as f:
            head = {"_설명": "승인된 XVD-302 회귀 후보(자동 생성). 회사 PC 의 xvd_run.py 로 돈다. 직접 고치지 않는다."}
            if need_psu:        # psu 스텝이 있으면 전압 변경과, adb 가 끊겼을 때의 ACC 사이클 복구를 허용한다
                head.update(allow_psu=True, allow_acc=True)
            json.dump(dict(head, cases=cases),
                      f, ensure_ascii=False, indent=2)
    return cases, skipped


# ---- XVD-302 도 CRX 계열처럼 랙으로 내보낸다(2026-12-21 사용자 지시).
# 랙의 xvd302-harness 는 회사 PC 실행기(xvd_run.py)와 다른 코드라, 판정 스텝(CHECK/ABSENT/SHELL_CHECK)은 그대로 옮기고
# 자극(ACTION)은 아래 이름으로 적는다. 랙 세션이 정기 시트에 옮길 때 자기 하네스의 ACTION 이름으로 바꾼다(README 참고).
XVD_SHEET = os.path.join(HERE, "XVD_regress.xlsx")
XVD_MANIFEST = os.path.join(HERE, "XVD_regress.manifest.json")


RE_SED_SAFE = re.compile(r"^[A-Za-z0-9_.:+-]*$")
XVD_INI = "/mnt/user0/config/setting.ini"     # 랙 하네스가 SD 쪽 사본도 같이 처리하므로 시트에는 NAND 경로만 쓴다
XVD_BOOT_SETTLE_S, XVD_ACC_OFF_S = 120, 60    # 부팅 뒤 이만큼 지나 ACC 를 끊고, 이만큼 끊어 둔다(회사 PC 실행기의 대기와 같다)


def rack_pattern(pat):
    r"""회사 PC 실행기의 로그 정규식을 랙 xvd302-harness 가 보는 줄에 맞춘다(2026-12-21 랙 세션).
    - 랙은 판정 전에 (이름:숫자) 를 (이름) 으로 바꾼다 -> 패턴의 `:\d+` 를 있어도 없어도 되게 한다.
    - `ACC Detect!!` 의 느낌표는 랙 로그에서 확인되지 않아 뺀다."""
    pat = re.sub(r"(\\\([A-Za-z0-9_:]+?):\\d\+\\\)", r"\1(:\\d+)?\\)", pat)
    return pat.replace("ACC Detect!!", "ACC Detect")


def rack_prefix_grep(pat, absent):
    """줄 맨 앞(날짜·호스트명·facility)에 기대는 패턴은 랙의 CHECK·ABSENT 로 못 본다(랙은 본문만 판정한다).
    지금 부팅의 로그 파일에서 줄 수를 세는 SHELL_CHECK 로 바꾼다. 못 바꾸면 None."""
    ere = pat
    for a, b in (("\\d", "[0-9]"), ("\\S", "[^ ]"), ("\\s", "[[:space:]]"), ("\\w", "[A-Za-z0-9_]")):
        ere = ere.replace(a, b)
    if "'" in ere or re.search(r"\\[A-Za-z]", ere) or "(?" in ere:
        return None
    if not ere.startswith("^"):
        ere = ere.replace("(?:", "(")
    # 장비는 syslog 가 5MB 를 넘으면 <이름>.0 으로 넘기고 새로 쓴다. 지금 부팅의 파일과 그 .0 을 같이 읽는다(2026-12-21 랙 세션).
    # 큰따옴표는 쓰지 않는다(랙은 큰따옴표가 섞인 명령을 따로 다룬다).
    cmd = "f=$(ls -t /mnt/user0/syslog_2* | grep -v '[.][0-9]*$' | head -1); cat $f.0 $f 2>/dev/null | grep -cE '%s'" % ere
    return cmd, ("^0$" if absent else "^[1-9][0-9]*$")


def xvd_rows(xvd_cases):
    """회사 PC 실행기용 XVD TC 를 랙 xvd302-harness 의 시트 행으로. (행들, 건너뛴 것 설명들)

    랙 하네스가 받는 ACTION 은 SHELL / WAIT / REBOOT / ACC_BLINK / ACC_SHUTDOWN / POWER_CYCLE / VCC_BLINK 뿐이다(2026-12-21 랙 세션).
    - reboot -> REBOOT, sleep -> WAIT:<초>
    - setting -> SHELL:sed ... + TAG 에 setting_change(하네스가 setting.ini 를 통째로 백업·원복하므로 원복 행은 넣지 않는다)
    - psu 로 전압을 내렸다 되돌리는 구간 -> WAIT:120 다음 ACC_BLINK:<초> 한 스텝. 랙은 ACC OFF 와 ON 을 따로 걸 수 없어서,
      그 구간의 로그 판정(CHECK·ABSENT)은 ACC_BLINK 뒤로 모은다. 그 구간에 셸 판정이 있으면 랙으로 못 옮긴다.

    랙 하네스는 한 TC 의 ACTION 을 스텝 번호와 상관없이 전부 먼저 실행하고 그 뒤에 CHECK·SHELL_CHECK 를 본다. ACTION 이 시작될 때
    그때까지의 로그를 비우므로, CHECK 가 볼 수 있는 것은 마지막 ACTION 이 도는 동안과 그 뒤의 줄뿐이다(2026-12-21 랙 세션). 그래서:
    - 마지막 ACTION 보다 앞의 로그 판정(wait)은, 부팅 완료를 기다리는 줄이면 뺀다(REBOOT 가 BOOT 까지 기다린다). 그 밖의 줄이면 그 TC 는 못 옮긴다.
    - 판정 사이의 기다림(sleep)은 ACTION WAIT 가 아니라 SHELL_CHECK "sleep N; echo WAITED" 로 낸다(한 번에 30초까지).
    - 로그 CHECK 를 먼저, SHELL_CHECK 를 뒤에 둔다(셸 판정은 어차피 ACTION 이 다 끝난 뒤에 돈다). 같은 SHELL_CHECK 는 하나만 남긴다.
    """
    rows, skipped = [], []
    for c in xvd_cases:
        steps, n, bad, setting, in_off, off_at, off_sleep, keep_order = [], 0, "", False, False, None, 0, False

        def chk(st, first):
            return (n, st["pattern"], "CHECK", st["pattern"], int(st.get("timeout") or 120), "ACTION" if first else "PREV_STEP", "REGEX", None)

        after_blink, dropped, as_grep, tail, unordered = 0, [], [], [], []
        src = list(c["steps"])
        acts = [i for i, x in enumerate(src) if x["do"] in ("reboot", "setting", "psu")]
        last_act = acts[-1] if acts else -1
        # 마지막 ACTION 이 psu 복귀면, ACC_BLINK 는 내린 스텝 자리에서 시작한다. 그 사이의 wait 는 ACC_BLINK 가 도는 동안의 줄이라 보인다.
        lows = [i for i, x in enumerate(src) if x["do"] == "psu" and not x.get("restore")]
        if last_act >= 0 and src[last_act]["do"] == "psu" and src[last_act].get("restore") and lows:
            last_act = lows[-1]
        # 검증1 때 같은 초에 찍힌 연속 wait 는 순서가 부팅마다 바뀔 수 있다(2026-12-21 랙: RECORD ON(SD)/(EMMC)).
        # 랙은 CHECK 를 순서대로 읽어서, 뒤의 줄이 먼저 나오면 지나쳐 버린다. 그런 묶음은 "둘 중 아무거나" 로 기다리고,
        # 각각 나왔는지는 로그 파일에서 세는 SHELL_CHECK 로 따로 본다.
        # 묶는 것은 "마지막 ACTION 이 끝난 뒤에 나오는 줄" 끼리만이다. ACTION 도중에 찍힌 줄은 버퍼에 들어가 있고 랙은 CHECK 마다
        # 버퍼를 처음부터 다시 훑으므로 순서가 판정에 영향을 주지 않는다(묶으면 두 CHECK 가 같은 줄 하나에 맞아 버린다).
        # REBOOT 는 BOOT 줄에서, ACC_BLINK 는 ACC Detect 줄에서 끝난다.
        act_end = acts[-1] if acts else -1
        if act_end >= 0 and src[act_end]["do"] == "psu":
            det = [i for i in range(act_end + 1, len(src)) if src[i]["do"] == "wait" and "ACC Detect" in src[i]["pattern"]]
            act_end = det[0] if det else act_end
        group = {}
        for i in range(max(act_end + 1, 0), len(src) - 1):
            a, b = src[i], src[i + 1]
            if a["do"] == b["do"] == "wait" and a.get("seen") and a.get("seen") == b.get("seen") \
                    and not a["pattern"].startswith("^") and not b["pattern"].startswith("^"):
                g = group.get(i) or [i]
                g.append(i + 1)
                for j in g:
                    group[j] = g
        for idx, st in enumerate(src):
            do = st["do"]
            if do == "wait" and idx in group and idx >= last_act:
                pats = [rack_pattern(src[j]["pattern"]) for j in group[idx]]
                n += 1
                steps.append(chk(dict(st, pattern="(?:%s)" % "|".join(pats)), after_blink == 0))
                after_blink += 1
                g = rack_prefix_grep(rack_pattern(st["pattern"]), False)
                if g:
                    tail.append((g[0], g[1], "로그 파일에 있어야 함: " + st["pattern"]))
                if idx == group[idx][0]:
                    unordered.append(" / ".join(src[j]["pattern"] for j in group[idx]) + ("" if g else " (따로 세는 판정은 못 만듦)"))
                continue
            if do == "wait" and idx < last_act:
                if re.search(r"FW_VERSION|RecorderFWVersion|\) BOOT", st["pattern"]):
                    dropped.append(st["pattern"])
                    continue
                bad = "마지막 ACTION 앞의 로그 판정(%s)이 있어 랙으로 못 옮김(랙은 ACTION 을 전부 먼저 실행한다. TC 를 나눠야 함)" % st["pattern"][:40]
                break
            if do == "sleep" and idx > last_act and not in_off:
                left = int(float(st.get("seconds") or 10))
                while left > 0:
                    n += 1
                    steps.append(SC(n, "sleep %d; echo WAITED" % min(30, left), "WAITED", "기다림 %d초" % min(30, left)))
                    left -= 30
                keep_order = True
                continue
            if do == "reboot":
                steps.append(A("REBOOT"))
                after_blink = 0
            elif do == "setting":
                add = st.get("add") or {}
                for k, v in (st.get("set") or {}).items():
                    v = str(v)
                    if not RE_SED_SAFE.match(k) or not RE_SED_SAFE.match(v) or not RE_SED_SAFE.match(str(add.get(k, ""))):
                        bad = "설정 값에 sed 로 옮기기 어려운 글자가 있음: %s=%s" % (k, v)
                        break
                    if k in add:      # 있으면 값만 바꾸고, 없으면 기준 키 다음 줄에 넣는다
                        cmd = "grep -q '^%s=' %s && sed -i 's/^%s=.*/%s=%s/' %s || sed -i '/^%s=/a %s=%s' %s" % (
                            k, XVD_INI, k, k, v, XVD_INI, add[k], k, v, XVD_INI)
                    else:
                        cmd = "sed -i 's/^%s=.*/%s=%s/' %s" % (k, k, v, XVD_INI)
                    steps.append(A("SHELL:" + cmd))
                    setting = True
                if bad:
                    break
            elif do == "psu":
                if st.get("restore"):
                    if in_off:
                        steps[off_at] = A("ACC_BLINK:%d" % (XVD_ACC_OFF_S + off_sleep))
                        in_off = False
                elif not in_off:
                    steps.append(A("WAIT:%d" % XVD_BOOT_SETTLE_S))
                    steps.append(None)                       # ACC_BLINK 자리. 끊어 둔 시간은 되돌리는 스텝에서 정한다
                    in_off, off_at, off_sleep, after_blink = True, len(steps) - 1, 0, 0
            elif do == "sleep":
                if in_off:
                    off_sleep += int(float(st.get("seconds") or 10))
                else:
                    steps.append(A("WAIT:%d" % int(float(st.get("seconds") or 10))))
            elif do == "shell":
                if in_off:
                    bad = "ACC 를 끊은 상태에서 하는 셸 판정이 있어 랙으로 못 옮김(랙은 ACC_BLINK 가 끝나야 다음 스텝으로 간다)"
                    break
                n += 1
                steps.append(SC(n, st["cmd"], st["expect"]))
            elif do in ("wait", "absent"):
                n += 1
                if st["pattern"].startswith("^"):
                    g = rack_prefix_grep(st["pattern"], do == "absent")
                    if not g:
                        bad = "줄 맨 앞(날짜·호스트명)에 기대는 패턴(%s)이라 랙으로 못 옮김" % st["pattern"][:40]
                        break
                    steps.append(SC(n, g[0], g[1], ("로그 파일에 없어야 함: " if do == "absent" else "로그 파일에 있어야 함: ") + st["pattern"]))
                    as_grep.append(st["pattern"])
                elif do == "wait":
                    steps.append(chk(dict(st, pattern=rack_pattern(st["pattern"])), after_blink == 0))
                    after_blink += 1
                else:
                    pt = rack_pattern(st["pattern"])
                    steps.append((n, "없어야 함: " + pt, "ABSENT", pt, None, "ACTION", "REGEX", "TC"))
            else:
                bad = "스텝 종류 %s 는 랙으로 못 옮김(회사 PC 전용)" % do
                break
        if not bad and in_off:
            bad = "전압을 내린 뒤 되돌리는 스텝이 없음"
        if bad or not steps:
            skipped.append("%s: %s" % (c["id"], bad or "스텝 없음"))
            continue
        for cmd, exp, method in tail:
            n += 1
            steps.append(SC(n, cmd, exp, method))
        # 같은 SHELL_CHECK 는 하나만(적용 직후 되읽기와 재부팅 뒤 되읽기가 랙에서는 둘 다 재부팅 뒤에 돈다).
        seen_sc, uniq = set(), []
        for x in steps:
            if x[2] == "SHELL_CHECK" and not x[3].startswith("sleep "):
                if x[3] in seen_sc:
                    continue
                seen_sc.add(x[3])
            uniq.append(x)
        steps = uniq
        if not keep_order:      # ACTION -> 로그 CHECK·ABSENT -> SHELL_CHECK 순으로
            steps = ([x for x in steps if x[2] == "ACTION"] + [x for x in steps if x[2] in ("CHECK", "ABSENT")]
                     + [x for x in steps if x[2] == "SHELL_CHECK"])
        # 순서를 바꿨으니 번호를 다시 매기고, 첫 CHECK 만 ACTION 기준으로 둔다.
        k, first, renum = 0, True, []
        for x in steps:
            if x[2] == "ACTION":
                renum.append(x)
                continue
            k += 1
            x = (k,) + tuple(x[1:])
            if x[2] == "CHECK":
                x = x[:5] + ("ACTION" if first else "PREV_STEP",) + x[6:]
                first = False
            renum.append(x)
        steps = renum
        note = ("자동 반영(XVD-302): %s / 회사 PC %s 에서 검증1 통과, 검증2 동의 / 판정 스텝의 명령·기대값은 그때 그대로(기대값은 실제 출력으로 검산) / "
                "ACTION 은 랙 xvd302-harness 이름으로 옮김 / 랙은 ACTION 을 먼저 다 실행하므로 로그 CHECK 를 앞에, SHELL_CHECK 를 뒤에 둠"
                % (c["issue"], c.get("device")))
        if unordered:
            note += (" / 검증1 때 같은 초에 찍힌 줄은 순서가 부팅마다 바뀔 수 있어 '둘 중 아무거나' 로 기다리고, 각각 나왔는지는 "
                     "로그 파일에서 세는 SHELL_CHECK 로 봄: " + "; ".join(unordered))
        if as_grep:
            note += " / 줄 맨 앞(호스트명 등)을 보는 판정은 랙이 본문만 봐서, 지금 부팅의 로그 파일에서 세는 SHELL_CHECK 로 바꿈: " + ", ".join(as_grep)
        if dropped:
            note += " / 뺀 CHECK(마지막 ACTION 앞의 부팅 줄이라 랙에서 못 봄. REBOOT 가 BOOT 까지 기다림): " + ", ".join(dropped)
        if any(x[3].startswith("ACC_BLINK") for x in steps if x[2] == "ACTION"):
            note += " / 회사 PC 에서는 전원공급기를 11.5V 로 내려 ACC OFF 를 만들었고(OBDPRO 전원), ACC 를 끊은 동안의 로그 판정을 ACC_BLINK 뒤로 모음. ACC 를 끊으면 Guard 로 가는 설정이어야 함"
        if any("sed -i '/^" in x[3] for x in steps if x[2] == "ACTION"):
            note += " / 설정에 없는 키를 넣는 sed 는 랙 장비에서 아직 안 돌려 봄"
        new = case(c["issue"], int(c["id"].rsplit("_", 1)[1]), "XVD", safe_name(c["name"].split(" ", 1)[-1]),
                   "[%s] %s" % (c["issue"], c.get("purpose") or ""), steps, note)
        if setting:
            for r in new:
                r[15] = "setting_change," + r[15]            # 일감 번호가 맨 뒤에 오게 앞에 붙인다(검사·manifest 가 맨 뒤를 읽는다)
        rows += new
    return rows, skipped


def publish_sheet(rows, sheet, man_path, needs):
    """시트와 manifest 를 쓴다. 내용이 같으면 시트를 다시 쓰지 않는다. 돌려주는 값은 설명 한 줄."""
    ids = sorted(set(r[1] for r in rows))
    norm = lambda rr: [["" if c is None else str(c) for c in r] for r in rr]
    try:
        old = list(openpyxl.load_workbook(sheet, read_only=True)["SPEC"].iter_rows(values_only=True))[1:]
    except Exception:                           # noqa: BLE001
        old = None
    try:
        with open(man_path, encoding="utf-8") as f:
            old_man = json.load(f)
    except Exception:                           # noqa: BLE001
        old_man = {}
    if not rows and old is None:
        return "XVD 시트: 승인된 TC 가 없어 만들지 않음"
    if old is not None and norm(old) == norm(rows):
        digest, built, msg = old_man.get("sha256") or hashlib.sha256(open(sheet, "rb").read()).hexdigest(), old_man.get("builtAt"), "변동 없음"
    else:
        build(sheet, rows)
        digest, built, msg = hashlib.sha256(open(sheet, "rb").read()).hexdigest(), datetime.now().astimezone().replace(microsecond=0).isoformat(), "만듦"
    manifest = {"file": os.path.basename(sheet), "sha256": digest, "builtAt": built, "cases": ids, "rows": len(rows),
                "issues": sorted(set(r[15].split(",")[-1] for r in rows)), "needs": needs, "harness": "xvd302-harness",
                "actions": "ACTION 값은 랙 xvd302-harness 의 이름이다(SHELL, WAIT, REBOOT, ACC_BLINK). README 의 'XVD-302' 절 참고."}
    if manifest != old_man:
        with open(man_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    return "%s: %s (TC %d개, 행 %d개)" % (msg, sheet, len(ids), len(rows))


def check(rows, quiet_base=False):
    """내보내기 전 검사. 문제 목록을 돌려준다."""
    errs = []
    try:
        ws = openpyxl.load_workbook(SPEC_V2, read_only=True)["SPEC"]
        base = list(ws.iter_rows(values_only=True))
        if list(base[0]) != HEADERS:
            errs.append("spec_v2.xlsx 의 열 구성이 이 도구와 다름")
        taken = set(str(r[1]) for r in base[1:] if r[1])
    except Exception as e:                      # noqa: BLE001
        errs.append("spec_v2.xlsx 를 읽지 못해 번호 중복을 확인하지 못함: %s" % e)
        taken = set()
    seen = {}
    for r in rows:
        d = dict(zip(HEADERS, r))
        tid = d["TC_ID"]
        if not re.match(r"^J[A-Z]?\d+_\d\d$", tid):
            errs.append("%s: TC_ID 형식이 J[글자]<일감>_<두 자리> 가 아님" % tid)
        if tid in taken:
            errs.append("%s: 정기 시트에 같은 번호가 있음" % tid)
        key = re.search(r"regression,jira,([A-Z0-9]+-\d+)$", d["TAG"] or "")
        if not key:
            errs.append("%s: TAG 가 regression,jira,<일감 번호> 가 아님" % tid)
        elif seen.setdefault(tid, (d["TC_NAME"], d["TAG"])) != (d["TC_NAME"], d["TAG"]):
            errs.append("%s: 같은 번호에 다른 이름·TAG 가 섞임" % tid)
        if d["TYPE"] == "SETTING":
            k, _, v = str(d["VALUE"]).lstrip("+?").rpartition("]")[2].partition("=")
            if RE_SOUND.search(k) and v != "0":
                errs.append("%s: 소리 관련 키는 0 만 넣는다 (%s)" % (tid, k))
        if d["TYPE"] == "SHELL_CHECK":
            cmd, sep, exp = str(d["VALUE"]).partition("::")
            if not sep or not exp.strip():
                errs.append("%s 스텝 %s: 명령::기대값 형식이 아님" % (tid, d["STEP"]))
            elif re.search(r"_DONE\b", exp) or re.search(r"\(.*\|.*\)", exp):
                errs.append("%s 스텝 %s: 기대값이 완료 표시이거나 양쪽 다 맞는 식이라 판정이 안 됨 (%s)" % (tid, d["STEP"], exp))
            else:
                # 정상 출력에도, 반대 경우의 출력에도 같이 맞으면 판정이 안 된다.
                # 명령이 찍을 수 있는 표시 가운데 둘 이상에 맞으면(예: PRESENT 와 ABSENT 둘 다) 판정이 아니다.
                tokens = sorted(set(re.findall(r"echo ([A-Z_]+)", cmd)))
                hit = [o for o in tokens if re.search(exp, o)]
                if len(hit) >= 2:
                    errs.append("%s 스텝 %s: 기대값이 반대 출력(%s)에도 맞음" % (tid, d["STEP"], hit[1]))
    return errs


def build(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SPEC"
    ws.append(HEADERS)
    for r in rows:
        ws.append(r)
    wb.save(path)


def main():
    extra, skipped = store_rows(set(r[1] for r in CASES))
    CASES.extend(extra)
    xvd, xskip = build_xvd()
    xrows, xskip2 = xvd_rows(xvd)
    xskip += xskip2
    errs = check(CASES) + check(xrows, quiet_base=True)
    ids = sorted(set(r[1] for r in CASES))
    print("자동 반영: 하네스 TC %d개, XVD TC %d개" % (len(set(r[1] for r in extra)), len(xvd)))
    for m in skipped + xskip:
        print("건너뜀: " + m)
    if errs:
        print("검사 실패 %d건:" % len(errs))
        for e in errs:
            print("  - " + e)
        return 1
    out = os.path.join(HERE, "CRX_regress.xlsx")
    man_path = os.path.join(HERE, "CRX_regress.manifest.json")
    norm = lambda rows: [["" if c is None else str(c) for c in r] for r in rows]
    try:
        old = list(openpyxl.load_workbook(out, read_only=True)["SPEC"].iter_rows(values_only=True))[1:]
    except Exception:                           # noqa: BLE001
        old = None
    try:
        with open(man_path, encoding="utf-8") as f:
            old_man = json.load(f)
    except Exception:                           # noqa: BLE001
        old_man = {}
    same = old is not None and norm(old) == norm(CASES)
    if same:
        # 내용이 같으면 시트를 다시 쓰지 않는다(xlsx 는 쓸 때마다 해시가 바뀌어 랙 쪽에서 새 파일로 보인다).
        print("변동 없음: %s (TC %d개, 행 %d개)" % (out, len(ids), len(CASES)))
        digest, built = old_man.get("sha256") or hashlib.sha256(open(out, "rb").read()).hexdigest(), old_man.get("builtAt")
    else:
        build(out, CASES)
        digest, built = hashlib.sha256(open(out, "rb").read()).hexdigest(), datetime.now().astimezone().replace(microsecond=0).isoformat()
        print("만듦: %s (TC %d개, 행 %d개) sha256 %s" % (out, len(ids), len(CASES), digest[:12]))
    # needs: 일감마다 이 TC 가 통과하려면 펌웨어에 들어 있어야 하는 수정 커밋과, 회사 PC 에서 통과를 확인한 펌웨어.
    # 그 커밋이 없는 펌웨어에서는 실패하는 것이 맞다. 랙은 이 값을 보고 돌릴지 정한다.
    needs = dict(NEEDS)
    for st in load_store():
        if st.get("harness") == "bench" and any(tc_id(st["issueKey"], c["no"]) in ids for c in st.get("cases") or []):
            needs.setdefault(st["issueKey"], {"commit": str(st.get("sha") or "")[:8], "verifiedOn": st.get("device"), "verifiedFw": st.get("fw")})
    manifest = {"file": "CRX_regress.xlsx", "sha256": digest, "builtAt": built, "cases": ids, "rows": len(CASES),
                "issues": sorted(set(r[15].split(",")[-1] for r in CASES)), "needs": needs}
    if manifest != old_man:
        with open(man_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    xneeds = {}
    for st in load_store():
        if st.get("harness") == "xvd":
            xneeds.setdefault(st["issueKey"], {"commit": str(st.get("sha") or "")[:8], "verifiedOn": st.get("device"), "verifiedFw": st.get("fw")})
    print(publish_sheet(xrows, XVD_SHEET, XVD_MANIFEST, xneeds))
    if "--publish" in sys.argv:
        # 내보내기 폴더와 다른 파일만 올린다(README·manifest 만 바뀐 경우에도 올라가게).
        os.makedirs(EXPORT, exist_ok=True)
        sent = []
        for name in ("CRX_regress.xlsx", "CRX_regress.manifest.json", "XVD_regress.xlsx", "XVD_regress.manifest.json", "XVD_regress.json", "README.md"):
            src, dst = os.path.join(HERE, name), os.path.join(EXPORT, name)
            if not os.path.isfile(src):
                continue
            try:
                eq = open(src, "rb").read() == open(dst, "rb").read()
            except OSError:
                eq = False
            if not eq:
                shutil.copyfile(src, dst)
                sent.append(name)
        print("올림: %s (%s)" % (EXPORT, ", ".join(sent)) if sent else "올릴 것 없음(내보내기 폴더와 같음)")
    return 0

if __name__ == "__main__":
    sys.exit(main())
