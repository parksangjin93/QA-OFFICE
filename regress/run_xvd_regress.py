# -*- coding: utf-8 -*-
r"""승인된 XVD-302 회귀 TC(XVD_regress.json)를 회사 PC 의 장비 한 대에서 돌린다.

    python run_xvd_regress.py <xvd302_xt|xvd302_vz> [--lock <잠금 파일>] [--spec <다른 spec>]

- 그 장비에서 검증된 TC 만 돌린다(XT 일감의 TC 는 xvd302_xt, VZ 일감의 TC 는 xvd302_vz).
- 실제 실행은 ..\xvd\xvd_run.py 가 한다. 펌웨어는 바꾸지 않는다. 지금 장비에 올라가 있는 버전으로 돈다.
- 결과: runs\<장비>_<시각>.json(돌린 spec), xvd_history.jsonl(실행마다 한 줄), xvd_state_<장비>.json(지금 상태)
- --lock 을 주면 시작할 때 그 파일을 만들고 끝나면 지운다(검증1 과 같은 장비를 동시에 쓰지 않게, 검토함 서버가 넘긴다).
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = os.path.join(HERE, "XVD_regress.json")
RUNNER = os.path.join(os.path.dirname(HERE), "xvd", "xvd_run.py")
HISTORY = os.path.join(HERE, "xvd_history.jsonl")
DEVICES = ("xvd302_xt", "xvd302_vz")


def now():
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main():
    args = sys.argv[1:]
    if not args or args[0] not in DEVICES:
        print(__doc__)
        return 2
    device, lock, spec_path = args[0], None, SPEC
    if "--lock" in args:
        lock = args[args.index("--lock") + 1]
    if "--spec" in args:
        spec_path = args[args.index("--spec") + 1]
    state_path = os.path.join(HERE, "xvd_state_%s.json" % device)
    with open(spec_path, encoding="utf-8") as f:
        whole = json.load(f)
    cases = [c for c in whole.get("cases") or [] if c.get("device") == device]
    allow = dict((k, whole[k]) for k in ("allow_psu", "allow_acc") if whole.get(k))
    if not cases:
        print("이 장비에서 돌릴 회귀 TC 가 없음: " + device)
        return 2
    stamp = time.strftime("%Y%m%d-%H%M%S")
    os.makedirs(os.path.join(HERE, "runs"), exist_ok=True)
    run_spec = os.path.join(HERE, "runs", "%s_%s.json" % (device, stamp))
    write_json(run_spec, dict(allow, cases=cases))
    if lock:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except OSError:
            print("다른 실행이 이 장비 묶음을 쓰는 중: " + lock)
            return 3
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"job": "XVD 회귀 (%s)" % device, "step": "regress", "device": device, "pid": os.getpid(), "at": now()}, f, ensure_ascii=False)
    started = now()
    write_json(state_path, {"device": device, "pid": os.getpid(), "startedAt": started, "running": True, "total": len(cases)})
    rec = {"at": started, "device": device, "total": len(cases), "spec": run_spec}
    try:
        log_path = run_spec[:-5] + ".log"
        with open(log_path, "w", encoding="utf-8") as log:
            p = subprocess.run([sys.executable, "-X", "utf8", "-u", RUNNER, "run", device, run_spec], cwd=os.path.dirname(RUNNER),
                               stdout=log, stderr=subprocess.STDOUT, timeout=4 * 3600)
        out = open(log_path, encoding="utf-8", errors="replace").read()
        m = re.search(r"^RUN_DIR (.+)$", out, re.M)
        rec.update(exit=p.returncode, log=log_path, runDir=m.group(1).strip() if m else None)
        results, ver = {}, {}
        if m and os.path.isfile(os.path.join(rec["runDir"], "events.jsonl")):
            with open(os.path.join(rec["runDir"], "events.jsonl"), encoding="utf-8") as f:
                for line in f:
                    e = json.loads(line)
                    if e.get("kind") == "tc_done":
                        results[e["tc"]] = {"outcome": e.get("outcome"), "restore": e.get("restore") or ""}
                    elif e.get("kind") in ("run_start", "run_end"):
                        ver[e["kind"]] = {"version": e.get("version"), "md5": e.get("md5")}
                    elif e.get("kind") == "step" and not e.get("ok"):
                        results.setdefault("_fail_" + e["tc"], {"step": e.get("no"), "do": e.get("do"), "note": e.get("note"),
                                                                "cmd": e.get("cmd") or e.get("pattern"), "expect": e.get("expect"),
                                                                "output": str(e.get("output") or "")[:400]})
        cs = []
        for c in cases:
            r = results.get(c["id"]) or {"outcome": "안 돌림"}
            d = {"id": c["id"], "issue": c.get("issue"), "name": c.get("name"), "outcome": r["outcome"]}
            if r.get("restore"):
                d["restore"] = r["restore"]
            if "_fail_" + c["id"] in results:
                d["fail"] = results["_fail_" + c["id"]]
            cs.append(d)
        counts = {}
        for d in cs:
            counts[d["outcome"]] = counts.get(d["outcome"], 0) + 1
        rec.update(cases=cs, counts=counts, fw=(ver.get("run_start") or {}).get("version"),
                   settingSame=(ver.get("run_start") or {}).get("md5") == (ver.get("run_end") or {}).get("md5") if ver.get("run_end") else None)
    except Exception as e:                      # noqa: BLE001
        rec.update(error="%s: %s" % (type(e).__name__, e))
    finally:
        rec["endedAt"] = now()
        with open(HISTORY, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        write_json(state_path, {"device": device, "running": False, "startedAt": started, "endedAt": rec["endedAt"], "last": rec})
        if lock:
            try:
                os.remove(lock)
            except OSError:
                pass
    print(json.dumps({k: rec.get(k) for k in ("device", "fw", "counts", "settingSame", "runDir", "error")}, ensure_ascii=False))
    return 0 if not rec.get("error") else 1


if __name__ == "__main__":
    sys.exit(main())
