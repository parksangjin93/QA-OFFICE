# -*- coding: utf-8 -*-
"""원복 뒤 마지막 확인. 대상 장비의 버전, setting.ini md5·줄 수, 설정 폴더 파일 목록을 백업 때 값과 비교한다.
  python n_final_check.py [장비 ...]        (장비를 안 주면 vmc8pro trx3208 crx3212)
- SD 의 백업 사본(v674_setting_backup.ini)과 받다 만 임시 파일을 지운다.
- 설정 폴더에 백업 때 없던 파일이 있으면 지우지 않고 이름만 보여준다(FILES_DIFF).
- 장비마다 마지막 줄이 RESULT OK 여야 한다.
- --mid 를 붙이면 시험 도중 확인이다(설정 적용 실패 뒤 재시도 전). 버전은 비교하지 않고 SD 백업 사본도 지우지 않는다.
  setting.ini md5·줄 수, 하네스 백업 파일이 남았는지, 설정 폴더 파일 목록만 본다.
- --mid <장비> --run <하네스 실행 폴더> --tc <적용에 실패한 TC_ID> : 위 확인에 더해, /mnt/user0/config 에 새 파일이
  정확히 하나 생겼고 그것이 '이름이 틀린 복사본'(stray.py 의 판정)이면 지우고 목록을 다시 확인한다.
  지운 경우 STRAY_FOUND(장비, 파일, 크기, md5)와 STRAY_REMOVED 줄이 나온다. 지우지 않은 경우 STRAY_KEEP 과 이유가 나온다.
  끝난 뒤의 원복 확인(--mid 없이)에서는 어떤 파일도 지우지 않는다.
"""
import json
import sys
from pathlib import Path

import fwswap

HERE = Path(__file__).resolve().parent
MID = "--mid" in sys.argv      # 시험 도중 확인: 펌웨어가 커밋 빌드인 상태라 버전은 비교하지 않고, SD 백업 사본도 지우지 않는다
def _opt(flag):
    return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv and sys.argv.index(flag) + 1 < len(sys.argv) else ""


RUN, TC = _opt("--run"), _opt("--tc")     # --mid 와 같이 주면, 새로 생긴 파일 하나를 판정해서 복사본이면 지운다
_skip = {RUN, TC} - {""}
duts = [a for a in sys.argv[1:] if not a.startswith("--") and a not in _skip] or ["vmc8pro", "trx3208", "crx3212"]
if RUN and TC and len(duts) != 1:
    print("--run/--tc 는 장비 하나에만 쓴다")
    sys.exit(2)


def _between(lines, a, b):
    """con.sh 출력에서 표식 a 와 b 사이 줄만. 표식이 없으면 None."""
    out, on = [], False
    for t in lines or []:
        s = t.rstrip("\r\n")
        if s.strip() == a:
            on, out = True, []
            continue
        if s.strip() == b and on:
            return out
        if on:
            out.append(s)
    return None


def remove_stray(con, name, entry, baseline):
    """entry: '<폴더> <이름>'. 판정은 stray.judge 가, 지워도 되는 대상인지는 stray.deletable 이 정한다.
    장비 출력은 UART 잡음이 섞일 수 있어 두 번 읽어 같을 때만 믿는다. 지우는 명령은 md5 가 같을 때만 실행된다."""
    import stray
    folder, fname = entry.split(" ", 1)
    okd, why = stray.deletable(folder, fname, baseline)
    if not okd:
        print(name, f"| STRAY_KEEP {folder}/{fname}: {why}")
        return False
    want = stray.intended_from_events(RUN, TC)
    if not want:
        print(name, f"| STRAY_KEEP {folder}/{fname}: 하네스 이벤트 기록에서 {TC} 의 설정 목록을 가져오지 못함")
        return False
    F, S = f"{folder}/{fname}", f"{folder}/setting.ini"
    cmd = (f"echo __A__; diff {F} {S} | grep '^[-+][^-+]'; echo __B__; "
           f"echo N=$(diff {F} {S} | grep -c '^[-+][^-+]') L=$(wc -l < {F}),$(wc -l < {S}) "
           f"SZ=$(wc -c < {F}) MD5=$(md5sum {F} | cut -d' ' -f1); echo __C__")
    reads = []
    for _ in range(2):
        out = con.sh(cmd, 60)
        body, tail = _between(out, "__A__", "__B__"), _between(out, "__B__", "__C__")
        m = None
        for t in tail or []:
            m = m or __import__("re").search(r"N=(\d+) L=(\d+),(\d+) SZ=(\d+) MD5=([0-9a-f]{32})\s*$", t)
        if body is None or not m:
            print(name, f"| STRAY_KEEP {F}: 장비 출력을 읽지 못함")
            return False
        d = [t for t in body if t[:1] in "-+"]
        reads.append((tuple(d), m.groups()))
    if reads[0] != reads[1]:
        print(name, f"| STRAY_KEEP {F}: 두 번 읽은 결과가 다름(UART 잡음)")
        return False
    d, (n, lf, ls, size, md5) = reads[0]
    only_new, only_set = [t[1:] for t in d if t[0] == "-"], [t[1:] for t in d if t[0] == "+"]
    if len(d) != int(n) or len(only_new) - len(only_set) != int(lf) - int(ls):
        print(name, f"| STRAY_KEEP {F}: 줄 수가 안 맞음(읽은 {len(d)}줄, 장비가 센 {n}줄, 파일 줄 수 {lf}/{ls})")
        return False
    isdup, why = stray.judge(only_new, only_set, want)
    if not isdup:
        print(name, f"| STRAY_KEEP {F}: 복사본 아님 - {why}")
        return False
    print(name, f"| STRAY_FOUND 장비={name} 파일={F} 크기={size} md5={md5} 판정=이름이 틀린 복사본 ({why}, TC {TC})")
    out = con.sh(f"[ \"$(md5sum {F} | cut -d' ' -f1)\" = \"{md5}\" ] && rm {F} && sync && echo __RM_OK__ || echo __RM_NO__", 40) or []
    if not any(t.strip() == "__RM_OK__" for t in out):
        print(name, f"| STRAY_KEEP {F}: 지우는 명령이 실행되지 않음(md5 불일치 또는 명령 깨짐)")
        return False
    print(name, f"| STRAY_REMOVED {F}")
    return True
for name in duts:
    con = fwswap.console(name)
    try:
        if not con.login():
            print(name, "| 로그인 실패")
            print(name, "| RESULT FAIL")
            continue
        out = con.sh(("" if MID else "rm -f /mnt/mmc0/v674_setting_backup.ini /mnt/mmc0/.v674_dl.tmp; sync; ") + "cat /version; "
                     "md5sum /mnt/user0/config/setting.ini; wc -l /mnt/user0/config/setting.ini; "
                     "ls /mnt/user0/setting.ini.harness_bak /mnt/mmc0/v674_setting_backup.ini 2>&1 | cat; "
                     "echo PROGRAM=$(ls /mnt/mmc0/program | wc -l)", 40) or []
        seen = [t.strip() for t in out if any(k in t for k in ("VERSION", "setting.ini", "PROGRAM=", "No such"))]
        for t in seen:
            print(name, "|", t[:140])
        ok = True
        try:
            st = json.loads((HERE / "backup" / f"{name}_state.json").read_text(encoding="utf-8"))
            base = [t.strip() for t in st["state"]]
            for key in (() if MID else ("VERSION=",)) + ("  /mnt/user0/config/setting.ini", " /mnt/user0/config/setting.ini"):
                b = next((t for t in base if key in t), None)
                n = next((t for t in seen if key in t), None)
                if b and b != n:
                    ok = False
                    print(name, f"| STATE_DIFF 백업 때 [{b}] 지금 [{n}]")
        except OSError:
            ok = False
            print(name, "| 백업 기록(backup\\%s_state.json)이 없어 비교 못 함" % name)
        if any("harness_bak" in t and "No such" not in t for t in seen):
            ok = False
            print(name, "| 하네스 백업 파일이 남아 있음(원복 안 된 TC 가 있음)")
        now = fwswap.config_files(con)
        try:
            was = json.loads((HERE / "backup" / f"{name}_config_files.json").read_text(encoding="utf-8"))["files"]
            added, gone = sorted(set(now) - set(was)), sorted(set(was) - set(now))
            if MID and RUN and TC and ok and len(added) == 1 and not gone:
                # 재시도 전 확인에서만: 새 파일 하나가 '이름이 틀린 복사본'이면 지우고 목록을 다시 본다
                if remove_stray(con, name, added[0], set(was)):
                    now = fwswap.config_files(con)
                    added, gone = sorted(set(now) - set(was)), sorted(set(was) - set(now))
            if added or gone:
                ok = False
                print(name, "| FILES_DIFF 새로 생김:", added, "없어짐:", gone)
            else:
                print(name, f"| FILES_SAME 설정 폴더 파일 {len(now)}개, 백업 때와 같음")
        except OSError:
            ok = False
            print(name, "| 백업 때 파일 목록(backup\\%s_config_files.json)이 없어 비교 못 함. 지금 목록:" % name, now)
        print(name, "| RESULT", "OK" if ok else "FAIL")
    finally:
        con.close()
