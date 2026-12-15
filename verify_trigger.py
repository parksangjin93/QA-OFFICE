# -*- coding: utf-8 -*-
"""검증 시작 요청을 받아 Claude 를 띄우는 도구 (랙 PC 의 예약 작업이 1~2분마다 돌린다).

회사 PC 현황판에서 '검증1 시작' / '검증2 시작' 을 누르면 검토함 queue\\<작업>.json 에 verifyRequest 가 적힌다.
이 도구는 그 요청을 하나 집어서 Claude 를 사람 없이 실행하고, 끝나면 요청 상태를 정리한다.
시험 자체는 Claude 가 지시문(verify1_prompt.md / verify2_prompt.md)대로 한다. 이 도구는 장비를 건드리지 않는다.

    python verify_trigger.py            요청이 있으면 하나 처리
    python verify_trigger.py --check    설정과 대기 중인 요청만 보여주고 끝

Claude 는 사람 없이 돌 때 \\\\fs2 같은 네트워크 경로를 읽지도 실행하지도 못한다. 그래서 이 도구가 시작 전에
필요한 것(작업 파일, TC·리뷰, tools, 검증1 이면 펌웨어 이미지)을 랙 PC 로컬 폴더로 복사하고, Claude 는 그 복사본만 본다.
끝나면 이 도구가 결과(verifyN.json, verifyN.md, 작업 파일의 해당 단계)만 검토함 원본으로 되돌려 쓴다.
로컬 복사본은 <cwd>\\qa_base 에 만든다(Claude 가 쓸 수 있는 곳이 작업 폴더 안뿐이라서). 실행할 때마다 새로 만든다.

설정 파일(랙 PC 에 직접 만든다): %USERPROFILE%\\.qa-verify\\trigger.json
    {
      "claudeExe": "claude 실행 파일의 전체 경로. * 를 넣으면 맞는 것 중 가장 최근 파일을 쓴다(버전 폴더가 바뀌는 경우)",
      "claudeArgs": {"verify1": ["-p", ...], "verify2": ["-p", ...]},
                                                    사람 없이 돌릴 때 필요한 인자. 허용할 도구 범위는 여기서 정한다.
                                                    단계마다 따로 줄 수 있다(검증2 는 읽기만 하므로 더 좁게). 목록 하나로 주면 두 단계에 같이 쓴다.
      "cwd": {"verify1": "C:\\\\fw674", "verify2": "C:\\\\fw674\\\\verify2_work"},     필수. Claude 의 작업 폴더
      "by": {"verify1": "rack-A", "verify2": "rack-B"},
      "busyProcesses": ["run_all", "run_until", "pytest"],   이 글자가 명령줄에 있는 프로세스가 돌면 검증1 을 시작하지 않는다
      "timeoutMin": {"verify1": 360, "verify2": 90}
    }
      "pin": {"verify1_prompt.md": "<sha256>", ...}    선택. 검토함 tools 의 파일이 이 값과 다르면 시작하지 않는다.
설정 파일이 없으면 아무것도 하지 않는다.

검토함 tools 폴더는 여러 사람이 고칠 수 있는 공유 폴더다. 거기 있는 지시문과 도구가 랙에서 사람 없이 실행되므로,
"pin" 에 확인한 파일의 sha256 을 적어 두면 누가 바꿨을 때 시작하지 않고 멈춘다. 지금 값은 --check 가 보여준다.
이 파일(verify_trigger.py) 자체는 예약 작업이 랙 PC 로컬 복사본으로 돌리는 것이 안전하다.

파이썬 표준 라이브러리만 쓴다. Jira·GitLab 에는 아무것도 쓰지 않는다.
"""
import argparse
import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

DEFAULT_BASE = r"\\fs2\TEAM_ds1\FW팀\박상진\검토함"
CONFIG = os.path.join(os.path.expanduser("~"), ".qa-verify", "trigger.json")
KST = timezone(timedelta(hours=9))
LABEL = {"verify1": "검증1", "verify2": "검증2"}
DEFAULTS = {"claudeArgs": ["-p"], "by": {"verify1": "rack-A", "verify2": "rack-B"},
            "busyProcesses": ["run_all", "run_until", "pytest"], "timeoutMin": {"verify1": 360, "verify2": 90}}


def now_iso():
    return datetime.now(KST).replace(microsecond=0).isoformat()


def load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def write_json_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    os.replace(tmp, path)


def update_request(job_path, **changes):
    """작업 파일을 다시 읽어서 verifyRequest 만 고친다(그 사이 다른 쪽이 쓴 내용을 덮지 않게)."""
    job = load_json(job_path)
    req = dict(job.get("verifyRequest") or {})
    req.update(changes)
    job["verifyRequest"] = req
    write_json_atomic(job_path, job)
    return job


def busy_lines(names):
    """하네스가 돌고 있는지. 명령줄에 names 중 하나가 들어 있는 프로세스를 돌려준다."""
    if sys.platform != "win32" or not names:
        return []
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | "
          "ForEach-Object { '{0}`t{1}' -f $_.ProcessId, $_.CommandLine }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, timeout=60).stdout.decode("utf-8", "replace")
    except Exception as e:
        return ["프로세스 목록을 읽지 못함: %s" % type(e).__name__]
    me = str(os.getpid())
    hits = []
    for line in out.splitlines():
        pid, _, cmd = line.partition("\t")
        if pid.strip() == me or "verify_trigger" in cmd:
            continue
        if any(n and n.lower() in cmd.lower() for n in names):
            hits.append(cmd.strip()[:160])
    return hits


def lock_held(lock, max_min):
    """다른 검증이 돌고 있으면 그 내용을 돌려준다. 너무 오래된 잠금은 무시한다."""
    try:
        cur = load_json(lock)
    except (OSError, ValueError):
        return None
    try:
        age = (datetime.now(KST) - datetime.fromisoformat(cur["at"])).total_seconds() / 60
    except Exception:
        age = 0
    return None if age > max_min + 30 else cur


def find_exe(pattern):
    """claudeExe 를 실제 파일로 바꾼다. * 가 있으면 맞는 파일 중 가장 최근에 만들어진 것."""
    pattern = os.path.expandvars(str(pattern or ""))
    if "*" not in pattern:
        return pattern if os.path.isfile(pattern) else ""
    hits = [p for p in glob.glob(pattern) if os.path.isfile(p)]
    return max(hits, key=os.path.getmtime) if hits else ""


def copy_file(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    if os.path.getsize(src) != os.path.getsize(dst):
        raise OSError("복사한 크기가 다름: " + os.path.basename(src))


def make_local(base, cwd, job, step):
    """<cwd>\\qa_base 에 이번 작업에 필요한 것만 복사한다. 돌려주는 값은 그 폴더."""
    import verify_report
    local = os.path.join(cwd, "qa_base")
    if os.path.isdir(local):
        shutil.rmtree(local)          # 이름이 qa_base 인 우리 폴더만 지운다
    jid = job["id"]
    copy_file(os.path.join(base, "queue", jid + ".json"), os.path.join(local, "queue", jid + ".json"))
    for folder in ("tools", os.path.join("work", jid)):
        src = os.path.join(base, folder)
        for name in os.listdir(src):
            p = os.path.join(src, name)
            if os.path.isfile(p) and os.path.getsize(p) < 20 * 1024 * 1024:
                copy_file(p, os.path.join(local, folder, name))
    if step == "verify1" and job.get("issueKey"):
        for fw in verify_report.find_firmware(job):
            copy_file(fw["file"], os.path.join(local, "fw", job["issueKey"], os.path.basename(fw["file"])))
            if fw.get("releaseNote"):
                copy_file(fw["releaseNote"], os.path.join(local, "fw", job["issueKey"], os.path.basename(fw["releaseNote"])))
    return local


def sync_back(base, local, job_path, jid, step):
    """로컬 복사본에서 결과만 원본으로 되돌린다. 해당 단계의 결과 파일 둘과 작업 파일의 그 단계 값뿐이다."""
    try:
        lj = load_json(os.path.join(local, "queue", jid + ".json"))
    except (OSError, ValueError):
        return False
    if (lj.get("steps") or {}).get(step) != "완료" or not isinstance(lj.get(step), dict):
        return False
    for name in (step + ".json", step + ".md"):
        src = os.path.join(local, "work", jid, name)
        if not os.path.isfile(src):
            return False
    for name in (step + ".json", step + ".md"):
        copy_file(os.path.join(local, "work", jid, name), os.path.join(base, "work", jid, name))
    job = load_json(job_path)
    job.setdefault("steps", {})[step] = "완료"
    job[step] = lj[step]
    write_json_atomic(job_path, job)
    return True


PIN_FILES = ("verify_report.py", "verify1_prompt.md", "verify2_prompt.md",
             "bench_fw_method.md", "bench_harness_method.md", "rack_capabilities.md")


def sha256(path):
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def pin_mismatch(base, conf):
    """설정의 pin 과 다른 tools 파일 이름들. pin 이 없으면 빈 목록."""
    pin = conf.get("pin") or {}
    return [n for n, want in pin.items() if sha256(os.path.join(base, "tools", n)) != str(want).lower()]


def pending(base):
    rows = []
    for path in glob.glob(os.path.join(base, "queue", "*.json")):
        try:
            job = load_json(path)
        except (OSError, ValueError):
            continue
        req = job.get("verifyRequest") or {}
        if req.get("state") == "요청됨" and req.get("step") in LABEL:
            rows.append((str(req.get("at") or ""), path, job))
    rows.sort(key=lambda r: r[0])
    return rows


def main():
    for stream in (sys.stdout, sys.stderr):      # 콘솔이 못 찍는 글자 때문에 죽지 않게. pythonw 로 돌면 둘 다 None 이다.
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="검증 시작 요청 처리")
    ap.add_argument("--base", default=os.environ.get("QA_REVIEW_BASE", DEFAULT_BASE))
    ap.add_argument("--config", default=CONFIG)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    base = args.base.rstrip("\\/")
    if not os.path.isdir(os.path.join(base, "queue")):
        print("검토함 폴더에 닿지 않습니다: " + base)
        return 2
    try:
        conf = dict(DEFAULTS, **load_json(args.config))
    except FileNotFoundError:
        print("설정 파일이 없습니다: %s (만드는 법은 이 파일 맨 위 설명)" % args.config)
        return 2
    except ValueError as e:
        print("설정 파일을 읽지 못했습니다: %s" % e)
        return 2
    exe = find_exe(conf.get("claudeExe"))
    if not exe:
        print("claudeExe 가 가리키는 파일이 없습니다: %s" % conf.get("claudeExe"))
        return 2
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # verify_report.py 는 이 파일 옆에 있다

    rows = pending(base)
    # 잠금은 단계별로 따로 둔다. 검증2 는 로그만 읽고 장비를 건드리지 않아서 검증1 이 도는 동안에도 시작한다(2026-12-15).
    # 검증1 끼리, 검증2 끼리는 여전히 한 번에 하나다.
    locks = {"verify1": os.path.join(base, "status", "verify_trigger.lock"),
             "verify2": os.path.join(base, "status", "verify_trigger_verify2.lock")}
    if args.check:
        print("설정: " + args.config)
        print("claude: " + exe)
        for st in ("verify1", "verify2"):
            c = str((conf.get("cwd") or {}).get(st) or "")
            print("%s 작업 폴더: %s" % (LABEL[st], c if os.path.isdir(c) else "없음 또는 미지정 (%s) — 이 단계는 시작하지 못한다" % c))
        print("대기 중인 요청 %d건" % len(rows))
        for at, path, job in rows:
            print("  %s  %s  %s" % (at, LABEL[job["verifyRequest"]["step"]], job.get("id")))
        for st in ("verify1", "verify2"):
            held = lock_held(locks[st], int(conf["timeoutMin"].get(st, 360)))
            print("실행 중인 %s: %s" % (LABEL[st], json.dumps(held, ensure_ascii=False) if held else "없음"))
        print("하네스 프로세스: %s" % (busy_lines(conf.get("busyProcesses")) or "없음"))
        extra = conf.get("claudeArgs") or []
        for st in ("verify1", "verify2"):
            print("%s 실행 인자: %s" % (LABEL[st], " ".join(str(a) for a in (extra.get(st) or [] if isinstance(extra, dict) else extra))))
            if not os.path.isfile(os.path.join(base, "tools", st + "_prompt.md")):
                print("  지시문 파일 없음: tools\\%s_prompt.md" % st)
        for name in ("bench_fw_method.md", "bench_harness_method.md"):
            print("%s: %s" % (name, "있음" if os.path.isfile(os.path.join(base, "tools", name)) else "없음 (검증1 이 멈춘다)"))
        pin = conf.get("pin") or {}
        print("tools 파일 sha256 (설정의 pin 에 적으면 바뀌었을 때 시작하지 않는다):")
        for name in PIN_FILES:
            h = sha256(os.path.join(base, "tools", name))
            mark = "pin 없음" if name not in pin else ("pin 과 같음" if str(pin[name]).lower() == h else "pin 과 다름 — 시작하지 않는다")
            print('  "%s": "%s"   [%s]' % (name, h, mark))
        print("이 스크립트 위치: %s" % os.path.abspath(__file__))
        return 0
    if not rows:
        return 0
    stamp = time.strftime("%H:%M")
    # 요청 순서대로 보되, 그 단계의 잠금이 비어 있는 첫 요청을 잡는다. 못 잡은 요청에는 기다리는 이유를 적는다.
    picked, hits = None, None
    for _, job_path, job in rows:
        step = job["verifyRequest"]["step"]
        held = lock_held(locks[step], int(conf["timeoutMin"].get(step, 360)))
        if held:
            update_request(job_path, waiting="다른 %s 이 도는 중: %s (%s 확인)" % (LABEL[step], held.get("job"), stamp))
            print("다른 %s 이 도는 중: %s" % (LABEL[step], job.get("id")))
            continue
        if step == "verify1":
            if hits is None:
                hits = busy_lines(conf.get("busyProcesses"))
            if hits:
                update_request(job_path, waiting="하네스가 도는 중이라 기다림 (%s 확인)" % stamp)
                print("하네스가 도는 중: " + hits[0])
                continue
        picked = (job_path, job, step)
        break
    if not picked:
        return 0
    job_path, job, step = picked
    lock = locks[step]
    changed = pin_mismatch(base, conf)
    if changed:
        update_request(job_path, state="멈춤", endedAt=now_iso(),
                       why="검토함 tools 의 파일이 랙 PC 에 확인해 둔 것과 다름: %s. 내용을 확인하고 랙 PC 설정의 pin 을 갱신해야 한다." % ", ".join(changed))
        print("pin 과 다른 파일: " + ", ".join(changed))
        return 1
    by = str((conf.get("by") or {}).get(step) or ("rack-A" if step == "verify1" else "rack-B"))
    cwd = str((conf.get("cwd") or {}).get(step) or "")
    if not os.path.isdir(cwd):
        update_request(job_path, state="멈춤", why="랙 PC 설정에 %s 작업 폴더(cwd)가 없음: %s" % (LABEL[step], cwd), endedAt=now_iso())
        return 1

    os.makedirs(os.path.dirname(lock), exist_ok=True)
    write_json_atomic(lock, {"job": job["id"], "step": step, "host": socket.gethostname(), "pid": os.getpid(), "at": now_iso()})
    try:
        local = make_local(base, cwd, job, step)
        # Claude 가 실제로 읽고 실행하는 것은 로컬 복사본이다. 복사한 뒤의 파일로 한 번 더 확인한다.
        changed = pin_mismatch(local, conf)
        if changed:
            raise ValueError("복사한 tools 파일이 확인해 둔 것과 다름: " + ", ".join(changed))
    except Exception as e:
        try:
            os.remove(lock)
        except OSError:
            pass
        update_request(job_path, state="멈춤", why="로컬로 복사하지 못함: %s: %s" % (type(e).__name__, str(e)[:200]), endedAt=now_iso())
        return 1
    try:   # 지시문도 확인을 마친 로컬 복사본에서 읽는다
        with open(os.path.join(local, "tools", step + "_prompt.md"), encoding="utf-8-sig") as f:
            prompt = f.read()
    except OSError:
        try:
            os.remove(lock)
        except OSError:
            pass
        update_request(job_path, state="멈춤", why="지시문 파일이 없음: tools\\%s_prompt.md" % step, endedAt=now_iso())
        return 1
    device = str((job.get("verifyRequest") or {}).get("device") or "")
    prompt += "\n\n===== 이번 실행 =====\n대상 작업: %s\n실행자 이름(by): %s\n검토함 폴더: %s\n" % (job["id"], by, local)
    if device:
        prompt += ("대상 장비: %s (bench 의 duts.yaml 이름. 검증1 은 이 장비 하나로만 한다. 다른 장비는 건드리지 않는다. "
                   "결과의 fw 에는 이 장비에서 읽은 버전을, summary 첫머리에 장비 이름을 적는다)\n" % device)
    started = update_request(job_path, state="시작함", startedAt=now_iso(), host=socket.gethostname(), waiting="")
    started.setdefault("steps", {})[step] = "진행 중"
    started[step] = {"by": by, "startedAt": now_iso()}
    write_json_atomic(job_path, started)
    log_dir = os.path.join(base, "log", "verify_trigger")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "%s_%s_%s.log" % (job["id"], step, time.strftime("%Y%m%d-%H%M%S")))
    tail, code = "", None
    try:
        extra = conf.get("claudeArgs") or []
        if isinstance(extra, dict):
            extra = extra.get(step) or []
        import claude_auth
        p = subprocess.run([exe] + [str(a) for a in extra], input=prompt.encode("utf-8"),
                           capture_output=True, cwd=cwd, timeout=int(conf["timeoutMin"].get(step, 360)) * 60,
                           env=claude_auth.env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        code = p.returncode
        out = p.stdout.decode("utf-8", "replace") + ("\n[stderr]\n" + p.stderr.decode("utf-8", "replace") if p.stderr else "")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace") + "\n[제한 시간을 넘겨 멈춤]"
    except Exception as e:
        out = "[Claude 를 실행하지 못함] %s: %s" % (type(e).__name__, e)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass
    try:
        with open(log_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(out)
    except OSError:
        pass
    tail = " ".join(out.strip().split())[-380:]
    try:
        synced = sync_back(base, local, job_path, job["id"], step)
    except Exception as e:
        synced = False
        tail = "결과를 검토함으로 되돌리지 못함 (%s). 로컬 복사본: %s" % (type(e).__name__, local)

    job = load_json(job_path)
    steps = job.setdefault("steps", {})
    req = dict(job.get("verifyRequest") or {})
    req.update(endedAt=now_iso(), exitCode=code, log=log_path)
    if steps.get(step) == "완료":
        req.update(state="끝남", why="")
        if device and isinstance(job.get(step), dict):
            job[step]["device"] = device
    else:
        # 결과가 기록되지 않았다. 끝난 것으로 치지 않고, 왜 멈췄는지 현황판에 보이게 한다.
        if steps.get(step) == "진행 중":
            steps[step] = "대기"
        req.update(state="멈춤", why=tail or "출력 없이 끝남")
    job["verifyRequest"] = req
    write_json_atomic(job_path, job)
    print("%s %s -> %s" % (LABEL[step], job["id"], req["state"]))
    if step == "verify2" and req["state"] == "끝남":
        # 초안 뼈대: 검증 기록을 옮겨 적기만 한다(Claude 호출 없음). 실패해도 검증 결과는 그대로다.
        try:
            import draft_skeleton
            made, msg = draft_skeleton.make(base, job["id"])
            print("초안 뼈대 %s: %s" % ("만듦" if made else "건너뜀", msg))
        except Exception as e:
            print("초안 뼈대를 만들지 못함 (%s: %s)" % (type(e).__name__, e))
    return 0 if req["state"] == "끝남" else 1


if __name__ == "__main__":
    sys.exit(main())
