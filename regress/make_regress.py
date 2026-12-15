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
EXPORT = r"\\fs2\TEAM_ds1\FW팀\박상진\검토함\rack_export\regress"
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


def case(issue, n, product, name, purpose, steps, note):
    """한 TC 의 행들. TC_ID 는 J<일감 숫자>_<두 자리>. 비고는 첫 행에만 적는다."""
    tc_id = "J%s_%02d" % (re.sub(r"\D", "", issue.split("-")[-1]), n)
    tag = "regression,jira,%s" % issue
    rows = []
    for i, (no, method, typ, value, timeout, tfrom, match, scope) in enumerate(steps):
        rows.append(["Jira", tc_id, product, name, purpose, no, method, typ, value, None, timeout, tfrom, match,
                     "Y", scope, tag, None, None, note if i == 0 else None])
    return rows


CASES = []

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


def check(rows):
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
        if not re.match(r"^J\d+_\d\d$", tid):
            errs.append("%s: TC_ID 형식이 J<일감>_<두 자리> 가 아님" % tid)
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
                opposite = re.findall(r"echo ([A-Z_]+)", cmd)
                wrong = [o for o in opposite if o != exp and re.search(exp, o)]
                if wrong:
                    errs.append("%s 스텝 %s: 기대값이 반대 출력(%s)에도 맞음" % (tid, d["STEP"], wrong[0]))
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
    errs = check(CASES)
    ids = sorted(set(r[1] for r in CASES))
    if errs:
        print("검사 실패 %d건:" % len(errs))
        for e in errs:
            print("  - " + e)
        return 1
    out = os.path.join(HERE, "CRX_regress.xlsx")
    build(out, CASES)
    digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
    manifest = {"file": "CRX_regress.xlsx", "sha256": digest, "builtAt": datetime.now().astimezone().replace(microsecond=0).isoformat(),
                "cases": ids, "rows": len(CASES), "issues": sorted(set(r[15].split(",")[-1] for r in CASES))}
    with open(os.path.join(HERE, "CRX_regress.manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print("만듦: %s (TC %d개, 행 %d개) sha256 %s" % (out, len(ids), len(CASES), digest[:12]))
    if "--publish" in sys.argv:
        os.makedirs(EXPORT, exist_ok=True)
        for name in ("CRX_regress.xlsx", "CRX_regress.manifest.json", "README.md"):
            src = os.path.join(HERE, name)
            if os.path.isfile(src):
                shutil.copyfile(src, os.path.join(EXPORT, name))
        print("올림: " + EXPORT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
