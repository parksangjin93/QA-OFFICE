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
      "timeoutMin": {"verify1": 360, "verify2": 90},
      "maxParallel": {"verify1": 4},                 선택. 검증1 을 동시에 몇 개까지 돌릴지(기본 1). 검증2 는 늘 한 번에 하나다
      "groups": {"xvd302_xt": "A", "xvd302_vz": "A", "ix3000": "D"}
                                                    선택. 장비 -> 릴레이 묶음. 같은 묶음의 장비는 ACC 릴레이를 같이 써서 동시에 돌리지 않는다.
                                                    여기 없는 장비는 전부 한 묶음("_")으로 본다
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
            "busyProcesses": ["run_all", "run_until", "pytest"], "timeoutMin": {"verify1": 360, "verify2": 90},
            "maxParallel": {"verify1": 1}, "groups": {}, "steps": ["verify1", "verify2"]}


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


# 요청 칸(2026-12-24). verifyRequest: 일감의 본 요청(검증1·검증2). verifyExtra: 둘째 장비의 검증1 요청.
# 둘째 장비의 결과는 일감의 verify1 을 건드리지 않고 verify1Runs[<장비>] 와 work\<일감>\verify1.<장비>.json 에 따로 남는다.
SLOT, EXTRA = "verifyRequest", "verifyExtra"


def req_of(job, slot=SLOT):
    req = dict(job.get(slot) or {})
    if slot == EXTRA:
        req["step"] = "verify1"
    return req


def update_request(job_path, _slot=SLOT, **changes):
    """작업 파일을 다시 읽어서 요청 칸 하나만 고친다(그 사이 다른 쪽이 쓴 내용을 덮지 않게)."""
    job = load_json(job_path)
    req = dict(job.get(_slot) or {})
    req.update(changes)
    job[_slot] = req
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
    if not os.path.exists(lock):
        return None
    try:
        cur = load_json(lock)
        if not isinstance(cur, dict):
            raise ValueError("잠금 내용이 객체가 아님")
    except (OSError, ValueError):
        # 다른 쪽이 갱신하는 순간이거나 깨진 파일이다. 지우지 않고 잠긴 것으로 본다(다음 주기에 다시 읽는다).
        # 파일 수정 시각까지 오래됐을 때만 죽은 잠금으로 본다.
        try:
            age = (time.time() - os.path.getmtime(lock)) / 60
        except OSError:
            return None        # 읽는 사이에 지워졌다
        return None if age > max_min + 30 else {"job": None, "step": "?", "unreadable": True}
    try:
        age = (datetime.now(KST) - datetime.fromisoformat(cur["at"])).total_seconds() / 60
    except Exception:
        age = 0
    return None if age > max_min + 30 else cur


def group_of(conf, device):
    return str((conf.get("groups") or {}).get(device) or "_")


def v1_lock_path(base, group):
    return os.path.join(base, "status", "verify_trigger_v1_%s.lock" % "".join(c for c in group if c.isalnum() or c == "_"))


def v1_active(base, max_min):
    """지금 돌고 있는 검증1 들: [(묶음, 잠금 내용)]. 예전 방식의 잠금(verify_trigger.lock)은 묶음 "*" 로 돌려준다."""
    out = []
    old = lock_held(os.path.join(base, "status", "verify_trigger.lock"), max_min)
    if old:
        out.append(("*", old))
    for p in glob.glob(os.path.join(base, "status", "verify_trigger_v1_*.lock")):
        cur = lock_held(p, max_min)
        if cur:
            out.append((os.path.basename(p)[len("verify_trigger_v1_"):-len(".lock")], cur))
    return out


def psu_hold(conf, device):
    """이 장비가 쓰는 전원공급기(PSU)의 전압을 다른 장비의 TC 가 바꿔 둔 중이면 그 잠금 내용. 아니면 None.
    잠금을 잡은 실행이 죽어 있으면 설정의 psuRecover 명령(처음 전압으로 되돌리는 것)을 한 번 돌리고 다시 본다."""
    path = (conf.get("psuLocks") or {}).get(device)
    if not path or not os.path.exists(path):
        return None
    cmd = conf.get("psuRecover")
    if cmd:
        try:
            r = subprocess.run([str(c) for c in cmd], capture_output=True, timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            print("PSU: " + r.stdout.decode("utf-8", "replace").strip()[:200])
        except Exception as e:
            print("PSU 복구 명령을 돌리지 못함: %s" % type(e).__name__)
    if not os.path.exists(path):
        return None
    try:
        return load_json(path)
    except (OSError, ValueError):
        return {"dut": "?"}


def preflight(conf, device):
    """설정의 preflight 에 이 장비의 점검 명령이 있으면 돌린다. 통과하거나 명령이 없으면 "", 아니면 멈춘 이유.
    명령은 읽기만 해야 한다. 종료 코드 0 이 통과이고, 표준 출력 마지막 줄이 JSON({"problems": [...]})이면 그 내용을 이유로 쓴다."""
    cmd = (conf.get("preflight") or {}).get(device)
    if not cmd:
        return ""
    try:
        r = subprocess.run([str(c) for c in cmd], capture_output=True, timeout=120,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "점검 명령이 120초 안에 끝나지 않음"
    except Exception as e:
        return "점검 명령을 돌리지 못함 (%s)" % type(e).__name__
    out = r.stdout.decode("utf-8", "replace").strip()
    print("사전 점검(%s): 종료 %s %s" % (device, r.returncode, out[-200:]))
    if r.returncode == 0:
        return ""
    try:
        probs = json.loads(out.splitlines()[-1]).get("problems") or []
        why = "; ".join(str(x) for x in probs)
    except Exception:
        why = ""
    return (why or out[-200:] or "점검 명령이 실패(종료 코드 %s)" % r.returncode)[:400]


def take_lock(lock, data, max_min):
    """잠금 파일을 새로 만든다. 이미 있으면(다른 실행이 방금 잡았으면) False. 너무 오래된 잠금은 지우고 잡는다."""
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    if os.path.exists(lock) and not lock_held(lock, max_min):
        try:
            os.remove(lock)
        except OSError:
            return False
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return True


def busy_for(conf, hits, device, others_running):
    """하네스 프로세스 가운데 이 장비의 검증1 을 막는 것. 명령줄의 장비 이름으로 가린다.
    같은 묶음 장비의 것은 막는다. 다른 묶음 장비의 것은 상관없다. 장비 이름이 없는 것은, 다른 검증1 이 돌고 있으면
    그쪽 것으로 보고 넘어가고, 아무 검증1 도 안 돌면 사람이 돌리는 것으로 보고 막는다."""
    groups = conf.get("groups") or {}
    mine = group_of(conf, device)
    out = []
    for cmd in hits:
        low = cmd.lower()
        named = [d for d in groups if d.lower() in low]
        if named:
            if any(groups[d] == mine for d in named):
                out.append(cmd)
        elif not others_running:
            out.append(cmd)
    return out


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


def cache_firmware(fw, job, keep=5):
    """검증1 이 올릴 수정 FW 를 제품별 보관 폴더에 복사해 둔다(최근 keep 개). 다음 일감의 수정 전 FW 로 쓴다.
    카탈로그·빌드 폴더가 정리돼도 남는다. 실패해도 검증에는 영향이 없다."""
    import re
    import verify_report
    folder = os.path.join(verify_report.FW_CACHE, re.sub(r"[^A-Za-z0-9_-]", "", str(fw.get("product") or "")))
    name = os.path.basename(fw["file"])
    dst = os.path.join(folder, name)
    if not (os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(fw["file"])):
        copy_file(fw["file"], dst)
    write_json_atomic(dst + ".json", {"product": fw.get("product"), "builtAt": fw.get("builtAt"), "from": os.path.basename(os.path.dirname(fw["file"])),
                                      "issueKey": job.get("issueKey"), "sha": job.get("sha"), "branch": job.get("branch"), "cachedAt": now_iso()})
    metas = []
    for n in os.listdir(folder):
        if n.lower().endswith(".img"):
            try:
                metas.append((str(load_json(os.path.join(folder, n + ".json")).get("builtAt") or ""), n))
            except Exception:
                metas.append(("", n))
    # XVD 는 XT·VZ 가 한 제품 폴더에 섞이지 않게 계열별로 센다
    for fam in (True, False):
        mine = sorted(m for m in metas if ("_VZ_" in m[1].upper()) == fam)
        for _, n in mine[:-keep]:
            for p in (os.path.join(folder, n), os.path.join(folder, n + ".json")):
                try:
                    os.remove(p)
                except OSError:
                    pass


def note_tag_builds(job):
    """태그 빌드 제품(XVM508)은 받은 폴더가 7일 지나면 비워진다. 지금 있는 빌드의 이름과 만든 시각을 적어 둔다(이미지는 복사하지 않는다)."""
    import verify_report
    for product in job.get("products") or []:
        if product not in verify_report.TAG_BUILD_PRODUCTS:
            continue
        path = os.path.join(verify_report.FW_CACHE, product, "seen.json")
        try:
            seen = load_json(path)
        except Exception:
            seen = {}
        for e in os.scandir(verify_report.TAG_BUILD_DIR):
            if e.name.lower().endswith(".img") and e.name.upper().startswith(product.upper() + "_") and e.name not in seen:
                seen[e.name] = datetime.fromtimestamp(e.stat().st_mtime, verify_report.KST).replace(microsecond=0).isoformat()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_json_atomic(path, seen)


def make_local(base, cwd, job, step, name="qa_base", device=None, before=False):
    """<cwd>\\<name> 에 이번 작업에 필요한 것만 복사한다. 돌려주는 값은 그 폴더.
    검증1 은 장비마다 폴더를 따로 쓴다(qa_base_<장비>). 동시에 도는 다른 검증1 의 폴더를 지우지 않게."""
    import verify_report
    if not name.startswith("qa_base"):
        raise ValueError("작업 폴더 이름이 qa_base 로 시작하지 않음: " + name)
    local = os.path.join(cwd, name)
    if os.path.isdir(local):
        shutil.rmtree(local)          # 이름이 qa_base 로 시작하는 우리 폴더만 지운다
    jid = job["id"]
    copy_file(os.path.join(base, "queue", jid + ".json"), os.path.join(local, "queue", jid + ".json"))
    for folder in ("tools", os.path.join("work", jid)):
        src = os.path.join(base, folder)
        for name in os.listdir(src):
            p = os.path.join(src, name)
            if os.path.isfile(p) and os.path.getsize(p) < 20 * 1024 * 1024:
                copy_file(p, os.path.join(local, folder, name))
    if step == "verify2":
        # 랙 PC 에서 돌린 검증1 의 근거 로그는 원본 검토함 work\<일감>\logs\ 에만 있다. 검증2 가 읽을 수 있게 같은 위치로 복사한다
        # (2026-12-29: XVD302-793 검증2 가 로그를 못 열어 3건 모두 근거 부족). 200MB 넘는 파일은 건너뛴다.
        src = os.path.join(base, "work", jid, "logs")
        n = 0
        for root, _dirs, files in os.walk(src):
            for fn in files:
                p = os.path.join(root, fn)
                if os.path.getsize(p) <= 200 * 1024 * 1024:
                    copy_file(p, os.path.join(local, "work", jid, "logs", os.path.relpath(p, src)))
                    n += 1
        if n:
            print("검증1 근거 로그 %d개를 로컬로 복사: work\\%s\\logs" % (n, jid))
    if step == "verify1" and job.get("issueKey"):
        for fw in verify_report.find_firmware(job):
            copy_file(fw["file"], os.path.join(local, "fw", job["issueKey"], os.path.basename(fw["file"])))
            if before:
                try:
                    cache_firmware(fw, job)
                except Exception as e:
                    print("수정 FW 를 보관하지 못함(검증은 계속): %s: %s" % (type(e).__name__, str(e)[:160]))
            if fw.get("releaseNote"):
                copy_file(fw["releaseNote"], os.path.join(local, "fw", job["issueKey"], os.path.basename(fw["releaseNote"])))
        if before:
            # 수정 전 FW 실행(2026-12-22): 대상 TC 가 있을 때만, 이 장비가 받는 직전 빌드 하나를 fw_prev 에 둔다.
            # 못 찾으면 조용히 건너뛴다(검증1 은 수정 FW 로만 돈다).
            try:
                note_tag_builds(job)
            except Exception as e:
                print("태그 빌드 목록을 적지 못함(검증은 계속): %s: %s" % (type(e).__name__, str(e)[:160]))
            try:
                work = os.path.join(base, "work", jid)
                cam = verify_report.direct_numbers(work)
                want = [n for n in verify_report.before_numbers(work) if n not in cam]
                prev = verify_report.find_prev_firmware(job, None, device) if want else []
                # known: 이 커밋보다 먼저 만들어진 빌드의 버전 목록. 장비에 이 중 하나가 있으면 FW 를 바꾸지 않고 수정 전 실행을 한다.
                known = [{"product": c["product"], "version": c["version"], "builtAt": c["builtAt"], "from": c["from"]}
                         for c in (verify_report.before_candidates(job, device) if want else [])]
                files = {}
                for fw in prev:
                    name2 = os.path.basename(fw["file"])
                    copy_file(fw["file"], os.path.join(local, "fw_prev", job["issueKey"], name2))
                    files[name2] = {"product": fw["product"], "builtAt": fw["builtAt"], "from": fw["from"]}
                if files or known:
                    os.makedirs(os.path.join(local, "fw_prev", job["issueKey"]), exist_ok=True)
                    write_json_atomic(os.path.join(local, "fw_prev", job["issueKey"], "prev.json"), {"files": files, "known": known})
            except Exception as e:
                shutil.rmtree(os.path.join(local, "fw_prev"), ignore_errors=True)
                print("수정 전 FW 를 준비하지 못해 건너뜀: %s: %s" % (type(e).__name__, str(e)[:160]))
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


LOG_MAX = 200 * 1024 * 1024
LOGIN_REFRESH_S = 6 * 3600
# claude 가 내는 경고는 "A 와 B 사이에 끝난다"이고 `claude auth status` 의 loginExpiresAt 은 늦은 쪽(B)이다.
# 랙 PC 실측(2026-12-24): 경고 12/28~12/31, loginExpiresAt 12/31. 이른 쪽은 3일 앞이었다. 한 건으로 잡은 값이다.
LOGIN_EARLY_DAYS = 3


def login_state(base, exe, force=False):
    """이 PC 의 Claude 로그인 상태(2026-12-24). 무인 실행은 PC 에 저장된 로그인으로 도는데 그 로그인에는 만료일이 있다.
    `claude auth status` 를 읽기만 하고, 결과를 status\\claude_login_<PC 이름>.json 에 적어 현황판이 보게 한다.
    토큰(CLAUDE_CODE_OAUTH_TOKEN)이 있으면 저장된 로그인을 쓰지 않으므로 만료를 보지 않는다. 토큰 값은 읽어 적지 않는다.
    돌려주는 값: {"host", "at", "token"(출처 한 단어), "loggedIn", "expiresAt", "expired"} 또는 확인하지 못하면 None."""
    path = os.path.join(base, "status", "claude_login_%s.json" % "".join(c for c in socket.gethostname() if c.isalnum() or c in "-_"))
    if not force:
        try:
            if time.time() - os.path.getmtime(path) < LOGIN_REFRESH_S:
                return load_json(path)
        except (OSError, ValueError):
            pass
    try:
        import claude_auth
        st = {"host": socket.gethostname(), "at": now_iso(), "token": claude_auth.source(), "loggedIn": None, "expiresAt": None, "expired": False}
        if st["token"] == "없음":
            p = subprocess.run([exe, "auth", "status"], capture_output=True, timeout=40, env=claude_auth.env(),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            text = p.stdout.decode("utf-8", "replace")
            data = json.loads(text[text.index("{"):text.rindex("}") + 1])
            st["loggedIn"] = bool(data.get("loggedIn"))
            st["expiresAt"] = data.get("loginExpiresAt") or None
            if st["expiresAt"]:
                end = datetime.fromisoformat(str(st["expiresAt"]).replace("Z", "+00:00"))
                st["expired"] = end <= datetime.now(end.tzinfo)
                st["expiresAt"] = end.astimezone(KST).replace(microsecond=0).isoformat()
                st["earliest"] = (end - timedelta(days=LOGIN_EARLY_DAYS)).astimezone(KST).replace(microsecond=0).isoformat()
        write_json_atomic(path, st)
        return st
    except Exception as e:
        print("Claude 로그인 상태를 확인하지 못함(검증은 막지 않음): %s" % type(e).__name__)
        return None


def login_hint(st):
    """Claude 가 결과 없이 끝났을 때, 로그인이 끝나는 기간 안이면 사유 앞에 붙일 우리말 한 줄. 아니면 ''.
    이른 쪽 날짜부터는 loginExpiresAt 전이라도 끊길 수 있어서, 사전 확인은 통과하고 여기로 온다."""
    try:
        if not st or st.get("token") != "없음" or not st.get("earliest"):
            return ""
        early = datetime.fromisoformat(st["earliest"])
        if datetime.now(early.tzinfo) < early:
            return ""
        return ("이 PC(%s)의 Claude 로그인이 끝나는 기간입니다(빠르면 %s, 늦어도 %s). 로그인이 끊겨서 멈췄을 수 있습니다. "
                "그 PC 에서 claude auth login 을 하거나 setup-token 토큰을 환경변수에 넣어 주세요. Claude 출력: "
                % (st.get("host"), st["earliest"][:10], str(st.get("expiresAt"))[:10]))
    except Exception:
        return ""


def login_block(st):
    """로그인 때문에 검증을 띄워도 바로 죽을 상태면 그 이유. 아니거나 모르면 ''."""
    if not st or st.get("token") != "없음":
        return ""
    if st.get("loggedIn") is False:
        return "이 PC(%s)에 Claude 로그인이 없습니다" % st.get("host")
    if st.get("expired"):
        return "이 PC(%s)의 Claude 로그인이 %s 에 끝났습니다" % (st.get("host"), str(st.get("expiresAt"))[:16].replace("T", " "))
    return ""


def sync_logs(base, local, jid):
    """검증1 이 로컬 work\\<일감>\\logs\\ 에 둔 근거 로그를 원본 검토함의 같은 위치로 옮긴다(2026-12-24).
    검증2 가 다른 PC 에서 돌 때 그 PC 가 로그를 읽을 수 있게 하기 위해서다. 200MB 넘는 파일은 옮기지 않고 알린다."""
    src = os.path.join(local, "work", jid, "logs")
    n = 0
    for root, _dirs, names in os.walk(src):
        for name in names:
            p = os.path.join(root, name)
            rel = os.path.relpath(p, src)
            try:
                if os.path.getsize(p) > LOG_MAX:
                    print("근거 로그가 200MB 를 넘어 옮기지 않음: %s (%d MB)" % (rel, os.path.getsize(p) // 1048576))
                    continue
                copy_file(p, os.path.join(base, "work", jid, "logs", rel))
                n += 1
            except OSError as e:
                print("근거 로그를 옮기지 못함: %s (%s)" % (rel, type(e).__name__))
    if n:
        print("근거 로그 %d개를 검토함으로 옮김: work\\%s\\logs" % (n, jid))
    return n


def strip_for_extra(local, jid, device):
    """둘째 장비용 로컬 복사본에서 본 장비의 검증 결과를 걷어 낸다. 걷어 내지 않으면 이미 끝난 일감으로 보인다."""
    path = os.path.join(local, "queue", jid + ".json")
    job = load_json(path)
    steps = job.setdefault("steps", {})
    steps["verify1"], steps["verify2"] = "대기", "대기"
    for k in ("verify1", "verify2", "verify1Runs", EXTRA):
        job.pop(k, None)
    job[SLOT] = {"step": "verify1", "state": "시작함", "device": device}
    write_json_atomic(path, job)
    work = os.path.join(local, "work", jid)
    for name in os.listdir(work):
        if name.startswith(("verify1.", "verify2.")):
            os.remove(os.path.join(work, name))
    shutil.rmtree(os.path.join(work, "logs"), ignore_errors=True)


def sync_back_extra(base, local, job_path, jid, device):
    """둘째 장비의 결과를 원본으로 되돌린다. 파일은 verify1.<장비>.json/.md, 작업 파일에는 verify1Runs[<장비>]."""
    try:
        lj = load_json(os.path.join(local, "queue", jid + ".json"))
    except (OSError, ValueError):
        return False
    if (lj.get("steps") or {}).get("verify1") != "완료" or not isinstance(lj.get("verify1"), dict):
        return False
    safe = "".join(c for c in device if c.isalnum() or c == "_")
    for ext in ("json", "md"):
        if not os.path.isfile(os.path.join(local, "work", jid, "verify1." + ext)):
            return False
    for ext in ("json", "md"):
        copy_file(os.path.join(local, "work", jid, "verify1." + ext), os.path.join(base, "work", jid, "verify1.%s.%s" % (safe, ext)))
    job = load_json(job_path)
    job.setdefault("verify1Runs", {})[device] = dict(lj["verify1"], device=device)
    write_json_atomic(job_path, job)
    return True


PIN_FILES = ("verify_report.py", "verify1_prompt.md", "verify2_prompt.md",
             "bench_fw_method.md", "bench_harness_method.md", "rack_capabilities.md",
             "rack_harness_method.md", "rack_fw_method.md")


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
        for slot in (SLOT, EXTRA):
            req = req_of(job, slot)
            if req.get("state") == "요청됨" and req.get("step") in LABEL:
                rows.append((str(req.get("at") or ""), path, job, slot))
    rows.sort(key=lambda r: r[0])
    return rows


def my_steps_check(conf):
    return set(conf.get("steps") or LABEL)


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
        os.makedirs(os.path.join(base, "status"), exist_ok=True)
        os.listdir(os.path.join(base, "status"))
    except OSError as e:
        print("검토함 status 폴더를 읽지 못해 시작하지 않습니다(도는 검증·하네스를 볼 수 없음): %s" % type(e).__name__)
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

    try:
        if args.check:
            raise RuntimeError("점검(--check)은 살아 있음 표시를 남기지 않는다. 예약 작업이 실제로 돌 때만 남긴다")
        # 살아 있음 표시(2026-12-24): 이 PC 의 실행기가 돌고 있고 어떤 장비를 집는지 현황판이 알게 한다.
        # 꺼진 PC 의 장비로 "검증 시작"을 누르면 요청이 그대로 남기 때문이다.
        write_json_atomic(os.path.join(base, "status", "verify_trigger_alive_%s.json" % "".join(c for c in socket.gethostname() if c.isalnum() or c in "-_")),
                          {"host": socket.gethostname(), "at": now_iso(), "devices": sorted(conf.get("groups") or {}),
                           "steps": sorted(conf.get("steps") or LABEL)})
    except Exception:
        pass
    try:
        login_state(base, exe)          # 6시간에 한 번 로그인 만료일을 읽어 현황판용 파일에 적는다
    except Exception:
        pass
    rows = pending(base)
    # 다른 PC 장비의 검증1 요청은 건드리지 않는다(2026-12-23). 장비 이름이 이 PC 설정의 groups 에 있어야 집는다.
    # groups 가 비어 있는 설정(예전 방식)과 장비 이름이 없는 요청은 전처럼 집는다. 검증2 는 장비를 안 써서 가리지 않는다.
    my_devs = set(conf.get("groups") or {})
    my_steps = set(conf.get("steps") or LABEL)       # 이 PC 가 집는 단계. 랙은 ["verify1"] 만 둔다(검증2 는 회사 PC).

    def _mine(job, slot):
        req = req_of(job, slot)
        dev = str(req.get("device") or "")
        if req.get("step") not in my_steps:
            return False
        return req.get("step") != "verify1" or not dev or not my_devs or dev in my_devs
    others = [r for r in rows if not _mine(r[2], r[3])]
    rows = [r for r in rows if _mine(r[2], r[3])]
    for _, _p, j, sl in others:
        print("이 PC 가 집지 않는 요청: %s (%s, %s)" % (j.get("id"), req_of(j, sl).get("step"), req_of(j, sl).get("device")))
    # 검증2 는 로그만 읽고 장비를 건드리지 않아서 검증1 이 도는 동안에도 시작한다(2026-12-15). 검증2 끼리는 한 번에 하나다.
    # 검증1 은 릴레이 묶음마다 잠금을 따로 둔다(2026-12-18). 묶음이 다른 장비끼리는 maxParallel 개까지 같이 돈다.
    locks = {"verify2": os.path.join(base, "status", "verify_trigger_verify2.lock")}
    max_v1 = max(1, int((conf.get("maxParallel") or {}).get("verify1") or 1))
    t_v1 = int(conf["timeoutMin"].get("verify1", 360))
    if args.check:
        print("설정: " + args.config)
        print("claude: " + exe)
        for st in ("verify1", "verify2"):
            c = str((conf.get("cwd") or {}).get(st) or "")
            print("%s 작업 폴더: %s" % (LABEL[st], c if os.path.isdir(c) else "없음 또는 미지정 (%s) — 이 단계는 시작하지 못한다" % c))
        print("대기 중인 요청 %d건" % len(rows))
        for at, path, job, sl in rows:
            print("  %s  %s  %s%s" % (at, LABEL[req_of(job, sl)["step"]], job.get("id"),
                                    "  (둘째 장비 %s)" % req_of(job, sl).get("device") if sl == EXTRA else ""))
        act = v1_active(base, t_v1)
        # 하네스가 잡은 잠금(step harness)은 동시 실행 한도에 세지 않는다. 표시도 나눠 찍는다(2026-12-29)
        v1_only = [(g, cur) for g, cur in act if (cur or {}).get("step") != "harness"]
        hn_only = [(g, cur) for g, cur in act if (cur or {}).get("step") == "harness"]
        print("실행 중인 검증1 (%d / 동시 %d 까지): %s" % (len(v1_only), max_v1, "없음" if not v1_only else ""))
        for g, cur in v1_only:
            print("  묶음 %s: %s" % (g, json.dumps(cur, ensure_ascii=False)))
        print("하네스가 잡은 묶음 (%d, 한도에 안 셈): %s" % (len(hn_only), ", ".join(g for g, _ in hn_only) or "없음"))
        print("장비 묶음: %s" % (json.dumps(conf.get("groups") or {}, ensure_ascii=False) or "없음"))
        held = lock_held(locks["verify2"], int(conf["timeoutMin"].get("verify2", 90)))
        print("실행 중인 검증2: %s" % (json.dumps(held, ensure_ascii=False) if held else "없음"))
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
        # 검증을 띄울 때 이 파일 옆에서 불러오는 모듈. 없으면 요청을 집은 뒤에야 멈추므로 여기서 미리 본다.
        for mod, why in (("claude_auth", "Claude 를 띄우지 못한다"), ("verify_report", "작업 폴더를 만들지 못한다")):
            try:
                m = __import__(mod)
                extra_note = " (로그인 토큰: %s)" % m.source() if mod == "claude_auth" else ""
                print("%s.py: 있음%s" % (mod, extra_note))
            except Exception as e:
                print("%s.py: 불러오지 못함 (%s) — %s" % (mod, type(e).__name__, why))
        for mod in ("draft_skeleton", "regress_candidates"):
            if "verify2" in my_steps_check(conf):
                try:
                    __import__(mod)
                    print("%s.py: 있음" % mod)
                except Exception as e:
                    print("%s.py: 불러오지 못함 (%s) — 검증2 뒤 초안 뼈대·회귀 후보를 못 만든다(검증 결과는 그대로)" % (mod, type(e).__name__))
        fw_roots = []
        try:
            import verify_report as _vr
            fw_roots = sorted(set(list(getattr(_vr, "FW_ROOTS", {}).values()) + [getattr(_vr, "XVD_ARTIFACTS", "")]))
        except Exception:
            pass
        for r in fw_roots:
            if r:
                print("FW 폴더 %s: %s" % ("읽힘" if os.path.isdir(r) else "안 읽힘", r))
        ls = login_state(base, exe, force=True)
        if not ls:
            print("Claude 로그인: 확인하지 못함")
        elif ls.get("token") != "없음":
            print("Claude 로그인: 토큰으로 실행(%s). 저장된 로그인의 만료일은 보지 않음" % ls.get("token"))
        else:
            print("Claude 로그인: %s, 만료 %s (빠르면 %s 부터 끊길 수 있음)%s" % ("있음" if ls.get("loggedIn") else "없음", ls.get("expiresAt") or "모름", str(ls.get("earliest") or "모름")[:10],
                                                " — 이미 끝남. 검증을 시작하지 못한다" if ls.get("expired") else ""))
        pf = conf.get("preflight") or {}
        print("사전 점검 명령이 있는 장비: %s" % (", ".join(sorted(pf)) or "없음"))
        print("이 스크립트 위치: %s" % os.path.abspath(__file__))
        return 0
    if not rows:
        return 0
    stamp = time.strftime("%H:%M")
    # 요청 순서대로 보되, 그 단계의 잠금이 비어 있는 첫 요청을 잡는다. 못 잡은 요청에는 기다리는 이유를 적는다.
    picked, hits, active = None, None, v1_active(base, t_v1)
    me = socket.gethostname()

    def same_job(act, job, slot, dev):
        """같은 일감의 검증1 을 다른 장비로 이미 잡은 잠금들(2026-12-29: 793 이 회사 PC 와 랙에서 같이 돌았다).
        두 대 검증(둘째 장비 요청)은 일부러 같이 도는 것이라 뺀다."""
        mate = str((job.get(EXTRA if slot == SLOT else SLOT) or {}).get("device") or "")
        return [c for _, c in act if c.get("job") == job.get("id") and c.get("step") == "verify1"
                and str(c.get("device") or "") not in ("", dev, mate)]

    def mine_v1(act):
        """잠금 가운데 이 PC 가 돌리는 검증1. 하네스가 잡은 것과 다른 PC 의 검증1 은 동시 실행 수에 넣지 않는다."""
        return [c for _, c in act if c.get("step") not in ("harness", "?") and c.get("host") in (None, me)]
    for _, job_path, job, slot in rows:
        step = req_of(job, slot)["step"]
        if step == "verify2":
            held = lock_held(locks[step], int(conf["timeoutMin"].get(step, 360)))
            if held:
                update_request(job_path, slot, waiting="다른 %s 이 도는 중: %s (%s 확인)" % (LABEL[step], held.get("job"), stamp))
                print("다른 %s 이 도는 중: %s" % (LABEL[step], job.get("id")))
                continue
            lock = locks[step]
        else:
            dev = str(req_of(job, slot).get("device") or "")
            grp = group_of(conf, dev)
            same = [cur for g, cur in active if g in ("*", grp)]
            if same and same[0].get("step") == "harness":
                update_request(job_path, slot, waiting="하네스 도는 중 (%s 시작, %s 확인). 하네스 회차가 끝나면 시작합니다."
                               % (str(same[0].get("startedAt") or same[0].get("at") or "?")[11:16], stamp))
                print("하네스가 잠금을 잡고 있음(%s): %s" % (grp, job.get("id")))
                continue
            if same and same[0].get("unreadable"):
                update_request(job_path, slot, waiting="잠금 파일을 읽지 못해 잠긴 것으로 봄. 다음 주기에 다시 확인 (%s 확인)" % stamp)
                print("잠금 파일을 읽지 못함(%s): %s" % (grp, job.get("id")))
                continue
            if same:
                update_request(job_path, slot, waiting="릴레이를 같이 쓰는 장비로 다른 검증1 이 도는 중: %s (%s 확인)" % (same[0].get("job"), stamp))
                print("같은 묶음(%s)의 검증1 이 도는 중: %s" % (grp, job.get("id")))
                continue
            dup = same_job(active, job, slot, dev)
            if dup:
                update_request(job_path, slot, waiting="이 일감의 검증1 이 다른 장비로 이미 도는 중: %s (%s). 그쪽이 끝나거나 멈춘 뒤 시작합니다. (%s 확인)"
                               % (dup[0].get("device"), dup[0].get("host") or "?", stamp))
                print("같은 일감이 다른 장비로 도는 중: %s -> %s" % (job.get("id"), dup[0].get("device")))
                continue
            if len(mine_v1(active)) >= max_v1:
                update_request(job_path, slot, waiting="검증1 이 이미 %d개 돌고 있음(동시 %d개까지) (%s 확인)" % (len(mine_v1(active)), max_v1, stamp))
                print("검증1 동시 실행 한도: " + str(job.get("id")))
                continue
            if hits is None:
                hits = busy_lines(conf.get("busyProcesses"))
            mine = busy_for(conf, hits, dev, bool(mine_v1(active)))
            if mine:
                update_request(job_path, slot, waiting="이 장비(또는 같은 묶음)로 하네스가 도는 중이라 기다림 (%s 확인)" % stamp)
                print("하네스가 도는 중: " + mine[0])
                continue
            lock = v1_lock_path(base, grp)
        picked = (job_path, job, step, slot)
        break
    if not picked:
        return 0
    job_path, job, step, slot = picked
    changed = pin_mismatch(base, conf)
    if changed:
        update_request(job_path, slot, state="멈춤", endedAt=now_iso(),
                       why="검토함 tools 의 파일이 랙 PC 에 확인해 둔 것과 다름: %s. 내용을 확인하고 랙 PC 설정의 pin 을 갱신해야 한다." % ", ".join(changed))
        print("pin 과 다른 파일: " + ", ".join(changed))
        return 1
    by = str((conf.get("by") or {}).get(step) or ("rack-A" if step == "verify1" else "rack-B"))
    cwd = str((conf.get("cwd") or {}).get(step) or "")
    if not os.path.isdir(cwd):
        update_request(job_path, slot, state="멈춤", why="랙 PC 설정에 %s 작업 폴더(cwd)가 없음: %s" % (LABEL[step], cwd), endedAt=now_iso())
        return 1

    # 로그인이 끝났으면 Claude 가 뜨자마자 죽는다. 잠금을 잡거나 작업 폴더를 만들기 전에 멈추고 이유를 우리말로 남긴다.
    bad_login = login_block(login_state(base, exe, force=True))
    if bad_login:
        update_request(job_path, slot, state="멈춤", endedAt=now_iso(), waiting="",
                       why="%s. 검증을 시작하지 않았고 장비는 건드리지 않았습니다. 그 PC 에서 claude auth login 으로 다시 로그인하거나, "
                           "claude setup-token 으로 받은 토큰을 사용자 환경변수 CLAUDE_CODE_OAUTH_TOKEN 에 넣은 뒤 다시 눌러 주세요." % bad_login)
        print("로그인 문제로 멈춤: %s — %s" % (job["id"], bad_login))
        return 1
    device = str(req_of(job, slot).get("device") or "")
    if not take_lock(lock, {"job": job["id"], "step": step, "device": device, "host": socket.gethostname(), "pid": os.getpid(),
                            "at": now_iso()}, int(conf["timeoutMin"].get(step, 360))):
        print("다른 실행이 방금 잠금을 잡음: " + os.path.basename(lock))
        return 0
    if step == "verify1":
        # 두 PC 가 같은 순간에 같은 일감을 서로 다른 장비로 잡았으면 늦게 잡은 쪽이 놓는다(같은 시각이면 PC 이름이 뒤인 쪽).
        try:
            my_at = str(load_json(lock).get("at") or "")[:19]      # 내가 방금 적은 시각으로 견준다(지금 시각으로 견주면 둘 다 놓는다)
        except (OSError, ValueError):
            my_at = now_iso()[:19]
        me_key = (my_at, socket.gethostname())
        dup = [c for c in same_job(v1_active(base, t_v1), job, slot, device)
               if (str(c.get("at") or "")[:19], str(c.get("host") or "")) < me_key]
        if dup:
            try:
                os.remove(lock)
            except OSError:
                pass
            update_request(job_path, slot, waiting="이 일감의 검증1 이 다른 장비로 이미 도는 중: %s (%s). 그쪽이 끝나거나 멈춘 뒤 시작합니다."
                           % (dup[0].get("device"), dup[0].get("host") or "?"))
            print("같은 일감을 다른 PC 가 먼저 잡아 잠금을 놓음: " + job["id"])
            return 0
    if step == "verify1" and len(mine_v1(v1_active(base, t_v1))) > max_v1:
        # 예약 작업이 겹쳐 돌면 둘이 같이 한도 아래로 보고 잡을 수 있다. 잡은 뒤 다시 세어 넘으면 놓는다.
        try:
            os.remove(lock)
        except OSError:
            pass
        print("동시 실행 한도를 넘어 잠금을 놓음: " + job["id"])
        return 0
    held = psu_hold(conf, device) if step == "verify1" else None
    if held:
        # XVD 실행기는 PSU 잠금을 만든 뒤 이쪽 검증1 잠금을 보고, 여기서는 검증1 잠금을 잡은 뒤 PSU 잠금을 본다(틈이 없게).
        try:
            os.remove(lock)
        except OSError:
            pass
        update_request(job_path, slot, waiting="같은 전원공급기를 쓰는 %s 의 TC 가 전압을 바꿔 둔 중이라 기다림 (%s 확인)"
                       % (held.get("dut"), datetime.now(KST).strftime("%H:%M")))
        print("PSU 전압이 바뀌어 있어 기다림: " + job["id"])
        return 0
    if step == "verify1":
        # 사전 점검(2026-12-23): 장비가 검증을 시작해도 되는 상태인지 먼저 본다. 안 되면 Claude 를 띄우지 않고 멈춘다.
        bad = preflight(conf, device)
        if bad:
            try:
                os.remove(lock)
            except OSError:
                pass
            update_request(job_path, slot, state="멈춤", endedAt=now_iso(), waiting="",
                           why="사전 점검에서 멈춤(검증은 시작하지 않음): %s. 장비 상태를 정리한 뒤 다시 눌러 주세요." % bad)
            print("사전 점검에서 멈춤: %s — %s" % (job["id"], bad))
            return 1
    try:
        folder = "qa_base_" + "".join(c for c in device if c.isalnum() or c == "_") if step == "verify1" and device else "qa_base"
        local = make_local(base, cwd, job, step, folder, device=device, before=bool(conf.get("beforeRun")))
        if slot == EXTRA:
            strip_for_extra(local, job["id"], device)
        # Claude 가 실제로 읽고 실행하는 것은 로컬 복사본이다. 복사한 뒤의 파일로 한 번 더 확인한다.
        changed = pin_mismatch(local, conf)
        if changed:
            raise ValueError("복사한 tools 파일이 확인해 둔 것과 다름: " + ", ".join(changed))
    except Exception as e:
        try:
            os.remove(lock)
        except OSError:
            pass
        update_request(job_path, slot, state="멈춤", why="로컬로 복사하지 못함: %s: %s" % (type(e).__name__, str(e)[:200]), endedAt=now_iso())
        return 1
    try:   # 지시문도 확인을 마친 로컬 복사본에서 읽는다
        with open(os.path.join(local, "tools", step + "_prompt.md"), encoding="utf-8-sig") as f:
            prompt = f.read()
    except OSError:
        try:
            os.remove(lock)
        except OSError:
            pass
        update_request(job_path, slot, state="멈춤", why="지시문 파일이 없음: tools\\%s_prompt.md" % step, endedAt=now_iso())
        return 1
    prompt += "\n\n===== 이번 실행 =====\n대상 작업: %s\n실행자 이름(by): %s\n검토함 폴더: %s\n" % (job["id"], by, local)
    if step == "verify1":
        prompt += "원본 검토함 폴더: %s (결과에 적는 근거 로그 경로의 기준일 뿐이다. 여기에 직접 쓰거나 여기서 읽지 않는다)\n" % base
    if device:
        prompt += ("대상 장비: %s (bench 의 duts.yaml 이름. 검증1 은 이 장비 하나로만 한다. 다른 장비는 건드리지 않는다. "
                   "결과의 fw 에는 이 장비에서 읽은 버전을, summary 첫머리에 장비 이름을 적는다)\n" % device)
    if step == "verify1":
        mates = sorted(d for d, g in (conf.get("groups") or {}).items() if g == group_of(conf, device) and d != device)
        prompt += ("릴레이를 같이 쓰는 장비: %s\n"
                   "동시에 다른 장비의 검증1 이 돌 수 있다. 다른 장비용으로 도는 하네스·FW 도구 프로세스, 그 로그 폴더와 spec 파일, "
                   "다른 qa_base_* 폴더는 건드리지 않는다. 프로세스는 이번 실행에서 직접 띄운 것만 끝낸다.\n" % (", ".join(mates) or "없음"))
    started = update_request(job_path, slot, state="시작함", startedAt=now_iso(), host=socket.gethostname(), waiting="")
    if slot == SLOT:   # 둘째 장비는 일감의 단계 값을 건드리지 않는다
        started.setdefault("steps", {})[step] = "진행 중"
        started[step] = {"by": by, "startedAt": now_iso()}
        write_json_atomic(job_path, started)
    log_dir = os.path.join(base, "log", "verify_trigger")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "%s_%s%s_%s.log" % (job["id"], step, "_" + device if slot == EXTRA else "", time.strftime("%Y%m%d-%H%M%S")))
    tail, code = "", None
    try:
        extra = conf.get("claudeArgs") or []
        if isinstance(extra, dict):
            extra = extra.get(step) or []
        import claude_auth
        p = subprocess.run([exe] + [str(a) for a in extra], input=prompt.encode("utf-8"),
                           capture_output=True, cwd=cwd, timeout=int(conf["timeoutMin"].get(step, 360)) * 60,
                           env=dict(claude_auth.env(), PYTHONIOENCODING="utf-8"),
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
    try:
        synced = (sync_back_extra(base, local, job_path, job["id"], device) if slot == EXTRA
                  else sync_back(base, local, job_path, job["id"], step))
        if synced and step == "verify1":
            sync_logs(base, local, job["id"])
    except Exception as e:
        synced = False
        tail = "결과를 검토함으로 되돌리지 못함 (%s). 로컬 복사본: %s" % (type(e).__name__, local)

    if slot == EXTRA:
        st = "끝남" if synced else "멈춤"
        update_request(job_path, slot, endedAt=now_iso(), exitCode=code, log=log_path, state=st,
                       why="" if synced else (login_hint(login_state(base, exe)) + (tail or "출력 없이 끝남")))
        print("검증1(둘째 장비 %s) %s -> %s" % (device, job["id"], st))
        return 0 if synced else 1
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
        req.update(state="멈춤", why=login_hint(login_state(base, exe)) + (tail or "출력 없이 끝남"))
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
        # 회귀 후보: 통과·동의한 TC 의 기대값을 판정형으로 바꿔 통과 로그로 검산한다(Claude 한 번, 도구 없음).
        # 회귀 시트에는 넣지 않는다. 실패해도 검증 결과는 그대로다.
        try:
            import regress_candidates
            made, msg = regress_candidates.make(base, job["id"])
            print("회귀 후보 %s: %s" % ("만듦" if made else "건너뜀", msg))
        except Exception as e:
            print("회귀 후보를 만들지 못함 (%s: %s)" % (type(e).__name__, e))
    return 0 if req["state"] == "끝남" else 1


if __name__ == "__main__":
    sys.exit(main())
