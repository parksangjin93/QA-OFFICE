# -*- coding: utf-8 -*-
"""검증 시작 요청을 받아 Claude 를 띄우는 도구 (랙 PC 의 예약 작업이 1~2분마다 돌린다).

회사 PC 현황판에서 '검증1 시작' / '검증2 시작' 을 누르면 검토함 queue\\<작업>.json 에 verifyRequest 가 적힌다.
이 도구는 그 요청을 하나 집어서 Claude 를 사람 없이 실행하고, 끝나면 요청 상태를 정리한다.
시험 자체는 Claude 가 지시문(verify1_prompt.md / verify2_prompt.md)대로 한다. 이 도구는 장비를 건드리지 않는다.

    python verify_trigger.py            요청이 있으면 하나 처리
    python verify_trigger.py --check    설정과 대기 중인 요청만 보여주고 끝

설정 파일(랙 PC 에 직접 만든다): %USERPROFILE%\\.qa-verify\\trigger.json
    {
      "claudeExe": "claude 실행 파일의 전체 경로",
      "claudeArgs": {"verify1": ["-p", ...], "verify2": ["-p", ...]},
                                                    사람 없이 돌릴 때 필요한 인자. 허용할 도구 범위는 여기서 정한다.
                                                    단계마다 따로 줄 수 있다(검증2 는 읽기만 하므로 더 좁게). 목록 하나로 주면 두 단계에 같이 쓴다.
      "cwd": {"verify1": "하네스 폴더", "verify2": "하네스 폴더"},
      "by": {"verify1": "rack-A", "verify2": "rack-B"},
      "busyProcesses": ["run_all", "run_until", "pytest"],   이 글자가 명령줄에 있는 프로세스가 돌면 검증1 을 시작하지 않는다
      "timeoutMin": {"verify1": 360, "verify2": 90}
    }
설정 파일이 없으면 아무것도 하지 않는다.

파이썬 표준 라이브러리만 쓴다. Jira·GitLab 에는 아무것도 쓰지 않는다.
"""
import argparse
import glob
import json
import os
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
    exe = str(conf.get("claudeExe") or "")
    if not os.path.isfile(exe):
        print("claudeExe 가 가리키는 파일이 없습니다: " + exe)
        return 2

    rows = pending(base)
    lock = os.path.join(base, "status", "verify_trigger.lock")
    if args.check:
        print("설정: " + args.config)
        print("대기 중인 요청 %d건" % len(rows))
        for at, path, job in rows:
            print("  %s  %s  %s" % (at, LABEL[job["verifyRequest"]["step"]], job.get("id")))
        held = lock_held(lock, max(conf["timeoutMin"].values()))
        print("실행 중인 검증: %s" % (json.dumps(held, ensure_ascii=False) if held else "없음"))
        print("하네스 프로세스: %s" % (busy_lines(conf.get("busyProcesses")) or "없음"))
        extra = conf.get("claudeArgs") or []
        for st in ("verify1", "verify2"):
            print("%s 실행 인자: %s" % (LABEL[st], " ".join(str(a) for a in (extra.get(st) or [] if isinstance(extra, dict) else extra))))
            if not os.path.isfile(os.path.join(base, "tools", st + "_prompt.md")):
                print("  지시문 파일 없음: tools\\%s_prompt.md" % st)
        for name in ("rack_fw_method.md", "rack_harness_method.md"):
            print("%s: %s" % (name, "있음" if os.path.isfile(os.path.join(base, "tools", name)) else "없음 (검증1 이 멈춘다)"))
        return 0
    if not rows:
        return 0
    _, job_path, job = rows[0]
    step = job["verifyRequest"]["step"]
    stamp = time.strftime("%H:%M")

    held = lock_held(lock, int(conf["timeoutMin"].get(step, 360)))
    if held:
        update_request(job_path, waiting="다른 검증이 도는 중: %s (%s 확인)" % (held.get("job"), stamp))
        print("다른 검증이 도는 중")
        return 0
    if step == "verify1":
        hits = busy_lines(conf.get("busyProcesses"))
        if hits:
            update_request(job_path, waiting="하네스가 도는 중이라 기다림 (%s 확인)" % stamp)
            print("하네스가 도는 중: " + hits[0])
            return 0
    prompt_path = os.path.join(base, "tools", step + "_prompt.md")
    try:
        with open(prompt_path, encoding="utf-8-sig") as f:
            prompt = f.read()
    except OSError:
        update_request(job_path, state="멈춤", why="지시문 파일이 없음: tools\\%s_prompt.md" % step, endedAt=now_iso())
        return 1
    by = str((conf.get("by") or {}).get(step) or ("rack-A" if step == "verify1" else "rack-B"))
    prompt += "\n\n===== 이번 실행 =====\n대상 작업: %s\n실행자 이름(by): %s\n검토함 폴더: %s\n" % (job["id"], by, base)

    os.makedirs(os.path.dirname(lock), exist_ok=True)
    write_json_atomic(lock, {"job": job["id"], "step": step, "host": socket.gethostname(), "pid": os.getpid(), "at": now_iso()})
    update_request(job_path, state="시작함", startedAt=now_iso(), host=socket.gethostname(), waiting="")
    log_dir = os.path.join(base, "log", "verify_trigger")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "%s_%s_%s.log" % (job["id"], step, time.strftime("%Y%m%d-%H%M%S")))
    cwd = str((conf.get("cwd") or {}).get(step) or "") or None
    tail, code = "", None
    try:
        extra = conf.get("claudeArgs") or []
        if isinstance(extra, dict):
            extra = extra.get(step) or []
        p = subprocess.run([exe] + [str(a) for a in extra], input=prompt.encode("utf-8"),
                           capture_output=True, cwd=cwd, timeout=int(conf["timeoutMin"].get(step, 360)) * 60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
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

    job = load_json(job_path)
    steps = job.setdefault("steps", {})
    req = dict(job.get("verifyRequest") or {})
    req.update(endedAt=now_iso(), exitCode=code, log=log_path)
    if steps.get(step) == "완료":
        req.update(state="끝남", why="")
    else:
        # 결과가 기록되지 않았다. 끝난 것으로 치지 않고, 왜 멈췄는지 현황판에 보이게 한다.
        if steps.get(step) == "진행 중":
            steps[step] = "대기"
        req.update(state="멈춤", why=tail or "출력 없이 끝남")
    job["verifyRequest"] = req
    write_json_atomic(job_path, job)
    print("%s %s -> %s" % (LABEL[step], job["id"], req["state"]))
    return 0 if req["state"] == "끝남" else 1


if __name__ == "__main__":
    sys.exit(main())
