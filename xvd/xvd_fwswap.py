# -*- coding: utf-8 -*-
"""XVD-302 FW 교체 도구 (adb 방식). 회사 PC 의 tools\\bench_fwswap.py 에서 XVD 부분만 떼어 낸 것으로 동작은 같다(2026-12-29).
랙 PC 처럼 CoTerm 콘솔 도구가 없는 곳에서도 돌도록 파이썬 기본 모듈만 쓴다.

  python xvd_fwswap.py state   <장비>              읽기만: 버전, setting.ini md5·줄 수, 설정 폴더 목록, SD 여유
  python xvd_fwswap.py backup  <장비>              state 와 같은 내용을 PC 의 백업 폴더에 남긴다(장비에는 아무것도 쓰지 않는다)
  python xvd_fwswap.py install <장비> <이미지 경로>  이미지를 adb 로 넣고 md5 를 대조한 뒤 재부팅. md5 가 다르면 설치 안 함
                                                   마지막 줄: RESULT OK <버전> (바뀜) / RESULT SAME <버전> (이미 그 버전이라 안 넣음) / RESULT FAIL …
  python xvd_fwswap.py check   <장비>              backup 때와 비교(버전 빼고): setting.ini md5, 설정 폴더 목록. 다르면 종료 코드 1

장비: xvd302_xt, xvd302_vz (회사 PC 벤치), rack_xvd302_xt (랙 #4), rack_xvd302_vz (랙 #5)
PC 마다 다른 값은 이 파일 옆의 xvd_site.json 에서 읽는다(xvd_run.py 와 같은 파일). 없으면 회사 PC 값이다.
  {"adb": "<adb.exe 경로>", "fw_backup": "<백업 폴더>", "fw_results": "<설치 기록 폴더>"}
  fw_backup, fw_results 가 없으면 이 파일 옆의 fwswap_backup, fwswap_results 를 쓴다.

이 도구는 전원과 릴레이를 건드리지 않는다. 설치 뒤 30분 안에 새 버전이 안 올라오면 RESULT FAIL 로 끝내고 그대로 둔다.
설정 파일은 백업·복원하지 않는다(설정 원복은 xvd_run.py 가 TC 마다 한다). 예전 FW 로 되돌리려면 그 이미지를 install 한다.
한 번에 한 대만 한다.
"""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _site():
    try:
        d = json.loads((HERE / "xvd_site.json").read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


SITE = _site()
ADB = str(SITE.get("adb") or r"C:\adb\adb.exe")
BACKUP = Path(str(SITE.get("fw_backup") or HERE / "fwswap_backup"))
RESULTS = Path(str(SITE.get("fw_results") or HERE / "fwswap_results"))
# 장비 이름: (adb 시리얼, 이미지 이름 머리, X 이미지 여부)
# 회사 PC 의 XT 만 끝에 X 가 없는 이미지를 받는다. 회사 VZ, 랙 #4(XT), 랙 #5(VZ)는 X 이미지다(장비 버전 끝의 X 로 확인).
ADB_DUTS = {
    "xvd302_xt": ("0013605", "XVD-302_", False),
    "xvd302_vz": ("0014441", "XVD-302_", True),
    "rack_xvd302_xt": ("0011280", "XVD-302_", True),
    "rack_xvd302_vz": ("0010506", "XVD-302_", True),
}
XVD_INI = ("/mnt/user0/config/setting.ini", "/mnt/mmc0/config/setting.ini")
XVD_CFG_DIRS = ("/mnt/user0/config", "/mnt/mmc0/config")
TMP = "/mnt/mmc0/.bench_dl.tmp"


def say(*a):
    print(f"[{time.strftime('%H:%M:%S')}]", *a, flush=True)


def md5_file(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


def need_adb(name, serial):
    rc, out = adb(serial, "get-state", timeout=15)
    if rc != 0 or "device" not in out:
        raise SystemExit(f"{name} adb 연결 없음({serial}) -> 아무것도 하지 않음")


def image_check(name, src):
    """이 장비에 올려도 되는 이미지인지. 아니면 이유, 맞으면 ""."""
    serial, prefix, want_x = ADB_DUTS[name]
    if not src.name.startswith(prefix) or not src.name.lower().endswith(".img"):
        return f"XVD-302 이미지가 아님: {src.name}"
    if src.stem.endswith("X") != want_x:
        return f"이 장비는 끝에 X 가 {'있는' if want_x else '없는'} 이미지를 받는다: {name} <- {src.name}"
    # 브랜치와 같은 계열의 장비에만 올린다(2026-12-14 사용자 결정): VZ 빌드는 vz 장비, 그 밖의 빌드는 xt 장비.
    if src.name.startswith(prefix + "VZ_") != name.endswith("_vz"):
        return f"펌웨어 계열이 장비와 다름(XT/VZ): {name} <- {src.name}"
    return ""


def xvd_install(name, img_path):
    serial, prefix, _ = ADB_DUTS[name]
    src = Path(img_path)
    why = image_check(name, src)
    if why:
        raise SystemExit(why)
    if not src.is_file():
        raise SystemExit(f"이미지 파일이 없음: {src}")
    need_adb(name, serial)
    want_ver = src.stem[len(prefix):]
    res = {"dut": name, "image": str(src), "md5": "", "start": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": False}
    try:
        res["pre"] = xvd_state(serial)
        say("설치 전:", res["pre"]["version"])
        if res["pre"]["version"] == want_ver:
            # 같은 버전을 넣으면 장비는 플래시하지 않는데 버전은 맞게 읽혀서 성공처럼 보인다(2026-12-29 랙 #4 에서 확인).
            # 그래서 아무것도 넣지 않고 따로 표시한다. 장비에는 아무것도 쓰지 않았다.
            res["note"] = "장비가 이미 이 버전이라 설치하지 않음"
            res["same"] = True
            print("RESULT", "SAME", want_ver, "| 장비가 이미 이 버전이라 설치하지 않음(장비에 아무것도 쓰지 않았음)")
            return
        md5 = res["md5"] = md5_file(src)
        size_mb = src.stat().st_size // 1048576 + 1
        adb_sh(serial, f"rm -f {TMP} /mnt/mmc0/program/*.img; sync")
        free = adb_sh(serial, "df -m /mnt/mmc0 | tail -1").split()
        if len(free) >= 4 and free[3].isdigit() and int(free[3]) < size_mb + 100:
            raise SystemExit(f"SD 여유 {free[3]}MB 가 이미지 {size_mb}MB 보다 모자람 -> 설치 안 함")
        say(f"push 시작 ({size_mb}MB)")
        rc, out = adb(serial, "push", str(src), TMP, timeout=3600)
        say("  push:", out.strip().splitlines()[-1] if out.strip() else rc)
        got = adb_sh(serial, f"md5sum {TMP}", timeout=600).split()
        if not got or got[0] != md5:
            adb_sh(serial, f"rm -f {TMP}; sync")
            raise SystemExit(f"md5 불일치({got[:1]} != {md5}) -> 설치 안 함 (장비는 그대로)")
        adb_sh(serial, f"mv {TMP} /mnt/mmc0/program/{src.name}; sync")
        say("md5 일치, program 폴더로 옮김. adb reboot")
        adb(serial, "reboot", timeout=30)
        end, ver, seen = time.time() + 1800, "", False
        while time.time() < end:            # 설치 중 재부팅이 여러 번 있을 수 있다. 버전이 바뀌고 잠잠해질 때까지 본다
            time.sleep(20)
            rc, _ = adb(serial, "get-state", timeout=15)
            if rc != 0:
                continue
            seen = True
            ver = adb_sh(serial, "cat /version", timeout=20).strip().replace("VERSION=", "")
            if ver == want_ver:
                time.sleep(60)
                if adb_sh(serial, "cat /version", timeout=20).strip().replace("VERSION=", "") == want_ver:
                    break
        if not seen:
            res["note"] = "재부팅 뒤 30분 동안 adb 가 한 번도 안 붙음"
            print("RESULT", "FAIL", "adb 없음 | 전원과 릴레이는 건드리지 않았음. 사람이 확인")
            return
        res["post"] = xvd_state(serial)
        say("설치 후:", res["post"]["version"])
        adb_sh(serial, "rm -f /mnt/mmc0/program/*.img; sync")
        res["ok"] = res["post"]["version"] == want_ver
        print("RESULT", "OK" if res["ok"] else "FAIL", res["post"]["version"])
    finally:
        res["end"] = time.strftime("%Y-%m-%d %H:%M:%S")
        RESULTS.mkdir(parents=True, exist_ok=True)
        (RESULTS / f"{time.strftime('%Y%m%d-%H%M%S')}_{name}_{src.name}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv):
    if len(argv) < 3 or argv[1] not in ("state", "backup", "check", "install") or argv[2] not in ADB_DUTS:
        raise SystemExit(__doc__)
    act, name = argv[1], argv[2]
    serial = ADB_DUTS[name][0]
    if act == "install":
        if len(argv) < 4:
            raise SystemExit("이미지 경로가 없음")
        xvd_install(name, argv[3])
        return 0
    need_adb(name, serial)
    d = xvd_state(serial)
    if act == "state":
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0
    if act == "backup":
        d["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        BACKUP.mkdir(parents=True, exist_ok=True)
        (BACKUP / f"{name}_state.json").write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0
    try:
        ref = json.loads((BACKUP / f"{name}_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SystemExit(f"{name} 의 backup 기록이 없음({BACKUP}). backup 을 먼저 한다")
    diff = [f"{f} md5 {ref['ini'].get(f, {}).get('md5')} -> {v.get('md5')}" for f, v in d["ini"].items()
            if v.get("md5") != ref["ini"].get(f, {}).get("md5")]
    new = sorted(set(d["files"]) - set(ref["files"]))
    gone = sorted(set(ref["files"]) - set(d["files"]))
    diff += (["새로 생긴 파일: " + ", ".join(new)] if new else []) + (["없어진 파일: " + ", ".join(gone)] if gone else [])
    say(f"버전: 백업 때 {ref['version']}, 지금 {d['version']}")
    print("RESULT", "OK" if not diff else "DIFF", "| " + " / ".join(diff) if diff else "")
    return 0 if not diff else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
