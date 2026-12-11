# -*- coding: utf-8 -*-
"""n_final_check.py --mid --run --tc 의 흐름을 가짜 장비로 시험한다. 실제 장비에는 아무것도 보내지 않는다.
  python test_mid_fake.py
"""
import io
import json
import runpy
import sys
from contextlib import redirect_stdout
from pathlib import Path

import fwswap

HERE = Path(__file__).resolve().parent
RUN = r"C:\Users\HW-RACK\Desktop\log\TRX3208\2026-12-03-14시53분16초"      # TC231 이 BSD_CAM3_PT0_NUM=3 을 넣으려다 실패한 실행
DUT, TC = "trx3208", "TC231"
state = json.loads((HERE / "backup" / f"{DUT}_state.json").read_text(encoding="utf-8"))["state"]
base = json.loads((HERE / "backup" / f"{DUT}_config_files.json").read_text(encoding="utf-8"))["files"]
MD5 = "6a7ba395b393a3687692ea2ddc0cd54e"


class Fake:
    def __init__(self, diff_lines, new_files, noise=False):
        self.diff, self.new, self.sent, self.noise, self.calls = diff_lines, list(new_files), [], noise, 0

    def login(self, timeout=0):
        return True

    def close(self):
        pass

    def sh(self, cmd, timeout=0):
        self.sent.append(cmd)
        if "cat /version" in cmd:
            return [t for t in state] + ["/mnt/user0/setting.ini.harness_bak: No such file or directory", "PROGRAM=0"]
        if "__A__" in cmd:
            self.calls += 1
            d = list(self.diff)
            if self.noise and self.calls == 2:
                d = d[:-1]                       # 두 번째 읽기에서 한 줄이 빠진 것처럼
            return ["__A__"] + d + ["(dvr_app) 끼어든 로그 줄", "__B__",
                                    f"N={len(self.diff)} L=1256,1255 SZ=28234 MD5={MD5}", "__C__"]
        if " rm " in cmd:
            assert "/mnt/user0/config/setting.ini " not in cmd.replace("&& rm", " rm"), "setting.ini 를 지우려 함"
            assert MD5 in cmd, "md5 확인 없이 지우려 함"
            self.new = [f for f in self.new if f.split(" ", 1)[1] not in cmd]
            return ["__RM_OK__"]
        return []


def run(label, fake, want_ok, want_removed, argv_extra=("--run", RUN, "--tc", TC)):
    fwswap.console = lambda name: fake
    fwswap.config_files = lambda con: sorted(set(base) | set(fake.new))
    sys.argv = ["n_final_check.py", "--mid", DUT, *argv_extra]
    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            runpy.run_path(str(HERE / "n_final_check.py"), run_name="__main__")
        except SystemExit:
            pass
    out = buf.getvalue()
    got_ok = "RESULT OK" in out
    removed = any(" rm " in c for c in fake.sent)
    good = got_ok == want_ok and removed == want_removed
    print(("OK   " if good else "FAIL ") + label)
    for ln in out.splitlines():
        if any(k in ln for k in ("STRAY", "FILES_", "RESULT")):
            print("      " + ln[:230])
    return good


C = "/mnt/user0/config"
res = [
    run("복사본 하나 -> 지우고 RESULT OK", Fake(["-BSD_CAM3_PT0_NUM=3"], [f"{C} set.ini"]), True, True),
    run("넣으려던 설정이 아닌 줄이 섞임 -> 안 지우고 FAIL", Fake(["-BSD_CAM3_PT0_NUM=3", "-SPEAKER_VOLUME=3"], [f"{C} set.ini"]), False, False),
    run("새 파일이 둘 -> 판정하지 않고 FAIL", Fake(["-BSD_CAM3_PT0_NUM=3"], [f"{C} set.ini", f"{C} seting.ini"]), False, False),
    run("config 밖에 새 파일 -> 안 지우고 FAIL", Fake(["-BSD_CAM3_PT0_NUM=3"], ["/mnt/user0 set.ini"]), False, False),
    run("두 번 읽은 결과가 다름(UART 잡음) -> 안 지우고 FAIL", Fake(["-BSD_CAM3_PT0_NUM=3", "+X=1"], [f"{C} set.ini"], noise=True), False, False),
    run("--run/--tc 없이 -> 판정하지 않고 FAIL", Fake(["-BSD_CAM3_PT0_NUM=3"], [f"{C} set.ini"]), False, False, argv_extra=()),
    run("이벤트 기록에 없는 TC -> 안 지우고 FAIL", Fake(["-BSD_CAM3_PT0_NUM=3"], [f"{C} set.ini"]), False, False, argv_extra=("--run", RUN, "--tc", "NOPE")),
    run("새 파일 없음 -> RESULT OK", Fake([], []), True, False),
]
print("FAKE TEST", "OK" if all(res) else "FAIL")
