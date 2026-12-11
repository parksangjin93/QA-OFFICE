# -*- coding: utf-8 -*-
"""설정 폴더에 새로 생긴 파일이 '이름이 틀린 복사본'인지 판정한다. 판정만 하는 순수 함수라 장비 없이 시험할 수 있다.

배경: 하네스가 UART 로 `cp /tmp/harness_set.ini /mnt/user0/config/setting.ini` 를 보낼 때 글자가 빠지면
seting.ini, set.ini 같은 새 파일이 생긴다. 하네스는 적용 실패로 끝내고 setting.ini 를 원래대로 되돌린다.
그래서 그 파일은 '원래 setting.ini + 그 TC 가 넣으려던 설정 일부'다.

판정 기준(이것 하나): 새 파일과 setting.ini 를 줄 단위로 비교해서,
  - 새 파일에만 있는 줄은 전부 '그 TC 가 넣으려던 KEY=VAL' 이어야 하고,
  - setting.ini 에만 있는 줄은 전부 '그 TC 가 바꾸려던 KEY 의 원래 줄' 이어야 한다.
  - 다른 줄이 한 줄 이상 있어야 한다(setting.ini 와 똑같은 파일은 누가 둔 사본일 수 있어 복사본으로 보지 않는다).
이름·크기는 보지 않는다.

  python stray.py --selftest      PC 에서 판정 시험(장비를 건드리지 않는다)
"""
import json
import re
from pathlib import Path

SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
CONFIG_DIR = "/mnt/user0/config"
PROTECTED = ("setting.ini",)


def intended_from_events(run, tc):
    """하네스 이벤트 기록에서 그 TC 가 넣으려던 설정 {KEY: VAL}. 못 찾으면 None."""
    try:
        text = Path(run, "events.jsonl").read_text(encoding="utf-8")
    except OSError:
        return None
    items = None
    for x in text.splitlines():
        try:
            e = json.loads(x)
        except ValueError:
            continue
        if e.get("tc_id") == tc and e.get("kind") == "setting" and e.get("phase") == "apply_start":
            items = e.get("items")
    if not items:
        return None
    out = {}
    for it in items:
        s = str(it).lstrip("+?")
        s = re.sub(r"^\[[^\]]*\]", "", s)          # [SECTION]KEY=VAL 형식이면 구역 이름은 뗀다
        if "=" not in s:
            return None
        k, v = s.split("=", 1)
        out[k.strip()] = v
    return out


def judge(only_in_new, only_in_setting, intended):
    """only_in_new: 새 파일에만 있는 줄들, only_in_setting: setting.ini 에만 있는 줄들.
    돌려주는 값 (복사본인가, 이유)."""
    if not intended:
        return False, "넣으려던 설정 목록이 없음"
    if not only_in_new:
        return False, "새 파일에만 있는 줄이 없음(setting.ini 와 같거나 줄이 빠지기만 한 파일)"
    for ln in only_in_new:
        ln = ln.rstrip("\r\n")
        if "=" not in ln:
            return False, f"넣으려던 설정이 아닌 줄: {ln[:80]!r}"
        k, v = ln.split("=", 1)
        if k not in intended or intended[k] != v:
            return False, f"넣으려던 설정이 아닌 줄: {ln[:80]!r}"
    for ln in only_in_setting:
        ln = ln.rstrip("\r\n")
        k = ln.split("=", 1)[0]
        if "=" not in ln or k not in intended:
            return False, f"setting.ini 쪽에만 있는 줄이 바꾸려던 키가 아님: {ln[:80]!r}"
    return True, f"다른 줄 {len(only_in_new)}+{len(only_in_setting)}개가 전부 그 TC 가 넣으려던 설정"


def deletable(folder, name, baseline):
    """지워도 되는 대상인지 코드로 막는 조건. 판정(judge)과 별개로 항상 본다."""
    if folder != CONFIG_DIR:
        return False, f"{CONFIG_DIR} 밖의 파일"
    if name in PROTECTED:
        return False, "setting.ini 와 이름이 같음"
    if f"{folder} {name}" in baseline:
        return False, "시작 전 목록에 있던 파일"
    if not SAFE_NAME.match(name):
        return False, "파일 이름에 안전하지 않은 글자"
    return True, ""


def line_diff(new_lines, setting_lines):
    """PC 에서 두 파일 내용을 줄 단위로 비교(시험용). 장비에서는 diff 명령 출력을 쓴다."""
    from collections import Counter
    a, b = Counter(x.rstrip("\r\n") for x in new_lines), Counter(x.rstrip("\r\n") for x in setting_lines)
    return list((a - b).elements()), list((b - a).elements())


def _selftest():
    here = Path(__file__).resolve().parent
    log = Path(r"C:\qa-bench\log")      # 회사 PC: duts.yaml 의 log_dir 상위
    cases = [   # 실제로 있었던 3건: (장비, 실행 폴더, TC, 그때 잘못 생긴 파일이 setting.ini 보다 많았던 줄 수)
        ("vmc8pro", log / "VMC8PRO" / "2026-12-07-14시29분37초", "V15", 2),
        ("crx3212", log / "CRX3212" / "2026-12-08-11시02분50초", "N04", 63),
        ("trx3208", log / "TRX3208" / "2026-12-03-14시53분16초", "TC231", 1),
    ]
    ok_all = True

    def check(label, got, want):
        nonlocal ok_all
        mark = "OK  " if got[0] == want else "FAIL"
        ok_all &= got[0] == want
        print(f"  {mark} {label}: 판정={'복사본' if got[0] else '아님'} ({got[1][:90]})")

    for dut, run, tc, n in cases:
        base = [x for x in (here / "backup" / f"{dut}_setting.ini.txt").read_text(encoding="utf-8").splitlines()]
        want = intended_from_events(run, tc)
        items = list(want.items())[:n]
        print(f"{dut} {tc}: 넣으려던 설정 {len(want)}개, 그중 앞 {n}개가 들어간 파일을 다시 만들어 시험")
        new = base + [f"{k}={v}" for k, v in items]
        check("실제 있었던 경우(넣으려던 설정만 더해진 파일)", judge(*line_diff(new, base), want), True)
        # 값을 바꾸는 경우: 원래 있던 키의 줄이 바뀐 파일
        k0, v0 = items[0]
        base2 = base + [f"{k0}=원래값"]
        new2 = base + [f"{k0}={v0}"]
        check("있는 키의 값을 바꾼 경우", judge(*line_diff(new2, base2), want), True)
        check("반대: 넣으려던 설정이 아닌 줄이 한 줄 섞임", judge(*line_diff(new + ["SPEAKER_VOLUME=3"], base), want), False)
        check("반대: 키는 맞는데 값이 다름", judge(*line_diff(base + [f"{k0}={v0}9"], base), want), False)
        check("반대: setting.ini 의 다른 줄이 빠진 파일", judge(*line_diff(new[5:], base), want), False)
        check("반대: setting.ini 와 똑같은 파일", judge(*line_diff(base, base), want), False)
        check("반대: 넣으려던 설정 목록을 못 가져옴", judge(*line_diff(new, base), None), False)
    print("지워도 되는 대상인지 막는 조건:")
    bl = {f"{CONFIG_DIR} setting.ini", f"{CONFIG_DIR} setting.ini.bak650", "/mnt/user0 setting.ini.bak525"}
    for folder, name, want in ((CONFIG_DIR, "seting.ini", True), (CONFIG_DIR, "set.ini", True),
                               (CONFIG_DIR, "setting.ini", False), (CONFIG_DIR, "setting.ini.bak650", False),
                               ("/mnt/user0", "seting.ini", False), (CONFIG_DIR, "a b.ini", False),
                               (CONFIG_DIR, "x;rm -rf.ini", False)):
        got = deletable(folder, name, bl)
        mark = "OK  " if got[0] == want else "FAIL"
        ok_all &= got[0] == want
        print(f"  {mark} {folder}/{name}: {'지울 수 있음' if got[0] else '막음 - ' + got[1]}")
    print("SELFTEST", "OK" if ok_all else "FAIL")
    return 0 if ok_all else 1


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    print(__doc__)
