# -*- coding: utf-8 -*-
"""QA 검토함 로컬 서버.

회사 PC에서만 띄운다. 127.0.0.1 에만 열리므로 다른 PC에서는 접속할 수 없다.
Jira 에는 아무것도 쓰지 않는다. 승인 표시까지만 하고, 게시는 별도 게시 스크립트가 한다.

실행:
    python review_server.py
    python review_server.py --base "\\\\fs2\\TEAM_ds1\\FW팀\\박상진\\검토함" --port 8790
    python review_server.py --no-toast        (윈도우 알림 끄기)

브라우저에서 http://127.0.0.1:8790/ (검토함), http://127.0.0.1:8790/office (사무실) 을 연다.
파이썬 표준 라이브러리만 쓴다. 추가 설치가 필요 없다.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DEFAULT_BASE = r"\\fs2\TEAM_ds1\FW팀\박상진\검토함"
DEFAULT_PORT = 8790
KST = timezone(timedelta(hours=9))
OPEN_STATES = ("검토 대기", "보류", "게시 실패")
HERE = os.path.dirname(os.path.abspath(__file__))

BASE = DEFAULT_BASE
WRITE_LOCK = threading.Lock()

# ---------------------------------------------------------------- 마스킹 재검사
MASKED = re.compile(r"^(\*{3,}|<가림>|<masked>|\[가림\]|x{4,})", re.I)
SECRET_RULES = [
    ("비밀번호·키 값",
     re.compile(r"(pass(?:word|wd)?|pwd|secret|token|api[_-]?key|psk|NET_WIFI_PASSWORD\w*)"
                r"\s*[\"']?\s*[:=]\s*[\"']?([^\s\"',;]+)", re.I), 2),
    ("Bearer 토큰", re.compile(r"Bearer\s+([A-Za-z0-9._\-]{20,})"), 1),
    ("Atlassian 토큰", re.compile(r"(ATATT[A-Za-z0-9_\-=]{20,})"), 1),
    ("GitLab 토큰", re.compile(r"(glpat-[A-Za-z0-9_\-]{16,})"), 1),
]


def scan_secrets(text):
    """값이 가려지지 않은 인증 정보로 보이는 줄을 찾는다."""
    hits = []
    for idx, line in enumerate(text.splitlines(), 1):
        for name, rx, group in SECRET_RULES:
            m = rx.search(line)
            if m and not MASKED.match(m.group(group)):
                hits.append({"line": idx, "rule": name, "text": line.strip()[:120]})
    return hits


# ---------------------------------------------------------------- 파일
def now_iso():
    return datetime.now(KST).replace(microsecond=0).isoformat()


def drafts_dir():
    return os.path.join(BASE, "drafts")


def archive_dir():
    return os.path.join(BASE, "archive")


def box_dir(box):
    """box 는 'drafts'(검토 중) 또는 'archive'(보관) 둘뿐이다."""
    return archive_dir() if box == "archive" else drafts_dir()


def draft_path(name, box="drafts"):
    """폴더 이름만 받는다. 경로 조각이 섞이면 거부한다."""
    if (not name or name in (".", "..") or "/" in name or "\\" in name
            or ":" in name or "\x00" in name):
        raise ValueError("잘못된 초안 이름")
    p = os.path.join(box_dir(box), name)
    if not os.path.isdir(p):
        raise FileNotFoundError("초안 폴더가 없습니다: " + name)
    return p


def read_text(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read()
    except FileNotFoundError:
        if default is None:
            raise
        return default


def write_atomic(path, text):
    """임시 파일에 쓴 뒤 이름을 바꿔, 반쯤 쓰인 파일이 읽히지 않게 한다."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_meta(path):
    return json.loads(read_text(os.path.join(path, "meta.json")))


def write_meta(path, meta):
    write_atomic(os.path.join(path, "meta.json"),
                 json.dumps(meta, ensure_ascii=False, indent=2) + "\n")


def items_of(value):
    if not value:
        return []
    if isinstance(value, list):
        return [str(x) for x in value]
    if isinstance(value, dict) and isinstance(value.get("items"), list):
        return [str(x) for x in value["items"]]
    return []


def audit(action, name, detail=""):
    """누가 언제 무엇을 눌렀는지 log 폴더에 남긴다."""
    try:
        d = os.path.join(BASE, "log")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "review_server.log"), "a", encoding="utf-8") as f:
            f.write("%s\t%s\t%s\t%s\n" % (now_iso(), action, name, detail))
    except OSError:
        pass


def list_drafts(box="drafts"):
    out = []
    root = box_dir(box)
    if box == "archive" and not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if not os.path.isdir(p):
            continue
        item = {"dir": name, "meta": None, "error": None}
        try:
            item["meta"] = read_meta(p)
        except Exception as e:  # 깨진 meta.json 도 목록에는 보여준다
            item["error"] = "%s: %s" % (type(e).__name__, e)
        out.append(item)
    if box == "archive":  # 보관함은 최근에 넣은 것부터
        out.sort(key=lambda d: (d["meta"] or {}).get("archivedAt") or (d["meta"] or {}).get("createdAt") or "", reverse=True)
    else:
        out.sort(key=lambda d: (d["meta"] or {}).get("createdAt") or "")
    return out


def count_archived():
    try:
        return sum(1 for n in os.listdir(archive_dir()) if os.path.isdir(os.path.join(archive_dir(), n)))
    except OSError:
        return 0


# ---------------------------------------------------------------- 에이전트 상태 (사무실 화면)
STALE_MINUTES = 10
STATE_RANK = {"확인 필요": 3, "승인 대기": 2, "작업 중": 1, "대기": 0}


def minutes_since(iso):
    try:
        t = datetime.fromisoformat(str(iso))
        if t.tzinfo is None:
            t = t.replace(tzinfo=KST)
        return (datetime.now(KST) - t).total_seconds() / 60.0
    except (TypeError, ValueError):
        return None


def load_status():
    """status\\company.json, rack.json 을 합친다. 파일이 없으면 그 PC는 '연결 안 됨'이다."""
    out = {"ok": True, "now": now_iso(), "pcs": {}, "agents": {}}
    try:
        _sweep_kick()
        _close_auto_kick()
    except Exception:
        pass
    for pc in ("company", "rack"):
        info = {"present": False, "heartbeatAt": None, "ageMinutes": None, "stale": True, "error": None}
        try:
            data = json.loads(read_text(os.path.join(BASE, "status", pc + ".json")))
            info["present"] = True
            info["heartbeatAt"] = data.get("heartbeatAt")
            age = minutes_since(info["heartbeatAt"])
            info["ageMinutes"] = None if age is None else round(age, 1)
            info["stale"] = age is None or age > STALE_MINUTES
            if not info["stale"]:
                for a in data.get("agents") or []:
                    if not isinstance(a, dict) or not a.get("id"):
                        continue
                    state = a.get("state") if a.get("state") in STATE_RANK else "대기"
                    new = {"state": state, "doing": str(a.get("doing") or "")[:200],
                           "updatedAt": a.get("updatedAt"), "done": a.get("done"),
                           "unit": a.get("unit"), "pc": pc}
                    if a.get("last"):  # 하네스의 마지막 실행 결과 (수집기 --results)
                        new["last"] = str(a["last"])[:300]
                        new["lastLines"] = [str(x)[:200] for x in (a.get("lastLines") or [])[:8]]
                    old = out["agents"].get(str(a["id"]))
                    if old is None or STATE_RANK[state] > STATE_RANK[old["state"]]:
                        out["agents"][str(a["id"])] = new
        except FileNotFoundError:
            pass
        except Exception as e:
            info["error"] = "%s: %s" % (type(e).__name__, e)
        out["pcs"][pc] = info
    load_external(out)
    load_local_checks(out)
    load_signals(out)
    load_jira(out)
    load_pipeline(out)
    # 증빙·게시 아바타는 검토함에서 바로 알 수 있다.
    try:
        waiting = [d["meta"].get("issueKey") or d["dir"] for d in list_drafts()
                   if d["meta"] and d["meta"].get("state") == "검토 대기"]
        out["waiting"] = len(waiting)
        out["agents"]["proof"] = {
            "state": "승인 대기" if waiting else "대기",
            "doing": ("초안 %d건 승인 대기: %s" % (len(waiting), ", ".join(waiting[:3]))) if waiting else "검토 대기 초안 없음",
            "updatedAt": now_iso(), "done": None, "unit": None, "pc": "company"}
    except Exception:
        pass
    return out


PIPE_STAGES = ("리뷰 대기", "리뷰 중", "장비 시험 대기", "초안 검토 대기", "게시 대기", "확인 필요", "끝남")


def _job_stage(job):
    """작업 파일 하나가 지금 어느 단계에서 기다리는지. 초안이 있으면 초안의 실제 상태를 따른다."""
    steps = job.get("steps") or {}
    if job.get("state") == "확인 필요" or steps.get("review") == "실패":
        return "확인 필요"
    if steps.get("review") == "진행 중":
        return "리뷰 중"
    if steps.get("review") == "대기":
        return "리뷰 대기"
    if job.get("draftDir"):
        try:
            st = read_meta(draft_path(job["draftDir"])).get("state")
        except Exception:
            return "끝남"  # 초안이 보관함으로 옮겨졌다
        return {"검토 대기": "초안 검토 대기", "보류": "초안 검토 대기", "승인": "게시 대기"}.get(st, "끝남")
    if job.get("state") == "장비 시험 대기":
        return "장비 시험 대기"
    return "끝남"


REQ_LABEL = {"verify1": "검증1", "verify2": "검증2"}


def _verify_devices(job):
    """이 작업을 회사 PC 에서 검증할 때 고를 수 있는 장비. bench_map.json 의 verify_devices 에서 온다."""
    try:
        m = json.loads(read_text(os.path.join(HERE, "bench_map.json"))).get("verify_devices") or {}
    except Exception:
        return []
    # 브랜치마다 장비가 정해진 설정은 "<설정>@<브랜치>" 로 적는다(XVD-302: XT 브랜치는 XT 장비, VZ 브랜치는 VZ 장비).
    by_branch = m.get("%s@%s" % (job.get("config") or "", job.get("branch") or ""))
    if by_branch is not None:
        return [str(x) for x in by_branch]
    return [str(x) for x in (m.get(str(job.get("config") or "")) or [])]


def device_pick(job, devices):
    """검증1 장비 추천. 제품을 고르는 규칙은 _device_pick_base 에 있고, 여기서는 같은 제품의 랙 장비(rack_<이름>)가
    목록에 있고 지금 쓸 수 있으면 그쪽을 먼저 추천한다(2026-12-24). 랙이 안 되면 회사 PC 장비로 추천한다."""
    bases = [d for d in devices if not d.startswith("rack_")]
    pk = _device_pick_base(job, bases if len(bases) >= 2 else devices)
    if not pk or len(bases) == len(devices):
        return pk
    used, missed, busy = [], [], []
    try:
        in_harness = set(h["device"] for h in harness_locks())
    except Exception:
        in_harness = set()

    def site(d):
        r = "rack_" + d
        if r not in devices:
            return d
        if _device_blocked(r):
            missed.append(r)
            return d
        # 랙 장비가 정기 하네스 회차 중이면 회차가 끝날 때까지(최대 2시간 반) 기다린다. 회사 PC 장비가 되면 그쪽을 추천한다(사용자 2026-12-24).
        if r in in_harness and not _device_blocked(d):
            busy.append(r)
            return d
        used.append(r)
        return r
    out = dict(pk, device=site(pk["device"]), others=[site(d) for d in pk.get("others") or []])
    if pk.get("also"):
        out["also"] = site(pk["also"])
    if used:
        out["why"] += ". 랙 장비 먼저"
    if missed:
        out["why"] += ". %s 는 지금 안 돼서 회사 PC 장비로" % ", ".join(sorted(set(missed)))
    if busy:
        out["why"] += ". %s 는 하네스 도는 중이라 회사 PC 장비로(랙 버튼을 누르면 회차가 끝난 뒤 시작)" % ", ".join(sorted(set(busy)))
    return out


def _device_pick_base(job, devices):
    """검증1 장비 추천(제품 고르기). 고를 장비가 둘 이상인 설정(bench_map.json 의 verify_pick 에 있는 것)에서만 쓴다.

    규칙: 바뀐 파일 경로나 커밋 제목(절반 이상)이 한 제품만 가리키면 그 제품, 아니면(공통 코드) 대표 제품.
    여러 제품을 가리키면 대표 제품(그 안에 없으면 첫 제품)으로 하고 나머지는 직접 시험 몫으로 알린다.
    추천일 뿐이고 막지는 않는다. 돌려주는 값: {device, why, others} 또는 None.
    """
    if len(devices) < 2:
        return None
    try:
        rule = (json.loads(read_text(os.path.join(HERE, "bench_map.json"))).get("verify_pick") or {}).get(str(job.get("config") or ""))
    except Exception:
        rule = None
    if not isinstance(rule, dict):
        return None
    titles = [str(c.get("title") or "") for c in (job.get("commits") or []) if isinstance(c, dict)]
    files = [str(f) for f in ((job.get("inputs") or {}).get("files") or [])]
    # 일감 번호(CRX3212-705)는 모든 커밋 제목에 들어 있어서 제품 이름으로 세지 않는다.
    titles = [re.sub(r"\b[A-Z][A-Z0-9]+-\d+\b", " ", t).strip() for t in titles]
    hit = {}
    for dv in devices:
        for kw in (rule.get("names") or {}).get(dv) or [dv]:
            pat = re.compile(r"(?<![a-z0-9])%s(?![a-z])" % re.escape(str(kw).lower()))
            in_files = [f for f in files if pat.search(f.lower())]
            in_titles = [t for t in titles if pat.search(t.lower())]
            # 커밋 여러 개 중 하나가 지나가며 언급한 것은 세지 않는다: 제목은 절반 이상이 가리켜야 한다.
            if in_files:
                hit.setdefault(dv, in_files[0][:60])
            elif in_titles and len(in_titles) * 2 >= len(titles):
                hit.setdefault(dv, in_titles[0][:60])
    named = [d for d in devices if d in hit]
    default = rule.get("default") if rule.get("default") in devices else devices[0]
    if len(named) == 1:
        return {"device": named[0], "others": [], "why": "바뀐 파일이나 커밋 제목이 이 제품만 가리킴 (%s)" % hit[named[0]]}
    if not named or len(named) == len(devices):
        # 공통 변경: pair 가 있으면 대표 제품과 기능이 다른 제품 두 대로 검증한다(2026-12-24).
        also = [d for d in (rule.get("pair") or []) if d in devices and d != default][:1]
        if also:
            return {"device": default, "others": [], "also": also[0],
                    "why": "제품 공통 변경. %s 와, 기능이 다른 %s 두 대로 검증" % (default, also[0])}
        return {"device": default, "others": [], "why": "제품 공통 변경. 대표 제품으로 검증"}
    pick = default if default in named else named[0]
    others = [d for d in named if d != pick]
    return {"device": pick, "others": others, "why": "%s 전용 변경이 섞임. 한 대만 자동 검증하고 %s 는 직접 시험으로" % (", ".join(named), ", ".join(others))}


def _can_start(job):
    """현황판에서 지금 시작 버튼을 눌러도 되는 검증 단계. 없으면 None."""
    steps = job.get("steps") or {}
    if (job.get("verifyRequest") or {}).get("state") in ("요청됨", "시작함"):
        return None
    if steps.get("tc") != "완료" or steps.get("verify1") == "검증 제외":
        return None
    if steps.get("verify1") in (None, "대기"):
        return "verify1"
    if steps.get("verify1") == "완료" and steps.get("verify2") in (None, "대기"):
        return "verify2"
    return None


def _verify1_scope(job_id):
    """검증1 대상 TC 수. 읽지 못하면 None."""
    try:
        import verify_report
        work = os.path.join(BASE, "work", job_id)
        direct = verify_report.direct_numbers(work)
        return len([n for n in verify_report.tc_numbers(work) if n not in direct])
    except Exception:
        return None


_FW_SEEN = {}


def _firmware_ready(job):
    """검증1 에서 올릴 빌드 이미지가 있는지. 있으면 True, 없으면 False, 확인하지 못하면 None(막지 않는다).

    무인 실행이 보는 것과 같은 함수(verify_report.find_firmware)로 본다. 폴더를 매번 읽지 않게 60초 동안 기억한다.
    """
    key = "%s|%s" % (job.get("id"), job.get("sha"))
    c = _FW_SEEN.get(key)
    if c and time.time() - c[0] < 60:
        return c[1]
    try:
        import verify_report
        ready = bool(verify_report.find_firmware(job, BASE))
    except Exception:
        ready = None
    _FW_SEEN[key] = (time.time(), ready)
    return ready


_FW_ALT = {}
RE_XVD_DIR = re.compile(r"^(\d{8}_\d{6})_(VZ_)?([0-9a-f]{6})_\d{6}_p\d+$")


def _xvd_alt_find(job, key):
    """뒤에서 돈다. 이 커밋을 포함하는 같은 브랜치의 가장 최근 태그 빌드를 찾아 _FW_ALT 에 적는다. GitLab 은 읽기만."""
    found = None
    try:
        import verify_report
        project, branch, sha = str(job.get("project") or ""), str(job.get("branch") or ""), str(job.get("sha") or "")
        if not (RE_REF.match(project) and RE_REF.match(branch) and re.match(r"^[0-9a-f]{40}$", sha)):
            return
        vz, seen, cands = "vz" in branch.lower(), set(), []
        for d in sorted(os.listdir(verify_report.XVD_ARTIFACTS), reverse=True):      # 이름이 시각으로 시작한다 = 최근 것부터
            m = RE_XVD_DIR.match(d)
            if not m or bool(m.group(2)) != vz or m.group(3) == sha[:6] or m.group(3) in seen:
                continue
            seen.add(m.group(3))
            cands.append((m.group(3), m.group(1)))
        for sha6, built in cands[:5]:
            # 1) 이 커밋과 후보의 공통 조상이 이 커밋 = 후보가 이 커밋을 포함한다  2) 후보와 브랜치의 공통 조상이 후보 = 후보가 그 브랜치에 있다
            cmd = (". '%s'; $i = ConvertTo-GitLabProjectId '%s'; "
                   "$a = (Invoke-GitLabApi -Path ('/projects/' + $i + '/repository/merge_base?refs[]=%s&refs[]=%s')).id; "
                   "$b = (Invoke-GitLabApi -Path ('/projects/' + $i + '/repository/merge_base?refs[]=%s&refs[]=%s')).id; "
                   "\"$a $b\"" % (GITLAB_PS1, project, sha, sha6, sha6, branch))
            r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60,
                               creationflags=0x08000000)
            parts = ((r.stdout or "").strip().split("\n") or [""])[-1].split()
            if len(parts) == 2 and parts[0] == sha and re.match(r"^[0-9a-f]{40}$", parts[1]) and parts[1].startswith(sha6):
                found = {"sha": parts[1], "sha6": sha6, "built": built}
                break
    except Exception:
        found = None
    finally:
        _FW_ALT[key] = {"at": time.time(), "res": found, "busy": False}


def _xvd_alt_build(job):
    """이 커밋의 빌드가 없는 XVD-302 일감에 대신 쓸 뒤 빌드. {"sha", "sha6", "built"} 또는 None(없거나 아직 확인 중).
    10분마다 뒤에서 다시 찾고, 지금 가진 값을 바로 돌려준다."""
    if not any(str(x).startswith("XVD-302") for x in job.get("products") or []):
        return None
    key = "%s|%s" % (job.get("id"), job.get("sha"))
    c = _FW_ALT.get(key) or {"at": 0, "res": None, "busy": False}
    if not c["busy"] and time.time() - c["at"] > 600:
        c = dict(c, busy=True)
        _FW_ALT[key] = c
        threading.Thread(target=_xvd_alt_find, args=(job, key), daemon=True).start()
    return c["res"]


_DEV_SEEN = {"at": 0, "adb": None, "coterm": None}
_CT_SEEN = {}      # CoTerm 주소 -> {"at", "consoles"({포트: 항목} 또는 None), "pdu"({채널: 켜짐} 또는 None)}
_RX_SEEN = {}      # (주소, 포트) -> {"rx", "changed"(수신량이 마지막으로 늘어난 시각), "n"(본 횟수)}
CONSOLE_QUIET_S = 180


def _coterm_call(url, name):
    import urllib.request
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {}}}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=3) as r:
        data = json.loads(r.read().decode("utf-8"))
    return "".join(str(x.get("text", "")) for x in ((data.get("result") or {}).get("content") or []) if isinstance(x, dict))


def _coterm_state(url):
    """CoTerm 에서 콘솔 목록(console_list)과 릴레이 상태(power_status)를 읽기만 한다. 30초 동안 기억한다."""
    c = _CT_SEEN.get(url)
    if c and time.time() - c["at"] < 30:
        return c
    c = {"at": time.time(), "consoles": None, "pdu": None}
    try:
        c["consoles"] = dict((str(x.get("port", "")).upper(), x) for x in json.loads(_coterm_call(url, "console_list") or "[]"))
        for port, x in c["consoles"].items():
            h = _RX_SEEN.setdefault((url, port), {"rx": None, "changed": time.time(), "n": 0})
            if x.get("rx_bytes") != h["rx"]:
                h.update(rx=x.get("rx_bytes"), changed=time.time())
            h["n"] += 1
    except Exception:
        c["consoles"] = None
    try:
        st = json.loads(_coterm_call(url.rstrip("/") + "/PDU", "power_status"))
        c["pdu"] = dict((int(x["n"]), bool(x.get("on"))) for x in st.get("ch") or []) if st.get("open", True) else None
    except Exception:
        c["pdu"] = None
    _CT_SEEN[url] = c
    return c


def _console_blocked(chk):
    """콘솔로 붙는 장비(CRX 계열·XVM508·IX3000)의 연결 상태. 장비에는 아무것도 보내지 않는다."""
    url, port = str(chk.get("coterm") or ""), str(chk.get("console") or "").upper()
    st = _coterm_state(url)
    if st["consoles"] is None:
        return ["CoTerm 이 응답하지 않음(%s)" % url.split("//")[-1].split("/")[0]]
    why, con = [], st["consoles"].get(port)
    if con is None:
        why.append("%s 콘솔이 CoTerm 에 열려 있지 않음" % port)
    elif not con.get("connected"):
        why.append("%s 콘솔이 CoTerm 에서 연결 끊김" % port)
    else:
        h = _RX_SEEN.get((url, port)) or {}
        if h.get("n", 0) >= 2 and time.time() - h.get("changed", time.time()) > CONSOLE_QUIET_S:
            why.append("%s 콘솔에 %d분째 출력이 없음(장비가 꺼졌거나 멈췄을 수 있음)" % (port, (time.time() - h["changed"]) // 60))
    if st["pdu"] is not None:
        for label in ("vcc", "acc"):
            ch = chk.get(label)
            if ch and st["pdu"].get(int(ch)) is False:
                why.append("%s 릴레이(CH%s)가 꺼져 있음" % (label.upper(), ch))
    return why
ADB_EXE = r"C:\adb\adb.exe"
V2_NONE_MSG = "검증1 에서 판정된 TC 가 없습니다(전부 미실행). 검증2 가 다시 볼 것이 없습니다. 검증1 을 다시 돌려야 합니다."


_RUNNERS = {"at": 0, "rows": [], "locks": set()}
RUNNER_DEAD_S = 600


def _runner_blocked(device):
    """이 장비를 집는 검증 실행기가 돌고 있지 않으면 그 이유. 실행기는 돌 때마다 status\\verify_trigger_alive_<PC>.json 을 적는다.
    10분 넘게 안 적혔고 그 PC 가 잡은 검증 잠금도 없으면 꺼진 것으로 본다. 한 번도 안 적힌 장비는 랙 장비(rack_)만 막는다."""
    import glob as _glob
    c = _RUNNERS
    if time.time() - c["at"] > 30:
        rows, locks = [], set()
        for path in _glob.glob(os.path.join(BASE, "status", "verify_trigger_alive_*.json")):
            try:
                rows.append(json.loads(read_text(path)))
            except Exception:
                pass
        for path in _glob.glob(os.path.join(BASE, "status", "verify_trigger_*.lock")):
            try:
                cur = json.loads(read_text(path))
                if cur.get("step") != "harness":          # 하네스가 잡은 잠금은 실행기가 살아 있다는 뜻이 아니다
                    locks.add(str(cur.get("host") or ""))
            except Exception:
                pass
        c.update(at=time.time(), rows=rows, locks=locks)
    mine = [r for r in c["rows"] if device in (r.get("devices") or [])]
    if not mine:
        return "랙 PC 실행기가 이 장비를 아직 집지 않음(예약 작업이 꺼져 있거나 그 PC 설정에 이 장비가 없음)" if device.startswith("rack_") else ""
    last = max(mine, key=lambda r: str(r.get("at") or ""))
    try:
        age = (datetime.now(KST) - datetime.fromisoformat(str(last.get("at")))).total_seconds()
    except (ValueError, TypeError):
        return ""
    if age > RUNNER_DEAD_S and str(last.get("host") or "") not in c["locks"]:
        return "%s 의 검증 실행기가 꺼져 있음(마지막으로 돈 때 %s)" % (last.get("host"), str(last.get("at"))[5:16].replace("T", " "))
    return ""


def _device_blocked(device):
    run = _runner_blocked(device)
    rest = _device_blocked_conn(device)
    return ", ".join(x for x in (run, rest) if x)


def _device_blocked_conn(device):
    """검증1 을 이 장비로 지금 시작하면 바로 멈출 이유. 없거나 확인하지 못하면 ''.

    bench_map.json 의 verify_checks 에 적힌 장비만 본다: adb(시리얼이 adb devices 에 device 로 보여야 함),
    coterm(릴레이를 쥔 CoTerm 의 로컬 주소가 응답해야 함). 30초 동안 기억한다.
    console 이 적힌 장비(콘솔로 붙는 장비)는 CoTerm 의 콘솔 목록과 릴레이 상태로 본다(_console_blocked).
    """
    try:
        chk = (json.loads(read_text(os.path.join(HERE, "bench_map.json"))).get("verify_checks") or {}).get(device)
    except Exception:
        return ""
    if not isinstance(chk, dict):
        return ""
    if chk.get("console"):
        try:
            return ", ".join(_console_blocked(chk))
        except Exception:
            return ""
    c = _DEV_SEEN
    if time.time() - c["at"] > 30:
        try:
            r = subprocess.run([ADB_EXE, "devices"], capture_output=True, text=True, timeout=15, creationflags=0x08000000)
            c["adb"] = set(ln.split()[0] for ln in r.stdout.splitlines()[1:] if ln.strip().endswith("device")) if r.returncode == 0 else None
        except Exception:
            c["adb"] = None
        try:
            import urllib.request
            urllib.request.urlopen("http://127.0.0.1:8767/", timeout=3).close()
            c["coterm"] = True
        except Exception as e:
            c["coterm"] = True if hasattr(e, "code") else False      # HTTP 오류 응답도 떠 있는 것이다
        c["at"] = time.time()
    why = []
    if chk.get("coterm") and c["coterm"] is False:
        why.append("CoTerm 이 꺼져 있음")
    if chk.get("adb") and c["adb"] is not None and str(chk["adb"]) not in c["adb"]:
        why.append("adb 에 안 보임(%s)" % chk["adb"])
    return ", ".join(why)


def _verify2_empty(job):
    """검증1 은 끝났는데 판정된 TC(통과·실패·확인 필요)가 하나도 없으면 True."""
    counts = (job.get("verify1") or {}).get("counts")
    if not isinstance(counts, dict) or not counts:
        return False
    return not any(counts.get(k) for k in ("통과", "실패", "확인 필요"))


FW_WAIT_MSG = "커밋 %s 빌드 이미지가 아직 없습니다. 태그 빌드가 끝나 이미지가 생기면 시작 버튼이 나옵니다."


# ---- 빌드 시작 버튼: 태그 빌드가 없는 커밋에 대해 사용자의 "FOTA 준비" 스크립트를 그대로 돌린다.
# 그 스크립트는 브랜치 최신 커밋에 GitLab 태그를 만들고, CI 빌드를 기다려 fw.smartets.com 에 올린다(장비에는 안 올린다).
BUILD_SCRIPT = os.path.join(os.path.expanduser("~"), ".claude", "skills", "fota-portal", "scripts", "push-fw-unattended.ps1")
GITLAB_PS1 = os.path.join(os.path.expanduser("~"), ".claude", "skills", "gitlab-smartets", "scripts", "gitlab.ps1")
BUILD_DIR = os.path.join(os.path.expanduser("~"), ".qa-verify")
RE_REF = re.compile(r"^[A-Za-z0-9._/-]+$")


def _build_product(job):
    """이 작업의 브랜치를 빌드할 때 스크립트에 넘길 제품 이름(bench_map.json 의 build_products). 없으면 ''."""
    try:
        m = json.loads(read_text(os.path.join(HERE, "bench_map.json"))).get("build_products") or {}
    except Exception:
        return ""
    return str(m.get(str(job.get("branch") or "")) or "")


def _build_state_path(branch):
    return os.path.join(BUILD_DIR, "build_%s.json" % re.sub(r"[^A-Za-z0-9._-]", "_", branch))


def _pid_alive(pid):
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))     # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259                                # STILL_ACTIVE
    except Exception:
        return False


def _build_state(branch):
    """이 브랜치의 마지막 빌드 요청. 없으면 None. running 을 붙여 돌려준다."""
    try:
        st = json.loads(read_text(_build_state_path(branch)))
    except Exception:
        return None
    st["running"] = st.get("exit") is None and _pid_alive(st.get("pid") or 0)
    return st


def _branch_head(project, branch):
    """GitLab 에서 브랜치 최신 커밋 sha 를 읽는다(읽기만). 못 읽으면 ''."""
    if not (RE_REF.match(project) and RE_REF.match(branch)):
        return ""
    cmd = (". '%s'; (Invoke-GitLabApi -Path ('/projects/' + (ConvertTo-GitLabProjectId '%s') + "
           "'/repository/branches/%s')).commit.id" % (GITLAB_PS1, project, branch))
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60,
                           creationflags=0x08000000)
    except Exception:
        return ""
    out = (r.stdout or "").strip().split("\n")[-1].strip()
    return out if re.match(r"^[0-9a-f]{40}$", out) else ""


def act_build_request(body):
    """현황판의 빌드 시작 버튼."""
    jid = str(body.get("job") or "")
    if not re.match(r"^[A-Za-z0-9._-]+$", jid):
        raise ValueError("작업 id 형식이 아닙니다")
    job = json.loads(read_text(os.path.join(BASE, "queue", jid + ".json")))
    branch, sha = str(job.get("branch") or ""), str(job.get("sha") or "")
    product = _build_product(job)
    if not product:
        raise Refused("이 브랜치는 빌드 시작 대상이 아닙니다(bench_map.json 의 build_products 에 없음).")
    if _firmware_ready(job) is not False:
        raise Refused("이미 빌드 이미지가 있거나, 이미지 폴더를 확인하지 못했습니다.")
    st = _build_state(branch)
    if st and st.get("running"):
        raise Refused("%s 빌드가 이미 돌고 있습니다(%s 시작)." % (branch, str(st.get("at") or "")[11:16]))
    if not os.path.isfile(BUILD_SCRIPT):
        raise Refused("빌드 스크립트가 없습니다: %s" % BUILD_SCRIPT)
    head = _branch_head(str(job.get("project") or ""), branch)
    if not head:
        raise Refused("GitLab 에서 %s 의 최신 커밋을 읽지 못해 시작하지 않았습니다." % branch)
    if head != sha:
        raise Refused("%s 의 최신 커밋은 %s 인데 이 일감은 %s 입니다. 빌드 스크립트는 최신 커밋만 빌드하므로 "
                      "이 일감용 이미지는 생기지 않습니다. 시작하지 않았습니다." % (branch, head[:8], sha[:8]))
    os.makedirs(BUILD_DIR, exist_ok=True)
    log = os.path.join(BUILD_DIR, "build_%s_%s.log" % (re.sub(r"[^A-Za-z0-9._-]", "_", branch),
                                                       datetime.now().strftime("%Y%m%d-%H%M%S")))
    fh = open(log, "wb")
    proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", BUILD_SCRIPT,
                             "-Branch", branch, "-Product", product],
                            stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=0x08000000 | 0x00000200)          # 창 없음, 서버가 내려가도 계속 돈다
    state = {"branch": branch, "product": product, "sha": sha, "job": jid, "pid": proc.pid, "at": now_iso(),
             "log": log, "exit": None}
    path = _build_state_path(branch)
    write_atomic(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    def wait():
        code = proc.wait()
        fh.close()
        try:
            cur = json.loads(read_text(path))
            if cur.get("pid") == proc.pid:
                cur.update(exit=code, endedAt=now_iso())
                write_atomic(path, json.dumps(cur, ensure_ascii=False, indent=2) + "\n")
        except Exception:
            pass
        _FW_SEEN.clear()
    threading.Thread(target=wait, daemon=True).start()
    return {"ok": True, "message": "%s (%s) 빌드를 시작했습니다. 보통 30~40분 걸립니다. 이미지가 생기면 검증1 시작 버튼이 나옵니다." % (
        branch, product)}


def act_verify_request(body):
    """현황판의 시작 버튼. 작업 파일에 요청만 적는다. 실제 시작은 랙 PC 의 verify_trigger.py 가 한다."""
    jid, step = str(body.get("job") or ""), str(body.get("step") or "")
    if not re.match(r"^[A-Za-z0-9._-]+$", jid):
        raise ValueError("작업 id 형식이 아닙니다")
    path = os.path.join(BASE, "queue", jid + ".json")
    job = json.loads(read_text(path))
    req = job.get("verifyRequest") or {}
    if body.get("extra"):
        return _verify_extra(path, job, body)
    if body.get("cancel"):
        if req.get("state") != "요청됨":
            raise Refused("취소할 수 있는 요청이 없습니다. 랙에서 이미 시작했으면 여기서 멈출 수 없습니다.")
        job["verifyRequest"] = dict(req, state="취소됨", endedAt=now_iso())
        write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
        return {"ok": True, "message": "요청을 취소했습니다."}
    if step not in REQ_LABEL:
        raise ValueError("단계가 올바르지 않습니다")
    devices = _verify_devices(job)
    if not devices:
        raise Refused("이 제품은 회사 PC 검증 대상이 아닙니다.")
    device = str(body.get("device") or "")
    if step == "verify1":
        if device not in devices:
            raise Refused("검증1 장비를 골라야 합니다: %s" % ", ".join(devices))
    else:
        device = str((job.get("verify1") or {}).get("device") or (job.get("verifyRequest") or {}).get("device") or "")
    if _can_start(job) != step:
        raise Refused("지금은 %s 을 시작할 수 없는 상태입니다." % REQ_LABEL[step])
    if step == "verify1":
        held = _job_lock(jid)
        if held:
            # 실행기는 잠금을 잡고 1~2분 뒤에야 "시작함"으로 적는다. 그 사이에 다른 장비로 다시 누르면 두 PC 가 같이 돈다(2026-12-29 793).
            raise Refused("이 일감의 검증1 을 %s 가 %s 장비로 이미 가져갔습니다(%s). 끝나거나 멈춘 뒤 다시 눌러 주세요."
                          % (held.get("host") or "실행기", held.get("device") or "?", str(held.get("at") or "")[11:16]))
    if step == "verify1" and _verify1_scope(jid) == 0:
        raise Refused("검증1 대상 TC 가 0건입니다. 랙에서 돌릴 것이 없습니다.")
    alt_note = ""
    if step == "verify1" and _firmware_ready(job) is False:
        alt = None if job.get("fwSha") else _xvd_alt_build(job)
        if not alt:
            raise Refused(FW_WAIT_MSG % str(job.get("sha") or "")[:6])
        job["fwSha"] = alt["sha"]
        job["fwNote"] = "커밋 %s 의 빌드가 없어 같은 브랜치의 뒤 빌드 %s 로 검증(%s 에 고름)" % (
            str(job.get("sha"))[:8], alt["sha"][:8], now_iso())
        _FW_SEEN.pop("%s|%s" % (job.get("id"), job.get("sha")), None)
        alt_note = " 펌웨어는 뒤 빌드 %s 를 씁니다." % alt["sha6"]
    if step == "verify1" and _device_blocked(device):
        raise Refused("%s 로는 지금 시작할 수 없습니다: %s" % (device, _device_blocked(device)))
    if step == "verify2" and _verify2_empty(job):
        raise Refused(V2_NONE_MSG)
    also = str(body.get("also") or "") if step == "verify1" else ""
    if also:
        _extra_check(job, devices, also, device)
    job["verifyRequest"] = {"step": step, "state": "요청됨", "at": now_iso(), "device": device}
    if also:
        job["verifyExtra"] = {"state": "요청됨", "at": now_iso(), "device": also}
    pk = device_pick(job, devices) if step == "verify1" else None
    if pk:
        # 추천과 다르게 골랐는지 남긴다(규칙이 맞는지 나중에 보려고).
        job["verifyRequest"]["pick"] = {"suggest": pk["device"], "followed": pk["device"] == device, "why": pk["why"]}
    write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "message": "%s 시작을 요청했습니다(%s). 실행 도구가 가져가면 진행 중으로 바뀝니다.%s" % (
        REQ_LABEL[step], (device + (" + " + also if also else "")) or "장비 지정 없음", alt_note)}


def _job_lock(jid):
    """이 일감의 검증1 을 잡고 있는 실행기 잠금(status\\verify_trigger_v1_*.lock). 없으면 None. 하네스 잠금과 7시간 넘은 잠금은 뺀다."""
    import glob as _glob
    for p in sorted(_glob.glob(os.path.join(BASE, "status", "verify_trigger_v1_*.lock"))):
        try:
            cur = json.loads(read_text(p))
            if not isinstance(cur, dict) or cur.get("step") != "verify1" or cur.get("job") != jid:
                continue
            if (datetime.now().astimezone() - datetime.fromisoformat(str(cur.get("at")))).total_seconds() > 7 * 3600:
                continue
            return cur
        except Exception:
            continue
    return None


# ---- 자동 진행(2026-12-29 사용자 결정): 설정(bench_map.json 의 auto_flow)에 켜 둔 제품은 사람이 누르지 않아도
#      빌드 시작 → 검증1 → 검증2 → 회귀 후보 넣기 까지 이어서 요청한다. 현황판의 버튼과 같은 함수를 부른다(같은 거부 조건).
#      한 단계는 일감마다 한 번만 자동으로 넣는다. 멈춘 것을 다시 넣지 않는다(사람이 보고 다시 누른다).
AUTO_FLOW_EVERY = 60
AUTO_PROBE_EVERY = 1800        # 장비 문제로 멈춘 장비는 이 간격으로 한 건만 다시 넣어 본다(사전 점검에서 걸리면 1분 안에 끝난다)
_DEV_TROUBLE = re.compile(r"adb[^.\n]{0,60}(붙지 않|not found|끊)|USB 재연결")


def _dev_trouble(req):
    """장비 문제로 멈춘 검증1 요청인가(2026-12-30). 사전 점검에서 멈춘 것(검증을 시작하지 않음)과 도는 중 adb 가 끊긴 것.
    이런 멈춤은 일감 탓이 아니라서 자동 요청 1회로 세지 않는다."""
    if not isinstance(req, dict) or req.get("step") != "verify1" or req.get("state") != "멈춤":
        return False
    why = str(req.get("why") or "")
    return why.startswith("사전 점검에서 멈춤") or bool(_DEV_TROUBLE.search(why))


def _auto_build_wait(a, branch, now=None):
    """자동 빌드를 지금 걸면 안 되는 이유. 걸어도 되면 ''(2026-12-30 사용자 결정).
    매 커밋마다 빌드하지 않는다: 브랜치별로 마지막 빌드 시작(자동이든 버튼이든) 뒤 buildEveryHours 시간이 지나야 하고,
    평일 buildHours 시간대에만 건다. 그 사이 쌓인 커밋은 다음 빌드(뒤 빌드)로 묶여 검증된다."""
    now = now or datetime.now().astimezone()
    hrs = a.get("buildHours") or [7, 18]
    if now.weekday() >= 5 or not (int(hrs[0]) <= now.hour < int(hrs[1])):
        return "빌드 시간대(평일 %d~%d시)가 아님" % (int(hrs[0]), int(hrs[1]))
    gap = float(a.get("buildEveryHours") if a.get("buildEveryHours") is not None else 3)
    st = _build_state(branch)
    last = _iso_ts((st or {}).get("at"))
    if last and now.timestamp() - last < gap * 3600:
        return "마지막 빌드(%s) 뒤 %g시간이 안 지남" % (str(st.get("at"))[11:16], gap)
    return ""


def _iso_ts(s):
    try:
        return datetime.fromisoformat(str(s)).timestamp()
    except Exception:
        return 0.0


_AUTO_HEAD = {}


def _auto_head(job):
    """이 일감 브랜치의 최신 커밋(5분 동안 기억). 못 읽으면 ''."""
    b = str(job.get("branch") or "")
    c = _AUTO_HEAD.get(b)
    if not c or time.time() - c[0] > 300:
        c = (time.time(), _branch_head(str(job.get("project") or ""), b))
        _AUTO_HEAD[b] = c
    return c[1]


def _auto_conf():
    try:
        m = json.loads(read_text(os.path.join(HERE, "bench_map.json"))).get("auto_flow") or {}
    except Exception:
        return {}
    return dict((k, v) for k, v in m.items() if not k.startswith("_") and isinstance(v, dict) and v.get("enabled"))


def _auto_mark(jid, **kv):
    """일감 파일의 autoFlow 칸에 자동으로 한 일을 남긴다(다시 읽어서 그 칸만 고친다)."""
    path = os.path.join(BASE, "queue", jid + ".json")
    job = json.loads(read_text(path))
    job["autoFlow"] = dict(job.get("autoFlow") or {}, **kv)
    write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")


def auto_flow_tick(dry=False, conf=None):
    """자동 진행 한 바퀴. dry 면 아무것도 하지 않고 할 일 목록만 돌려준다. 돌려주는 값: [(일감 id, 한 일, 설명)]."""
    import glob as _glob
    conf = _auto_conf() if conf is None else conf
    out = []
    if not conf:
        return out
    jobs, busy = [], set()
    ok_at, down_at = {}, {}                                 # 장비별: 마지막으로 검증1 이 끝난 때 / 마지막으로 장비 문제로 멈춘 때
    for path in sorted(_glob.glob(os.path.join(BASE, "queue", "*.json"))):
        try:
            job = json.loads(read_text(path))
        except Exception:
            continue
        req = job.get("verifyRequest") or {}
        v1 = job.get("verify1") or {}
        if v1.get("device") and v1.get("at"):
            ok_at[str(v1["device"])] = max(ok_at.get(str(v1["device"]), 0.0), _iso_ts(v1["at"]))
        if _dev_trouble(req) and req.get("device"):
            down_at[str(req["device"])] = max(down_at.get(str(req["device"]), 0.0), _iso_ts(req.get("endedAt") or req.get("at")))
        if req.get("state") in ("요청됨", "시작함") and req.get("step") == "verify1" and req.get("device"):
            busy.add(str(req.get("device")))            # 이 장비로 이미 요청이 걸려 있다(자동이든 사람이든)
        if job.get("config") in conf and job.get("mode") == "검증" and job.get("issueKey"):
            jobs.append(job)
    jobs.sort(key=lambda j: str(j.get("createdAt") or ""))       # 오래된 것부터(커밋 순서대로 올려야 내려 올리기가 적다)
    # 장비가 죽은 것으로 보는 조건: 그 장비의 마지막 일이 "장비 문제로 멈춤"이다. 이 동안은 새 일감을 넣지 않고,
    # 멈춘 일감 중 가장 오래된 한 건만 AUTO_PROBE_EVERY 마다 다시 넣어 본다. 그 한 건이 돌기 시작하면 풀린다.
    down = dict((d, t) for d, t in down_at.items() if t > ok_at.get(d, 0.0))
    probe = {}
    for job in jobs:
        rq = job.get("verifyRequest") or {}
        if _dev_trouble(rq) and str(rq.get("device")) in down:
            probe.setdefault(str(rq.get("device")), job["id"])
    building = False
    for job in jobs:
        st = _build_state(str(job.get("branch") or ""))
        building = building or bool(st and st.get("running"))

    def act(jid, what, text, fn, **mark):
        out.append((jid, what, text))
        if dry:
            return True
        try:
            fn()
        except Refused as e:
            _auto_mark(jid, **{what + "Note": str(e)[:300], what + "NoteAt": now_iso()})
            audit("auto-flow-refused", jid, "%s: %s" % (what, str(e)[:200]))
            return False
        except Exception as e:
            audit("auto-flow-error", jid, "%s: %s: %s" % (what, type(e).__name__, str(e)[:200]))
            return False
        _auto_mark(jid, **mark)
        audit("auto-flow", jid, "%s %s" % (what, text))
        return True

    for job in jobs:
        jid, a, steps = job["id"], conf[job["config"]], job.get("steps") or {}
        req, af = job.get("verifyRequest") or {}, job.get("autoFlow") or {}
        if req.get("state") in ("요청됨", "시작함") or steps.get("tc") != "완료" or steps.get("verify1") == "검증 제외":
            continue
        if steps.get("verify1") == "완료":
            if steps.get("verify2") in (None, "대기") and a.get("verify2") and not af.get("verify2At"):
                if req.get("step") == "verify2" and req.get("state") == "멈춤":
                    continue                                        # 멈춘 검증2 는 사람이 본다
                if _verify2_empty(job):
                    continue
                act(jid, "verify2", "검증2 요청", lambda jid=jid: act_verify_request({"job": jid, "step": "verify2"}), verify2At=now_iso())
            elif steps.get("verify2") == "완료" and a.get("regress") and not af.get("regressAt"):
                rg = job.get("regress") or {}
                if (rg.get("counts") or {}).get("후보") and not rg.get("decidedBy") and not rg.get("approvedAt"):
                    act(jid, "regress", "회귀 후보 %d건 넣기(관찰 표시)" % (rg.get("counts") or {}).get("후보"),
                        lambda jid=jid, a=a: _auto_regress(jid, a), regressAt=now_iso())
            continue
        dt = _dev_trouble(req)
        if steps.get("verify1") not in (None, "대기") or not a.get("verify1") or (af.get("verify1At") and not dt):
            continue
        if req.get("step") == "verify1" and req.get("state") == "멈춤" and not dt:
            continue                                                # 멈춘 검증1 은 사람이 본다(장비 문제로 멈춘 것만 다시 넣는다)
        devices = _verify_devices(job)
        if len(devices) != 1:
            continue                                                # 장비가 하나로 정해진 제품만 자동으로 넣는다
        dev = devices[0]
        if dev in down and (probe.get(dev) != jid or time.time() - down[dev] < AUTO_PROBE_EVERY):
            continue                                                # 장비가 죽어 있다. 확인용 한 건만, 간격을 두고
        ready = _firmware_ready(job)
        if ready is True:
            if dev in busy or _verify1_scope(jid) == 0:
                continue                                            # 한 장비에 한 건씩, 오래된 것부터
            if act(jid, "verify1", "검증1 요청 (%s)" % dev,
                   lambda jid=jid, dev=dev: act_verify_request({"job": jid, "step": "verify1", "device": dev}), verify1At=now_iso()):
                busy.add(dev)
        elif ready is False:
            head = _auto_head(job)
            is_head = bool(head) and head == job.get("sha")
            if is_head and a.get("build") and not af.get("buildAt") and not af.get("buildNote"):
                if not building and not _auto_build_wait(a, str(job.get("branch") or "")) and act(jid, "build", "빌드 시작 (%s)" % job.get("branch"),
                                        lambda jid=jid: act_build_request({"job": jid}), buildAt=now_iso()):
                    building = True
                continue                                            # 최신 커밋은 제 빌드를 기다린다
            st = _build_state(str(job.get("branch") or ""))
            if is_head and st and st.get("running") and st.get("job") == jid:
                continue                                            # 이 일감의 빌드가 도는 중
            # 뒤 빌드로 검증(사용자 2026-12-29): 제 이미지를 만들 길이 없는 일감(브랜치 최신 커밋이 아님, 또는 빌드가 끝났는데 이미지가 없음)은
            # 이 커밋을 포함하는 같은 브랜치의 가장 최근 빌드로 돌린다. 현황판에서 사람이 누를 때와 같은 길이다.
            if not a.get("altBuild") or not head or dev in busy or _verify1_scope(jid) == 0:
                continue
            alt = None if job.get("fwSha") else _xvd_alt_build(job)
            if not alt and not job.get("fwSha"):
                continue                                            # 찾는 중이거나 이 커밋을 포함한 빌드가 아직 없다
            if act(jid, "verify1", "검증1 요청 (%s, 뒤 빌드 %s)" % (dev, (alt or {}).get("sha6") or str(job.get("fwSha"))[:6]),
                   lambda jid=jid, dev=dev: act_verify_request({"job": jid, "step": "verify1", "device": dev}), verify1At=now_iso()):
                busy.add(dev)
    return out


def _auto_regress(jid, a):
    """검증2 까지 끝난 일감의 회귀 후보를 자동으로 넣고(사람이 고른 적이 없을 때만) 관찰 표시를 남긴다."""
    conf = json.loads(read_text(os.path.join(HERE, "office_config.json"))).get("regress") or {}
    _, d = _regress_load(jid)
    skip = set(conf.get("skipFlags") or [])
    pick = [x["no"] for x in d.get("items") or [] if x.get("state") == "후보" and not set(x.get("flags") or []) & skip]
    r = act_regress_approve({"job": jid, "cases": pick, "auto": True})
    store = os.path.join(REGRESS_DIR, "store", jid + ".json")
    if pick and os.path.isfile(store):
        cur = json.loads(read_text(store))
        # 관찰: 정기 하네스에서 need 회차 연속 통과하기 전에는 정식 집계에 넣지 않는다(집계 쪽이 이 칸을 본다)
        cur["observe"] = {"since": now_iso(), "need": int(a.get("observeRounds") or 5)}
        write_atomic(store, json.dumps(cur, ensure_ascii=False, indent=2) + "\n")
    return r


def _auto_flow_loop():
    while True:
        time.sleep(AUTO_FLOW_EVERY)
        try:
            auto_flow_tick()
        except Exception as e:
            try:
                audit("auto-flow-error", "-", "%s: %s" % (type(e).__name__, str(e)[:200]))
            except Exception:
                pass


def _extra_busy(job):
    """둘째 장비의 검증1 이 요청됐거나 도는 중인가."""
    return (job.get("verifyExtra") or {}).get("state") in ("요청됨", "시작함")


def _extra_check(job, devices, also, primary):
    if also not in devices or also == primary:
        raise Refused("둘째 장비가 올바르지 않습니다: %s" % also)
    if _extra_busy(job):
        raise Refused("둘째 장비(%s)의 검증1 이 이미 요청됐거나 도는 중입니다." % (job.get("verifyExtra") or {}).get("device"))
    if _device_blocked(also):
        raise Refused("%s 로는 지금 시작할 수 없습니다: %s" % (also, _device_blocked(also)))


def _verify_extra(path, job, body):
    """둘째 장비의 검증1 만 따로 요청하거나(멈췄을 때 다시) 요청을 취소한다. 일감의 검증1 단계 값은 건드리지 않는다."""
    ex = job.get("verifyExtra") or {}
    if body.get("cancel"):
        if ex.get("state") != "요청됨":
            raise Refused("취소할 수 있는 둘째 장비 요청이 없습니다. 이미 시작했으면 여기서 멈출 수 없습니다.")
        job["verifyExtra"] = dict(ex, state="취소됨", endedAt=now_iso())
        write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
        return {"ok": True, "message": "둘째 장비 요청을 취소했습니다."}
    device = str(body.get("device") or "")
    steps = job.get("steps") or {}
    if steps.get("tc") != "완료" or steps.get("verify1") == "검증 제외":
        raise Refused("검증1 을 할 수 있는 일감이 아닙니다.")
    if _verify1_scope(str(job.get("id"))) == 0:
        raise Refused("검증1 대상 TC 가 0건입니다.")
    if _firmware_ready(job) is False:
        raise Refused(FW_WAIT_MSG % str(job.get("fwSha") or job.get("sha") or "")[:6])
    primary = str((job.get("verify1") or {}).get("device") or (job.get("verifyRequest") or {}).get("device") or "")
    if (job.get("verifyRequest") or {}).get("step") == "verify1" and (job.get("verifyRequest") or {}).get("state") in ("요청됨", "시작함") \
            and (job.get("verifyRequest") or {}).get("device") == device:
        raise Refused("%s 는 지금 이 일감의 검증1 을 돌리는 장비입니다." % device)
    _extra_check(job, _verify_devices(job), device, primary if (job.get("verify1") or {}).get("device") == device else "")
    job["verifyExtra"] = {"state": "요청됨", "at": now_iso(), "device": device}
    write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "message": "둘째 장비(%s)의 검증1 시작을 요청했습니다." % device}


def device_diff(jid, runs):
    """본 장비와 둘째 장비의 검증1 결과에서 판정이 다른 TC. [{device, no, a, b}] (a: 본 장비, b: 둘째 장비)."""
    out, work = [], os.path.join(BASE, "work", jid)
    try:
        base = dict((str(c.get("no")), str(c.get("outcome") or "")) for c in json.loads(read_text(os.path.join(work, "verify1.json"))).get("cases") or [])
    except Exception:
        return out
    for dv in sorted(runs or {}):
        safe = "".join(c for c in dv if c.isalnum() or c == "_")
        try:
            other = dict((str(c.get("no")), str(c.get("outcome") or "")) for c in json.loads(read_text(os.path.join(work, "verify1.%s.json" % safe))).get("cases") or [])
        except Exception:
            continue
        for no in sorted(set(base) | set(other)):
            if base.get(no) != other.get(no):
                out.append({"device": dv, "no": no, "a": base.get(no) or "없음", "b": other.get(no) or "없음"})
    return out


# ---- 회귀 후보 승인: 고른 후보를 C:\\qa-bench\\regress\\store 에 적고 회귀 시트를 다시 만든다.
REGRESS_DIR = r"C:\qa-bench\regress"
REGRESS_PY = r"C:\qa-bench\.venv\Scripts\python.exe"


def _job_file(jid):
    """작업 파일 경로. 현황판(queue)에 없으면 보관된 것(archive\\jobs)을 본다. 없으면 None."""
    if not re.match(r"^[A-Za-z0-9._-]+$", jid or ""):
        return None
    for sub in ("queue", os.path.join("archive", "jobs")):
        p = os.path.join(BASE, sub, jid + ".json")
        if os.path.isfile(p):
            return p
    return None


_REG_ARCH = {"at": 0, "rows": []}


def regress_archived():
    """보관된 일감 가운데 승인 안 한 회귀 후보가 남은 것. 공유 폴더를 매번 읽지 않게 60초 동안 기억한다."""
    if time.time() - _REG_ARCH["at"] < 60:
        return _REG_ARCH["rows"]
    rows, root = [], os.path.join(BASE, "archive", "jobs")
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            job = json.loads(read_text(os.path.join(root, n)))
        except Exception:
            continue
        rg = job.get("regress") or {}
        cand = (rg.get("counts") or {}).get("후보") or 0
        if job.get("id") != n[:-5] or cand <= (rg.get("approved") or 0):
            continue
        rows.append({"id": job["id"], "issueKey": job.get("issueKey"), "archived": True,
                     "regress": dict(rg.get("counts") or {}, approved=rg.get("approved"))})
    _REG_ARCH.update(at=time.time(), rows=rows)
    return rows


def _regress_load(jid):
    if not _job_file(jid):
        raise Refused("그런 작업이 없습니다.")
    path = os.path.join(BASE, "work", jid, "regress_candidates.json")
    try:
        return path, json.loads(read_text(path))
    except Exception:
        raise Refused("아직 회귀 후보가 없습니다.")


def regress_view(jid):
    _, d = _regress_load(jid)
    return {"ok": True, "counts": d.get("counts"), "approvedAt": d.get("approvedAt"),
            "items": [{"no": x["no"], "name": x.get("name"), "state": x.get("state"), "why": x.get("why"), "flags": x.get("flags") or [],
                       "harness": x.get("harness"), "judging": x.get("judging"), "approved": bool(x.get("approved"))} for x in d.get("items") or []]}


def act_regress_approve(body):
    """현황판의 '회귀에 넣기'. 고른 후보만 승인 상태로 두고(나머지는 승인 해제) 회귀 시트를 다시 만든다.
    검증2 뒤 자동 승인(verify_trigger, auto=true)도 이 길로 들어온다. 보관된 일감도 받는다."""
    jid = str(body.get("job") or "")
    path, d = _regress_load(jid)
    want = set(str(x) for x in body.get("cases") or [])
    job_path = _job_file(jid)
    auto = bool(body.get("auto"))
    job = json.loads(read_text(job_path))
    picked = []
    for x in d.get("items") or []:
        x["approved"] = x.get("state") == "후보" and x["no"] in want
        if x["approved"]:
            picked.append(x)
    unknown = want - set(x["no"] for x in picked)
    if unknown:
        raise Refused("후보가 아닌 TC 는 넣을 수 없습니다: %s" % ", ".join(sorted(unknown)))
    if not os.path.isdir(REGRESS_DIR):
        raise Refused("회귀 폴더가 없습니다: %s" % REGRESS_DIR)
    store = os.path.join(REGRESS_DIR, "store", jid + ".json")
    at = now_iso()
    if picked:
        os.makedirs(os.path.dirname(store), exist_ok=True)
        write_atomic(store, json.dumps({
            "issueKey": job.get("issueKey"), "jobId": jid, "sha": job.get("sha"), "branch": job.get("branch"),
            "device": (job.get("verify1") or {}).get("device"), "fw": (job.get("verify1") or {}).get("fw"),
            "harness": picked[0].get("harness"), "approvedAt": at,
            "cases": [{"no": x["no"], "name": x.get("name"), "purpose": x.get("purpose"), "flags": x.get("flags") or [],
                       "steps": x.get("steps") or []} for x in picked]}, ensure_ascii=False, indent=2) + "\n")
    elif os.path.isfile(store):
        os.remove(store)
    d["approvedAt"] = at if picked else None
    write_atomic(path, json.dumps(d, ensure_ascii=False, indent=2) + "\n")
    job = json.loads(read_text(job_path))
    # decidedBy: 누가 마지막으로 골랐는지. 값이 있으면 Jira 완료 때 자동으로 다시 넣지 않는다.
    job["regress"] = dict(job.get("regress") or {}, approved=len(picked), approvedAt=at if picked else None,
                          approvedBy=("자동" if auto else "사용자") if picked else None, decidedBy="자동" if auto else "사용자", decidedAt=at)
    write_atomic(job_path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
    _REG_ARCH["at"] = 0
    audit("regress-approve-auto" if auto else "regress-approve", jid, ", ".join(x["no"] for x in picked) or ("(넣을 후보 없음)" if auto else "(전부 해제)"))
    if auto:
        # 현황판 갱신 중에 불리므로 시트 만들기(최대 3분)는 뒤에서 돌린다. 한 번에 하나만.
        threading.Thread(target=_regress_publish_bg, args=(jid,), daemon=True).start()
        return {"ok": True, "built": None, "message": "%d건을 회귀에 넣었습니다(자동)." % len(picked)}
    try:
        r = subprocess.run([REGRESS_PY, "-X", "utf8", os.path.join(REGRESS_DIR, "make_regress.py"), "--publish"], cwd=REGRESS_DIR,
                           capture_output=True, timeout=180, creationflags=0x08000000)
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        built = r.returncode == 0
    except Exception as e:
        out, built = "%s: %s" % (type(e).__name__, e), False
    head = "%d건을 회귀에 넣었습니다." % len(picked) if picked else "이 일감의 승인을 전부 해제했습니다."
    return {"ok": True, "built": built, "message": head + ("\n\n" if out else "") + out[-900:] +
            ("" if built else "\n\n회귀 시트를 다시 만들지 못했습니다. 승인 기록은 남아 있어 다음에 만들 때 들어갑니다.")}


_REG_PUB_LOCK = threading.Lock()


def _regress_publish_bg(jid):
    with _REG_PUB_LOCK:
        try:
            r = subprocess.run([REGRESS_PY, "-X", "utf8", os.path.join(REGRESS_DIR, "make_regress.py"), "--publish"], cwd=REGRESS_DIR,
                               capture_output=True, timeout=180, creationflags=0x08000000)
            if r.returncode != 0:
                audit("regress-publish-fail", jid, (r.stdout or b"").decode("utf-8", "replace").strip()[-300:])
        except Exception as e:
            audit("regress-publish-fail", jid, "%s: %s" % (type(e).__name__, e))


def regress_auto(jid):
    """Jira 에서 완료된 일감의 회귀 후보를 자동으로 넣는다(office_config.json 의 regress.auto). 일감마다 한 번만.
    사람이 이미 골랐거나(decidedBy·approvedAt) 후보 파일이 없으면 건드리지 않는다. skipFlags 가 붙은 후보는 남긴다."""
    conf = json.loads(read_text(os.path.join(HERE, "office_config.json"))).get("regress") or {}
    if not conf.get("auto"):
        return None
    job = json.loads(read_text(_job_file(jid)))
    rg = job.get("regress") or {}
    if not (rg.get("counts") or {}).get("후보") or rg.get("decidedBy") or rg.get("approvedAt"):
        return None
    _, d = _regress_load(jid)
    skip = set(conf.get("skipFlags") or [])
    pick = [x["no"] for x in d.get("items") or [] if x.get("state") == "후보" and not set(x.get("flags") or []) & skip]
    return act_regress_approve({"job": jid, "cases": pick, "auto": True})


# ---- XVD 회귀 실행: 승인된 XVD 회귀 TC 를 회사 PC 장비에서 돌린다(C:\\qa-bench\\regress\\run_xvd_regress.py).
XVD_REGRESS_DEVICES = ("xvd302_xt", "xvd302_vz")


def _v1_group_lock(device):
    """이 장비의 릴레이 묶음 잠금 파일 경로와, 지금 그 묶음(또는 예전 방식 잠금)을 쥔 쪽의 설명('' 이면 비어 있음)."""
    try:
        conf = json.loads(read_text(os.path.join(os.path.expanduser("~"), ".qa-verify", "trigger.json")))
    except Exception:
        conf = {}
    grp = re.sub(r"[^A-Za-z0-9_]", "", str((conf.get("groups") or {}).get(device) or "_"))
    lock = os.path.join(BASE, "status", "verify_trigger_v1_%s.lock" % grp)
    for p in (lock, os.path.join(BASE, "status", "verify_trigger.lock")):
        try:
            cur = json.loads(read_text(p))
            return lock, "%s (%s 시작)" % (cur.get("job"), str(cur.get("at") or "")[11:16])
        except Exception:
            pass
    return lock, ""


def xvd_regress_info():
    """장비별: 회귀 TC 수, 지금 도는지, 마지막 실행 결과. 파일이 없으면 0건."""
    try:
        cases = json.loads(read_text(os.path.join(REGRESS_DIR, "XVD_regress.json"))).get("cases") or []
    except Exception:
        cases = []
    out = []
    for dv in XVD_REGRESS_DEVICES:
        mine = [c for c in cases if c.get("device") == dv]
        try:
            st = json.loads(read_text(os.path.join(REGRESS_DIR, "xvd_state_%s.json" % dv)))
        except Exception:
            st = {}
        last = st.get("last") or {}
        out.append({"device": dv, "total": len(mine), "fakeWs": sum(1 for c in mine if any("가짜 서버" in f for f in c.get("flags") or [])),
                    "reboots": sum(1 for c in mine for s in c.get("steps") or [] if s.get("do") == "reboot"),
                    "running": bool(st.get("running")) and _pid_alive(st.get("pid") or 0), "startedAt": st.get("startedAt"),
                    "last": {"at": last.get("at"), "fw": last.get("fw"), "counts": last.get("counts"), "error": last.get("error"),
                             "settingSame": last.get("settingSame"),
                             "failed": [{"id": c.get("id"), "name": c.get("name"), "fail": c.get("fail")} for c in last.get("cases") or []
                                        if c.get("outcome") != "통과"][:20]} if last else None})
    return out


def act_regress_run(body):
    """현황판의 'XVD 회귀 실행'. 펌웨어는 바꾸지 않는다. 검증1 과 같은 장비 묶음 잠금을 잡고 돈다."""
    dv = str(body.get("device") or "")
    if dv not in XVD_REGRESS_DEVICES:
        raise Refused("XVD 회귀는 %s 에서만 돌립니다." % ", ".join(XVD_REGRESS_DEVICES))
    info = [x for x in xvd_regress_info() if x["device"] == dv][0]
    if not info["total"]:
        raise Refused("%s 에서 돌릴 회귀 TC 가 없습니다. 회귀 후보를 먼저 승인하세요." % dv)
    if info["running"]:
        raise Refused("%s 회귀가 이미 돌고 있습니다(%s 시작)." % (dv, str(info["startedAt"] or "")[11:16]))
    why = _device_blocked(dv)
    if why:
        raise Refused("%s 로는 지금 시작할 수 없습니다: %s" % (dv, why))
    lock, held = _v1_group_lock(dv)
    if held:
        raise Refused("같은 릴레이 묶음의 장비를 다른 실행이 쓰고 있습니다: %s" % held)
    script = os.path.join(REGRESS_DIR, "run_xvd_regress.py")
    if not os.path.isfile(script):
        raise Refused("실행 도구가 없습니다: %s" % script)
    p = subprocess.Popen([REGRESS_PY, "-X", "utf8", script, dv, "--lock", lock], cwd=REGRESS_DIR, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x00000008)
    audit("regress-run", dv, "pid %s, TC %d" % (p.pid, info["total"]))
    return {"ok": True, "message": "%s 에서 회귀 TC %d개를 시작했습니다. 끝나면 현황판에 결과가 나옵니다." % (dv, info["total"])}


# ---- 유출 결함 재발 방지 TC (escape_tc.py). 초안 작성과 장비 시험은 따로 뜬 프로세스가 하고, 여기서는 시작과 승인만 한다.
def _escape_target(key):
    import escape_tc
    if not re.match(r"^[A-Z][A-Z0-9]+-\d+$", key):
        raise Refused("일감 번호 형식이 아닙니다.")
    t = next((x for x in escape_tc.targets(BASE) if x["key"] == key), None)
    if not t:
        raise Refused("대상 목록에 없는 일감입니다: %s" % key)
    return escape_tc, t


def _escape_spawn(args):
    subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(HERE, "escape_tc.py"), "--base", BASE] + args, cwd=HERE,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x00000008)


def act_escape_draft(body):
    key = str(body.get("key") or "")
    et, t = _escape_target(key)
    if t["state"] in ("작성 중", "시험 중"):
        raise Refused("지금 %s 입니다. 끝난 뒤에 다시 누르세요." % t["state"])
    if t["state"] == "회귀 반영":
        raise Refused("이미 회귀에 들어가 있습니다. 먼저 회귀에서 뺀 뒤 다시 쓰세요.")
    st = dict(et.load_state(BASE, key), key=key, product=t["product"], summary=t["summary"], cause=t["cause"], state="작성 중", at=now_iso(), why="")
    et.save_state(BASE, key, st)
    _escape_spawn(["--draft", key])
    audit("escape-draft", key)
    return {"ok": True, "message": "%s 초안을 쓰기 시작했습니다. 1~2분 걸립니다." % key}


def act_escape_trial(body):
    key, dv = str(body.get("key") or ""), str(body.get("device") or "")
    et, t = _escape_target(key)
    if t["state"] not in ("초안", "시험 실패", "시험 통과"):
        raise Refused("장비 시험을 할 수 있는 상태가 아닙니다: %s" % (t["state"] or "초안 없음"))
    if dv not in t["devices"]:
        raise Refused("장비를 골라야 합니다: %s" % ", ".join(t["devices"]))
    st = et.load_state(BASE, key)
    errs = et.check_draft(st.get("draft") or {}, st.get("kind"))
    if errs:
        raise Refused("안전 검사에 걸리는 초안이라 장비에서 돌리지 않습니다: %s" % errs[0])
    why = _device_blocked(dv)
    if why:
        raise Refused("%s 로는 지금 시작할 수 없습니다: %s" % (dv, why))
    lock, held = _v1_group_lock(dv)
    if held:
        raise Refused("같은 릴레이 묶음의 장비를 다른 실행이 쓰고 있습니다: %s" % held)
    _escape_spawn(["--trial", key, "--device", dv, "--lock", lock])
    audit("escape-trial", key, dv)
    return {"ok": True, "message": "%s 를 %s 에서 돌리기 시작했습니다. 펌웨어는 바꾸지 않습니다." % (key, dv)}


def act_escape_approve(body):
    """시험 통과한 유출 결함 TC 를 회귀에 넣는다(off 면 뺀다)."""
    key = str(body.get("key") or "")
    et, t = _escape_target(key)
    st = et.load_state(BASE, key)
    store = os.path.join(REGRESS_DIR, "store", "escape_%s.json" % key)
    if body.get("off"):
        if os.path.isfile(store):
            os.remove(store)
        if st.get("state") == "회귀 반영":
            st.update(state="시험 통과", approved=None, at=now_iso())
            et.save_state(BASE, key, st)
        head = "%s 를 회귀에서 뺐습니다." % key
    else:
        if st.get("state") != "시험 통과":
            raise Refused("장비 시험을 통과한 TC 만 회귀에 넣습니다. 지금 상태: %s" % (st.get("state") or "초안 없음"))
        tr, d = st.get("trial") or {}, st.get("draft") or {}
        os.makedirs(os.path.dirname(store), exist_ok=True)
        at = now_iso()
        write_atomic(store, json.dumps({
            "origin": "escape", "issueKey": key, "jobId": "escape_" + key, "sha": (st.get("fixCommits") or [""])[0], "device": tr.get("device"),
            "harness": st.get("kind"), "fw": tr.get("fw"), "approvedAt": at,
            "cases": [{"no": "TC-01", "name": d.get("name"), "purpose": d.get("purpose"), "flags": ["유출 결함"], "steps": tr.get("steps") or []}]},
            ensure_ascii=False, indent=2) + "\n")
        st.update(state="회귀 반영", approved=at, at=at)
        et.save_state(BASE, key, st)
        head = "%s 를 회귀에 넣었습니다." % key
    audit("escape-approve", key, "off" if body.get("off") else "on")
    try:
        r = subprocess.run([REGRESS_PY, "-X", "utf8", os.path.join(REGRESS_DIR, "make_regress.py"), "--publish"], cwd=REGRESS_DIR,
                           capture_output=True, timeout=180, creationflags=0x08000000)
        out, built = (r.stdout or b"").decode("utf-8", "replace").strip(), r.returncode == 0
    except Exception as e:
        out, built = "%s: %s" % (type(e).__name__, e), False
    return {"ok": True, "built": built, "message": head + "\n\n" + out[-900:] + ("" if built else "\n\n회귀 시트를 다시 만들지 못했습니다.")}


def _archive_job(src, job, reason):
    """작업 파일을 검토함 archive\\jobs\\ 로 옮긴다. work\\ 와 초안은 그대로 둔다."""
    dst_dir = os.path.join(BASE, "archive", "jobs")
    os.makedirs(dst_dir, exist_ok=True)
    job["removedAt"] = now_iso()
    job["removedWhy"] = reason
    _CLOSE["at"] = 0
    jid = os.path.basename(src)[:-5]
    dst = os.path.join(dst_dir, jid + ".json")
    if os.path.exists(dst):
        dst = os.path.join(dst_dir, "%s_%s.json" % (jid, datetime.now().strftime("%Y%m%d%H%M%S")))
    write_atomic(dst, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
    os.remove(src)


def act_job_remove(body):
    """현황판에서 줄을 지운다. 파일을 없애지 않고 검토함 archive\\jobs\\ 로 옮긴다(작업 폴더 work\\ 와 초안은 그대로).
    검증이 요청됐거나 도는 중인 작업은 옮기지 않는다."""
    jid = str(body.get("job") or "")
    if not re.match(r"^[A-Za-z0-9._-]+$", jid):
        raise ValueError("작업 id 형식이 아닙니다")
    src = os.path.join(BASE, "queue", jid + ".json")
    job = json.loads(read_text(src))
    if (job.get("verifyRequest") or {}).get("state") in ("요청됨", "시작함") or _extra_busy(job):
        raise Refused("검증이 요청됐거나 도는 중이라 지울 수 없습니다. 요청을 취소하거나 끝난 뒤에 지우세요.")
    if (job.get("steps") or {}).get("review") == "진행 중":
        raise Refused("리뷰가 도는 중이라 지울 수 없습니다.")
    _archive_job(src, job, "사용자 삭제")
    return {"ok": True, "message": "현황판에서 지웠습니다. 작업 파일은 검토함 archive\\jobs 로 옮겼습니다."}


def _job_row(job):
    """일감별 현황판 한 줄. 단계마다 지금 상태와, 검증은 결과 건수까지."""
    steps = job.get("steps") or {}
    draft = None
    if job.get("draftDir"):
        try:
            draft = read_meta(draft_path(job["draftDir"])).get("state") or "?"
        except Exception:
            draft = "보관됨"
    if job.get("state") == "확인 필요" or steps.get("review") == "실패":
        now = "확인 필요"
    elif steps.get("review") in ("대기", "진행 중"):
        now = "리뷰 " + steps.get("review")
    elif steps.get("tc") != "완료":
        now = "끝남 (리뷰만)"
    elif steps.get("verify1") == "검증 제외":
        now = "끝남 (검증 제외)"
    elif steps.get("verify1") != "완료":
        now = "검증1 " + str(steps.get("verify1") or "대기")
    elif steps.get("verify2") != "완료":
        now = "검증2 " + str(steps.get("verify2") or "대기")
    elif not draft:
        now = "직접 시험·초안 대기" + (" (뼈대 있음)" if job.get("skeleton") else "")
    else:
        now = {"검토 대기": "초안 검토 대기", "보류": "초안 보류", "승인": "Jira 게시 대기",
               "게시 완료": "끝남", "보관됨": "끝남"}.get(draft, "초안 " + draft)

    def ver(key):
        v = job.get(key) or {}
        return {"by": v.get("by"), "at": v.get("at"), "fw": v.get("fw"), "counts": v.get("counts") or {},
                "total": v.get("total")} if v else None
    return {"id": job.get("id"), "issueKey": job.get("issueKey"), "config": job.get("config"),
            "products": job.get("products") or [], "branch": job.get("branch"), "sha": str(job.get("sha") or "")[:8],
            "createdAt": job.get("createdAt"), "mode": job.get("mode"),
            "steps": dict((k, steps.get(k)) for k in ("review", "tc", "verify1", "verify2")),
            "verify1": ver("verify1"), "verify2": ver("verify2"), "draft": draft, "now": now,
            "skeleton": bool(job.get("skeleton")),
            "regress": dict((job.get("regress") or {}).get("counts") or {}, approved=(job.get("regress") or {}).get("approved"),
                            by=(job.get("regress") or {}).get("approvedBy"))
            if (job.get("regress") or {}).get("counts") else None}


def _ack_key(job):
    """확인함 표시가 어느 결과에 대한 것인지. 검증을 다시 돌리면 값이 바뀌어 확인이 풀린다."""
    return "%s|%s" % ((job.get("verify1") or {}).get("at"), (job.get("verify2") or {}).get("at"))


def _open_issues(job):
    """검증 결과 중 사람이 봐야 하는 것. 검증2 까지 끝난 작업에서만 센다."""
    steps = job.get("steps") or {}
    if steps.get("verify2") != "완료":
        return []
    c1 = (job.get("verify1") or {}).get("counts") or {}
    c2 = (job.get("verify2") or {}).get("counts") or {}
    out = ["검증1 %s %d" % (k, c1[k]) for k in ("실패", "확인 필요") if c1.get(k)]
    out += ["검증2 %s %d" % (k, c2[k]) for k in ("반박", "근거 부족") if c2.get(k)]
    return out


ACK_VERDICTS = ("실제 결함", "TC·환경 문제", "문제 아님")
_ACK_STATS = {"at": 0, "v": {}}


def act_verify_ack(body):
    """검증 결과를 사람이 봤다는 표시와 그 판정. 실패·반박이 남은 작업은 이 표시가 있어야 끝남으로 넘어간다.
    판정은 '검증이 실제로 잡은 결함' 집계에 쓴다. 이미 확인한 작업도 판정만 다시 적을 수 있다."""
    jid = str(body.get("job") or "")
    path = _job_file(jid)
    if not path:
        raise ValueError("작업을 찾지 못했습니다")
    verdict = str(body.get("verdict") or "")
    if verdict not in ACK_VERDICTS:
        raise Refused("판정을 골라 주세요: " + " / ".join(ACK_VERDICTS))
    job = json.loads(read_text(path))
    if not _open_issues(job):
        raise Refused("확인할 검증 결과가 없습니다.")
    old = job.get("verifyAck") or {}
    same = old.get("for") == _ack_key(job)
    job["verifyAck"] = {"at": old.get("at") if same else now_iso(), "for": _ack_key(job), "issues": _open_issues(job),
                        "verdict": verdict, "note": str(body.get("note") or "").strip()[:300], "verdictAt": now_iso()}
    write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
    _ACK_STATS["at"] = 0
    return {"ok": True, "message": "판정을 적었습니다: " + verdict}


def ack_stats():
    """실패·반박이 나온 일감의 판정 건수(현황판 + 보관). 공유 폴더를 매번 읽지 않게 60초 동안 기억한다."""
    if time.time() - _ACK_STATS["at"] < 60:
        return _ACK_STATS["v"]
    v = dict((k, 0) for k in ACK_VERDICTS + ("판정 없음",))
    for sub in ("queue", os.path.join("archive", "jobs")):
        root = os.path.join(BASE, sub)
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for n in names:
            if not n.endswith(".json"):
                continue
            try:
                job = json.loads(read_text(os.path.join(root, n)))
            except Exception:
                continue
            if not _open_issues(job):
                continue
            a = job.get("verifyAck") or {}
            k = a.get("verdict") if a.get("for") == _ack_key(job) else None
            v[k if k in ACK_VERDICTS else "판정 없음"] += 1
    _ACK_STATS.update(at=time.time(), v=v)
    return v


NO_DEVICE_RE = re.compile(r"^(\.gitlab-ci\.yml|\.gitlab/.*|ci/.*|bin/[^/]+\.py|.*\.md|docs?/.*|(.*/)?test_[^/]+\.py)$")
CLOSE_HOW = ("자동 검증 + 직접 시험", "자동 검증만", "직접 시험만", "시험 안 함", "다른 커밋으로 대체")
# 최종 결과: 이 커밋의 수정을 받아들였는지. 시험을 안 한 일감은 '판정 안 함'으로 본다.
CLOSE_RESULT = ("합격", "조건부 합격", "불합격", "판정 안 함")
CLOSE_NO_TEST = ("시험 안 함", "다른 커밋으로 대체")
_CLOSE = {"at": 0, "rows": [], "stats": {}, "results": {}}


def skip_suggest(job):
    """바뀐 파일이 전부 CI·호스트 스크립트·문서면 '장비 시험 불필요로 보임'이라고 알려 준다. 정하는 것은 사람이다."""
    files = (job.get("inputs") or {}).get("files") or []
    if not files or not all(NO_DEVICE_RE.match(str(f)) for f in files):
        return None
    return "바뀐 파일 %d개가 전부 CI·스크립트·문서 (%s%s)" % (len(files), ", ".join(files[:2]), " 외" if len(files) > 2 else "")


def act_verify_skip(body):
    """장비 시험을 안 하는 일감으로 표시하거나(사유 필수) 그 표시를 푼다. 검증이 요청됐거나 돈 일감은 받지 않는다."""
    jid = str(body.get("job") or "")
    if not re.match(r"^[A-Za-z0-9._-]+$", jid):
        raise ValueError("작업 id 형식이 아닙니다")
    path = os.path.join(BASE, "queue", jid + ".json")
    job = json.loads(read_text(path))
    steps = job.setdefault("steps", {})
    if body.get("undo"):
        if steps.get("verify1") != "검증 제외":
            raise Refused("검증 제외로 표시된 일감이 아닙니다.")
        steps["verify1"] = steps["verify2"] = "대기"
        job["verifySkipPrev"] = job.pop("verifySkip", None)
        if job.get("state") == "검증 제외":
            job["state"] = "장비 시험 대기"
        audit("verify-skip-undo", jid)
        msg = "검증 제외를 풀었습니다."
    else:
        why = str(body.get("why") or "").strip()[:300]
        if not why:
            raise Refused("검증 제외 사유를 적어 주세요.")
        if steps.get("tc") != "완료" or steps.get("verify1") != "대기":
            raise Refused("검증1 이 대기인 일감만 제외할 수 있습니다.")
        if (job.get("verifyRequest") or {}).get("state") in ("요청됨", "시작함") or _extra_busy(job):
            raise Refused("검증이 요청됐거나 도는 중입니다.")
        steps["verify1"] = steps["verify2"] = "검증 제외"
        job["state"] = "검증 제외"
        job["verifySkip"] = {"by": "사용자", "at": now_iso(), "why": why}
        audit("verify-skip", jid, why)
        msg = "검증 제외로 표시했습니다."
    write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "message": msg}


def _close_how(job):
    """마감 사유. 사람이 고른 값이 먼저고, 검증 제외로 끝난 일감은 '시험 안 함'으로 본다."""
    how = (job.get("closed") or {}).get("how")
    if how in CLOSE_HOW:
        return how
    return "시험 안 함" if (job.get("steps") or {}).get("verify1") == "검증 제외" else None


def _close_result(job):
    """최종 결과. 사람이 고른 값이 먼저고, 시험을 안 하고 끝낸 일감은 '판정 안 함'."""
    res = (job.get("closed") or {}).get("result")
    if res in CLOSE_RESULT:
        return res
    return "판정 안 함" if _close_how(job) in CLOSE_NO_TEST else None


def _job_draft(jid, key):
    """이 일감의 댓글 초안(검토함에 올라온 것만). 일감 id 가 적힌 초안이 먼저고, 없으면 같은 일감 번호의 게시 완료 초안."""
    best = None
    for box in ("drafts", "archive"):
        try:
            items = list_drafts(box)
        except OSError:
            continue
        for it in items:
            m = it.get("meta") or {}
            if m.get("issueKey") != key or not key:
                continue
            rank = (m.get("job") == jid, m.get("state") == "게시 완료", str(m.get("createdAt") or ""))
            if (rank[0] or rank[1]) and (best is None or rank > best[0]):
                best = (rank, {"dir": it["dir"], "box": box, "state": m.get("state"), "posted": m.get("commentPosted"),
                               "commentId": m.get("jiraCommentId")})
    return best[1] if best else None


def act_job_close(body):
    """보관된 일감을 어떻게 끝냈는지(마감 사유)와 최종 결과를 적는다. 둘 중 하나만 보내면 그것만 바꾼다."""
    jid = str(body.get("job") or "")
    if not re.match(r"^[A-Za-z0-9._-]+$", jid):
        raise ValueError("작업 id 형식이 아닙니다")
    path = os.path.join(BASE, "archive", "jobs", jid + ".json")
    if not os.path.isfile(path):
        raise ValueError("보관된 작업을 찾지 못했습니다")
    how, res = str(body.get("how") or ""), str(body.get("result") or "")
    if not how and not res:
        raise Refused("마감 사유나 최종 결과를 골라 주세요.")
    if how and how not in CLOSE_HOW:
        raise Refused("마감 사유를 골라 주세요: " + " / ".join(CLOSE_HOW))
    if res and res not in CLOSE_RESULT:
        raise Refused("최종 결과를 골라 주세요: " + " / ".join(CLOSE_RESULT))
    job = json.loads(read_text(path))
    if how.startswith("자동 검증") and not job.get("verify1"):
        raise Refused("검증1 기록이 없는 일감입니다. 다른 사유를 골라 주세요.")
    cur = dict(job.get("closed") or {})
    auto = dict(cur.get("auto") or {})
    if how:
        cur["how"] = how
        auto.pop("how", None)
    if res:
        auto.pop("result", None)
    if auto:
        cur["auto"] = auto
    else:
        cur.pop("auto", None)
    if res:
        if (cur.get("how") or _close_how(job)) in CLOSE_NO_TEST and res != "판정 안 함":
            raise Refused("시험을 안 하고 끝낸 일감은 '판정 안 함'만 적을 수 있습니다. 마감 사유를 먼저 바꿔 주세요.")
        cur.update(result=res, resultAt=now_iso())
    elif cur.get("how") in CLOSE_NO_TEST:
        cur.pop("resultAt", None)
        cur.pop("result", None)  # 시험 안 한 것으로 바꾸면 전에 적은 합격·불합격은 지운다
    if "note" in body:
        cur["note"] = str(body.get("note") or "").strip()[:300]
    cur.setdefault("note", "")
    cur["at"] = now_iso()
    draft = _job_draft(jid, str(job.get("issueKey") or ""))
    if draft:
        cur["draft"] = draft
    job["closed"] = cur
    write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
    _CLOSE["at"] = 0
    audit("job-close", jid, "%s / %s" % (how or "-", res or "-"))
    return {"ok": True, "message": "적었습니다: " + " / ".join(x for x in (how, res) if x)}


_CLOSE_AUTO = {"at": 0, "busy": False, "last": None}


def _iso_dt(text):
    import datetime as _dt
    try:
        d = _dt.datetime.fromisoformat(str(text))
    except (ValueError, TypeError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=KST)


def close_guess(job, siblings, comments, jira):
    """끝난 일감의 마감 사유와 최종 결과를 기록에서 추정한다. 근거가 약하면 비워 둔다.

    siblings: 같은 일감 번호의 다른 작업들. comments: 그 일감에 내가 단 Jira 댓글(읽지 못했으면 None). jira: {status, done}.
    돌려주는 값: {"how": (값, 근거) 또는 None, "result": (값, 근거) 또는 None}
    """
    made = _iso_dt(job.get("createdAt"))
    later = sorted([s for s in siblings if (str(s.get("createdAt") or ""), str(s.get("id"))) > (str(job.get("createdAt") or ""), str(job.get("id")))],
                   key=lambda s: str(s.get("createdAt") or ""))
    nxt = _iso_dt(later[0].get("createdAt")) if later else None
    mine = None
    if comments is not None and made:
        mine = [c["created"] for c in comments if c.get("created") and c["created"] >= made and (nxt is None or c["created"] < nxt)]
    v1 = (job.get("steps") or {}).get("verify1") == "완료"
    direct = ((job.get("verify1") or {}).get("counts") or {}).get("직접 시험") or 0
    said = "내 Jira 댓글(%s)" % min(mine).astimezone(KST).strftime("%m-%d") if mine else ""
    how = None
    if (job.get("steps") or {}).get("verify1") == "검증 제외":
        how = None                                   # 검증 제외는 이미 '시험 안 함'으로 본다
    elif v1 and mine:
        how = ("자동 검증 + 직접 시험", "검증1 기록 있음(직접 시험 대상 %d건), %s 있음" % (direct, said)) if direct \
            else ("자동 검증만", "검증1 기록 있음, 직접 시험 대상 0건")
    elif v1:
        how = ("자동 검증만", "검증1 기록 있음, 이 커밋 기간에 내 Jira 댓글 없음") if mine is not None else None
    elif mine:
        how = ("직접 시험만", "검증1 기록 없음, %s 있음" % said)
    elif mine is not None and later:
        how = ("다른 커밋으로 대체", "검증1 기록·내 댓글 없음, 같은 일감의 뒤 커밋 %s 있음" % str(later[0].get("sha") or "")[:8])
    elif mine is not None and skip_suggest(job):
        how = ("시험 안 함", skip_suggest(job))
    cur_how = _close_how(job) or (how[0] if how else None)
    result = None
    if cur_how in CLOSE_NO_TEST:
        result = None                                # '판정 안 함'으로 정해져 있다
    elif cur_how and mine and not later and (jira or {}).get("done"):
        result = ("합격", "%s 있음, Jira %s, 이 일감의 마지막 커밋" % (said, (jira or {}).get("status") or "완료"))
    return {"how": how, "result": result}


def close_auto(dry=False):
    """마감 사유·최종 결과가 빈 보관 일감을 기록으로 채운다. 사람이 고른 값은 건드리지 않는다. Jira 는 읽기만 한다.
    채운 값에는 closed.auto 에 근거를 남긴다. dry 면 쓰지 않고 무엇을 채울지만 돌려준다."""
    import glob as _glob
    jobs, by = [], {}
    for box in ("queue", os.path.join("archive", "jobs")):
        for path in _glob.glob(os.path.join(BASE, box, "*.json")):
            try:
                job = json.loads(read_text(path))
            except Exception:
                continue
            jobs.append((box, path, job))
            by.setdefault(str(job.get("issueKey") or ""), []).append(job)
    todo = [(p, j) for b, p, j in jobs if b != "queue" and not (_close_how(j) and _close_result(j))]
    keys = sorted(set(str(j.get("issueKey")) for _, j in todo if re.fullmatch(r"[A-Z][A-Z0-9]+-\d+", str(j.get("issueKey") or ""))))
    try:
        status = _query_issue_status(keys) if keys else {}
    except Exception:
        status = {}
    comments, out = {}, []
    for path, job in todo:
        key = str(job.get("issueKey") or "")
        if key in keys and key not in comments:
            try:
                comments[key] = jira_my_comments(key)
            except Exception:
                comments[key] = None
        g = close_guess(job, [s for s in by.get(key, []) if s.get("id") != job.get("id")] if key else [], comments.get(key), status.get(key))
        fill = {}
        if g["how"] and not _close_how(job):
            fill["how"] = g["how"]
        if g["result"] and not _close_result(job):
            fill["result"] = g["result"]
        out.append({"id": job.get("id"), "issueKey": key, "sha": str(job.get("sha") or "")[:8],
                    "how": fill.get("how"), "result": fill.get("result")})
        if dry or not fill:
            continue
        job = json.loads(read_text(path))              # 그 사이 바뀐 내용을 덮지 않게 다시 읽는다
        cur = dict(job.get("closed") or {})
        auto = dict(cur.get("auto") or {})
        for field, (val, why) in fill.items():
            if cur.get(field):
                continue
            cur[field] = val
            auto[field] = why
        cur.update(auto=auto, at=now_iso())
        cur.setdefault("note", "")
        job["closed"] = cur
        write_atomic(path, json.dumps(job, ensure_ascii=False, indent=2) + "\n")
        audit("job-close-auto", str(job.get("id")), " / ".join("%s=%s" % (f, v[0]) for f, v in fill.items()))
    _CLOSE["at"] = 0
    return out


def act_job_close_auto(body):
    rows = close_auto()
    n = sum(1 for r in rows if r["how"] or r["result"])
    return {"ok": True, "message": "빈 일감 %d건 중 %d건을 기록으로 채웠습니다. 나머지는 근거가 부족해 비워 뒀습니다." % (len(rows), n)}


def _close_auto_kick():
    """6시간에 한 번, 뒤에서 빈 마감 기록을 채운다."""
    import threading
    if _CLOSE_AUTO["busy"] or time.time() - _CLOSE_AUTO["at"] < 6 * 3600:
        return
    _CLOSE_AUTO["busy"] = True

    def run():
        try:
            close_auto()
        except Exception:
            pass
        finally:
            _CLOSE_AUTO.update(at=time.time(), busy=False)
    threading.Thread(target=run, daemon=True).start()


def close_info():
    """보관된 일감의 마감 사유 건수와, 아직 안 고른 일감. 공유 폴더를 매번 읽지 않게 60초 동안 기억한다."""
    if time.time() - _CLOSE["at"] < 60:
        return _CLOSE
    rows, stats, root = [], dict((k, 0) for k in CLOSE_HOW + ("사유 없음",)), os.path.join(BASE, "archive", "jobs")
    results = dict((k, 0) for k in CLOSE_RESULT + ("결과 없음",))
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            job = json.loads(read_text(os.path.join(root, n)))
        except Exception:
            continue
        how, res = _close_how(job), _close_result(job)
        stats[how or "사유 없음"] += 1
        results[res or "결과 없음"] += 1
        auto = (job.get("closed") or {}).get("auto") or {}
        if how and res and not auto:
            continue
        title = ((job.get("commits") or [{}])[0].get("title") or "")[:60]
        rows.append({"id": n[:-5], "issueKey": job.get("issueKey"), "sha": (job.get("sha") or "")[:8], "title": title,
                     "why": job.get("removedWhy"), "at": (job.get("removedAt") or "")[:10], "v1": bool(job.get("verify1")),
                     "suggest": skip_suggest(job), "how": how, "result": res, "auto": auto,
                     "filled": bool(how and res)})
    rows.sort(key=lambda r: r["at"], reverse=True)
    _CLOSE.update(at=time.time(), rows=rows, stats=stats, results=results)
    return _CLOSE


_HLOCK = {"at": 0, "rows": []}
LOGIN_WARN_DAYS = 7


def claude_logins():
    """검증 실행기가 적어 둔 PC 별 Claude 로그인 상태(status\\claude_login_<PC>.json). 무인 검증은 PC 에 저장된 로그인으로
    도는데 만료일이 있다. 끝났거나 LOGIN_WARN_DAYS 일 안에 끝나는 PC 만 warn 으로 표시한다. 토큰으로 도는 PC 는 해당 없음."""
    import glob as _glob
    rows = []
    for path in sorted(_glob.glob(os.path.join(BASE, "status", "claude_login_*.json"))):
        try:
            d = json.loads(read_text(path))
        except Exception:
            continue
        row = {"host": d.get("host"), "at": d.get("at"), "token": d.get("token") != "없음", "expiresAt": d.get("expiresAt"),
               "loggedIn": d.get("loggedIn"), "daysLeft": None, "warn": ""}
        if not row["token"]:
            # loginExpiresAt 은 "끝나는 기간"의 늦은 쪽이다. 이른 쪽(실행기가 적은 earliest, 없으면 3일 앞)부터 끊길 수 있다.
            end = early = None
            try:
                end = datetime.fromisoformat(str(d.get("expiresAt")))
                early = datetime.fromisoformat(str(d.get("earliest"))) if d.get("earliest") else end - timedelta(days=3)
                left = (early - datetime.now(early.tzinfo)).total_seconds() / 86400
                row["daysLeft"] = int(left) if left >= 0 else -1
                row["earliest"] = early.isoformat()
            except (ValueError, TypeError):
                end = early = None
            if d.get("loggedIn") is False:
                row["warn"] = "Claude 로그인 없음. 이 PC 에서는 검증이 시작하지 못함"
            elif end and datetime.now(end.tzinfo) >= end:
                row["warn"] = "Claude 로그인이 %s 에 끝남. 이 PC 에서는 검증이 시작하지 못함" % str(d.get("expiresAt"))[:10]
            elif early and row["daysLeft"] < 0:
                row["warn"] = "Claude 로그인이 끝나는 기간에 들어섬(%s 부터, 늦어도 %s). 언제든 이 PC 에서 검증이 시작하지 못할 수 있음" % (
                    early.isoformat()[:10], str(d.get("expiresAt"))[:10])
            elif early and row["daysLeft"] <= LOGIN_WARN_DAYS:
                row["warn"] = "Claude 로그인이 빠르면 %d일 뒤(%s), 늦어도 %s 에 끝남. 그 뒤에는 이 PC 에서 검증이 시작하지 못함" % (
                    row["daysLeft"], early.isoformat()[:10], str(d.get("expiresAt"))[:10])
        rows.append(row)
    return rows


def harness_locks():
    """하네스가 잡고 있는 장비 잠금(status\\verify_trigger_v1_<묶음>.lock 가운데 step 이 harness 인 것).
    검증 실행기와 같은 기준으로 390분 넘게 갱신이 없으면 죽은 것으로 보고 뺀다. 20초 동안 기억한다."""
    if time.time() - _HLOCK["at"] < 20:
        return _HLOCK["rows"]
    import glob as _glob
    rows = []
    for p in sorted(_glob.glob(os.path.join(BASE, "status", "verify_trigger_v1_*.lock"))):
        try:
            cur = json.loads(read_text(p))
        except Exception:
            continue                      # 갱신하는 순간이면 다음에 다시 읽는다
        if not isinstance(cur, dict) or cur.get("step") != "harness":
            continue
        try:
            age = (datetime.now().astimezone() - datetime.fromisoformat(str(cur.get("at")))).total_seconds() / 60
        except Exception:
            age = None
        if age is not None and age > 390:
            continue
        rows.append({"group": os.path.basename(p)[len("verify_trigger_v1_"):-len(".lock")], "device": str(cur.get("device") or ""),
                     "host": str(cur.get("host") or ""), "startedAt": str(cur.get("startedAt") or cur.get("at") or ""),
                     "at": str(cur.get("at") or ""), "note": str(cur.get("note") or "")[:80],
                     "quiet": bool(age is not None and age > 25)})
    _HLOCK.update(at=time.time(), rows=rows)
    return rows


def _job_row_request(row, job):
    """시작 요청 상태와, 사람이 봐야 하는 검증 결과를 줄에 붙인다."""
    st1 = (job.get("steps") or {}).get("verify1")
    if st1 == "검증 제외":
        row["skipped"] = (job.get("verifySkip") or {}).get("why") or ""
    elif st1 == "대기" and (job.get("steps") or {}).get("tc") == "완료":
        row["canSkip"] = True
        sg = skip_suggest(job)
        if sg:
            row["skipSuggest"] = sg
    issues = _open_issues(job)
    if issues and (job.get("verifyAck") or {}).get("for") != _ack_key(job):
        # 실패·반박이 남았는데 초안이 이미 보관돼 있다고 끝남으로 넘기지 않는다.
        row["now"] = "검증 결과 확인 필요"
        row["needAck"] = issues
    elif issues:
        ack = job.get("verifyAck") or {}
        if ack.get("verdict") in ACK_VERDICTS:
            row["ackVerdict"] = {"verdict": ack["verdict"], "note": ack.get("note") or ""}
        else:
            row["needVerdict"] = issues
    req = job.get("verifyRequest") or {}
    label = REQ_LABEL.get(req.get("step"), "")
    if req.get("state") == "요청됨":
        row["now"] = "%s 요청됨 (%s, 대기)" % (label, req.get("device") or "장비 미지정")
    elif req.get("state") == "멈춤" and (job.get("steps") or {}).get(req.get("step")) != "완료":
        row["now"] = "%s 멈춤" % label
    if req.get("state") in ("요청됨", "시작함", "멈춤"):
        row["request"] = {"step": req.get("step"), "state": req.get("state"), "at": req.get("at"),
                          "device": req.get("device"),
                          "why": str(req.get("why") or req.get("waiting") or "")[:400]}
    ex = job.get("verifyExtra") or {}
    if ex.get("device") and ex.get("state") in ("요청됨", "시작함", "멈춤", "끝남"):
        row["extra"] = {"device": ex.get("device"), "state": ex.get("state"), "at": ex.get("at"),
                        "why": str(ex.get("why") or ex.get("waiting") or "")[:400]}
    runs = job.get("verify1Runs") or {}
    if runs:
        row["extraRuns"] = dict((d, {"counts": (v or {}).get("counts"), "fw": (v or {}).get("fw"), "at": (v or {}).get("at")}) for d, v in runs.items())
        if (job.get("steps") or {}).get("verify1") == "완료":
            row["deviceDiff"] = device_diff(str(job.get("id")), runs)
    if (job.get("steps") or {}).get("verify1") in ("완료", "진행 중") and not _extra_busy(job):
        # 본 장비만 돌린 공통 변경 일감: 둘째 장비를 나중에 따로 돌릴 수 있게 알려 준다.
        pk2 = device_pick(job, _verify_devices(job)) or {}
        prim = str((job.get("verify1") or {}).get("device") or (job.get("verifyRequest") or {}).get("device") or "")
        cand = [d for d in (pk2.get("device"), pk2.get("also")) if d and d != prim and d not in runs] if pk2.get("also") else []
        if cand and prim and not _device_blocked(cand[0]):
            row["extraSuggest"] = cand[0]
    can = _can_start(job)
    if can == "verify1" and _verify1_scope(str(job.get("id"))) == 0:
        can = None
        if row["now"].startswith("검증1"):
            row["now"] = "검증1 대상 없음"
    row["devices"] = _verify_devices(job)
    if not row["devices"]:
        can = None
    if job.get("fwSha"):
        row["fwAlt"] = {"sha6": str(job["fwSha"])[:6], "chosen": True}
    elif can == "verify1" and _firmware_ready(job) is False and _xvd_alt_build(job):
        # 이 커밋의 빌드는 없지만, 이 커밋을 포함하는 같은 브랜치의 뒤 빌드가 있다. 그 빌드로 시작할 수 있다.
        row["fwAlt"] = dict(_xvd_alt_build(job), chosen=False)
    if can == "verify1" and _firmware_ready(job) is False and (job.get("fwSha") or not row.get("fwAlt")):
        # 이미지가 없으면 눌러도 무인 실행이 바로 멈춘다. 버튼 대신 기다리는 이유를 보여준다.
        can = None
        row["now"] = "검증1 빌드 대기"
        why = FW_WAIT_MSG % str(job.get("sha") or "")[:6]
        product = _build_product(job)
        st = _build_state(str(job.get("branch") or "")) if product else None
        if st and st.get("sha") != job.get("sha"):
            st = None
        if st and st.get("running"):
            row["now"] = "검증1 빌드 중"
            why = "%s 에 빌드를 시작했습니다(%s). 보통 30~40분 걸립니다. 이미지가 생기면 시작 버튼이 나옵니다." % (
                str(st.get("at") or "")[11:16], st.get("product"))
        else:
            if st:
                why = "%s 에 시작한 빌드가 끝났는데(종료 코드 %s) 이미지가 아직 없습니다. 로그: %s" % (
                    str(st.get("at") or "")[11:16], "모름" if st.get("exit") is None else st.get("exit"), st.get("log"))
            if product:
                row["canBuild"] = product
        row["request"] = {"step": "verify1", "state": row["now"][4:], "at": None, "device": None, "why": why}
    if can == "verify2" and _verify2_empty(job):
        can = None
        row["now"] = "검증2 대상 없음"
        row["request"] = {"step": "verify2", "state": "대상 없음", "at": None, "device": None, "why": V2_NONE_MSG}
    if can == "verify1":
        blocked = dict((d, _device_blocked(d)) for d in row["devices"])
        try:
            hl = dict((h["device"], h["startedAt"][11:16]) for h in harness_locks())
            row["deviceHarness"] = dict((d, hl[d]) for d in row["devices"] if d in hl)
        except Exception:
            row["deviceHarness"] = {}
        row["deviceBlocked"] = dict((d, w) for d, w in blocked.items() if w)
        pk = device_pick(job, row["devices"])
        if pk:
            if blocked.get(pk["device"]):
                # 추천 장비가 지금 안 되면 되는 장비 중 첫째를 차선으로 알려준다.
                alt = [d for d in row["devices"] if not blocked.get(d)]
                pk = dict(pk, alt=alt[0] if alt else None)
            row["devicePick"] = pk
    row["canStart"] = can
    return row


def _role_agents(rows):
    """단계 담당 캐릭터(리뷰·TC, 검증1, 검증2, 커밋 빌드)의 상태. 현황판 줄에서 계산한다."""
    def keys(rs):
        ks = [str(r.get("issueKey") or r.get("id")) for r in rs]
        return ", ".join(ks[:3]) + (" 외 %d건" % (len(ks) - 3) if len(ks) > 3 else "")

    def agent(running, stopped, queued, idle, run_text):
        parts = []
        if running:
            parts.append(run_text)
        if stopped:
            parts.append("멈춤 %d건(%s)" % (len(stopped), keys(stopped)))
        for label, rs in queued:
            if rs:
                parts.append("%s %d건(%s)" % (label, len(rs), keys(rs)))
        state = "작업 중" if running else ("확인 필요" if stopped else "대기")
        return {"state": state, "doing": (" · ".join(parts) or idle)[:200], "updatedAt": now_iso(),
                "done": None, "unit": None, "pc": "company"}

    live = [r for r in rows if not r.get("done")]
    step = lambda r, k: (r.get("steps") or {}).get(k)
    req = lambda r: r.get("request") or {}
    out = {}
    rv_run = [r for r in live if step(r, "review") == "진행 중" or step(r, "tc") == "진행 중"]
    rv_wait = [r for r in live if step(r, "review") == "대기"]
    out["r_review"] = agent(rv_run, [r for r in live if step(r, "review") == "실패"], [("리뷰 대기", rv_wait)],
                            "기다리는 커밋 없음", "리뷰·TC 작성 중: %s" % keys(rv_run))
    for aid, st, label in (("r_v1", "verify1", "검증1"), ("r_v2", "verify2", "검증2")):
        run = [r for r in live if step(r, st) == "진행 중"]
        stopped = [r for r in live if req(r).get("step") == st and req(r).get("state") == "멈춤"]
        asked = [r for r in live if req(r).get("step") == st and req(r).get("state") == "요청됨"]
        ready = [r for r in live if r.get("canStart") == st]
        text = ""
        if run:
            r = run[0]
            dev = req(r).get("device")
            text = "%s %s 진행 중%s" % (keys(run), label, " (%s)" % dev if dev and st == "verify1" else "")
        out[aid] = agent(run, stopped, [("요청됨", asked), ("시작 버튼 대기", [r for r in ready if r not in stopped])],
                         "돌릴 %s 없음" % label, text)
    b_run = [r for r in live if r.get("now") == "검증1 빌드 중"]
    b_wait = [r for r in live if r.get("now") == "검증1 빌드 대기"]
    out["r_build"] = agent(b_run, [], [("빌드 대기", b_wait)], "빌드를 기다리는 일감 없음", "빌드 중: %s" % keys(b_run))
    return out


def load_pipeline(out):
    """queue\\*.json 을 읽어 단계별 대기 건수를 세고, 제품 캐릭터(office_config.json 의 pipeline)에 붙인다."""
    import glob
    counts = dict((k, 0) for k in PIPE_STAGES)
    per = {}
    rows = []
    for path in glob.glob(os.path.join(BASE, "queue", "*.json")):
        try:
            job = json.loads(read_text(path))
            stage = _job_stage(job)
        except Exception:
            continue
        counts[stage] += 1
        per.setdefault(str(job.get("config") or ""), []).append((stage, job.get("issueKey") or "일감 없음"))
        try:
            row = _job_row_request(_job_row(job), job)
            row["_path"] = path
            row["_reviewing"] = (job.get("steps") or {}).get("review") in ("대기", "진행 중")
            # keep: 사람이 되돌려 놓은 일감. 검증1 이 끝날 때까지는 Jira 가 완료여도 지우지 않는다.
            row["_keep"] = bool(job.get("keep")) and (job.get("steps") or {}).get("verify1") != "완료"
            rows.append(row)
        except Exception:
            pass
    out["pipeline"] = counts
    rows.sort(key=lambda r: str(r.get("createdAt") or ""), reverse=True)
    status = _issue_status([r["issueKey"] for r in rows if r.get("issueKey")])
    for r in rows:
        js = status.get(r.get("issueKey")) or {}
        r["jiraStatus"] = js.get("status")
        # Jira 가 완료여도 검증에서 실패·반박이 나왔거나 확인이 필요한 줄은 남긴다. 마지막 단계까지 끝나면 숨긴다.
        # 검증2 까지 끝난 뒤의 실패·반박은 needAck(확인함을 누르기 전까지 남음)로 다룬다.
        # 검증1 에 실패가 있는데 검증2 가 아직이면 남긴다.
        v1bad = (((r.get("verify1") or {}).get("counts") or {}).get("실패")
                 or ((r.get("verify1") or {}).get("counts") or {}).get("확인 필요"))
        bad = ((v1bad and (r.get("steps") or {}).get("verify2") != "완료") or r.get("now") == "확인 필요"
               or (r.get("request") or {}).get("state") in ("요청됨", "시작함", "멈춤")
               or (r.get("extra") or {}).get("state") in ("요청됨", "시작함")
               or r.get("needAck") or r.get("_keep"))
        r["done"] = str(r.get("now") or "").startswith("끝남") or (bool(js.get("done")) and not bad)
        # Jira 에서 완료된 일감은 현황판에서 자동으로 지운다(archive\\jobs 로 옮김). 실패·반박·확인 필요가 남았거나
        # 검증 요청·리뷰가 도는 중이면 남긴다. 그런 줄은 확인함을 누르거나 끝난 뒤 다음 갱신 때 지워진다.
        if js.get("done") and r.get("regress"):
            try:
                if regress_auto(r["id"]):
                    j2 = (json.loads(read_text(r["_path"])).get("regress") or {})
                    r["regress"].update(approved=j2.get("approved"), by=j2.get("approvedBy"))
            except Exception as e:
                audit("regress-auto-fail", r.get("id") or "", "%s: %s" % (type(e).__name__, e))
        if js.get("done") and not bad and not r.get("_reviewing"):
            try:
                _archive_job(r["_path"], json.loads(read_text(r["_path"])), "Jira 완료(%s) 자동 삭제" % js.get("status"))
                r["_archived"] = True
            except Exception:
                pass
    rows = [r for r in rows if not r.get("_archived")]
    for r in rows:
        r.pop("_path", None)
        r.pop("_reviewing", None)
        r.pop("_keep", None)
    try:
        out["agents"].update(_role_agents(rows))
    except Exception:
        pass
    # 진행 중인 줄은 전부, 끝난 줄은 최근 것만 보낸다.
    out["jobs"] = [r for r in rows if not r["done"]][:60] + [r for r in rows if r["done"]][:30]
    try:
        out["harnessLocks"] = harness_locks()
        out["logins"] = claude_logins()
    except Exception:
        out["harnessLocks"] = []
    try:
        ci = close_info()
        out["closePending"], out["closeStats"], out["closeResults"] = ci["rows"], ci["stats"], ci["results"]
    except Exception:
        out["closePending"], out["closeStats"], out["closeResults"] = [], {}, {}
    try:
        out["ackStats"] = ack_stats()
    except Exception:
        out["ackStats"] = {}
    try:
        out["regressArchived"] = regress_archived()
    except Exception:
        out["regressArchived"] = []
    try:
        out["xvdRegress"] = xvd_regress_info()
    except Exception:
        out["xvdRegress"] = []
    try:
        mapping = json.loads(read_text(os.path.join(HERE, "office_config.json"))).get("pipeline") or {}
    except Exception:
        mapping = {}
    watched = {}  # config -> 감시 중인 브랜치
    try:
        for t in json.loads(read_text(os.path.join(HERE, "watch_targets.json"))).get("targets") or []:
            if t.get("enabled", True):
                watched.setdefault(str(t.get("config") or ""), []).append(str(t.get("branch")))
    except Exception:
        pass
    for config, agent_id in mapping.items():
        if str(config).startswith("_"):
            continue  # 설명용 키
        jobs = per.get(config) or []
        open_jobs = [j for j in jobs if j[0] != "끝남"]
        parts = []
        for stage in PIPE_STAGES[:-1]:
            keys = [k for st, k in open_jobs if st == stage]
            if keys:
                parts.append("%s %d건(%s)" % (stage, len(keys), ", ".join(keys[:3]) + (" 외" if len(keys) > 3 else "")))
        if any(st == "확인 필요" for st, _ in open_jobs):
            state = "확인 필요"
        elif any(st == "리뷰 중" for st, _ in open_jobs):
            state = "작업 중"
        else:
            state = "대기"
        doing = " · ".join(parts) if parts else "기다리는 작업 없음 (끝난 작업 %d건)" % len(jobs)
        if watched.get(config):
            doing += " · 감시 브랜치 " + ", ".join(watched[config][:4])
        else:
            doing += " · 감시 중인 브랜치 없음"
        out["agents"][str(agent_id)] = {"state": state, "doing": doing[:200], "updatedAt": now_iso(),
                                        "done": None, "unit": None, "pc": "company"}


def _read_totals(path):
    """평가액 기록(date,basis,krw,usd,recordedAt)을 날짜순으로 읽는다. 없거나 깨졌으면 빈 목록."""
    if not path or not os.path.exists(path):
        return []
    import csv
    rows = []
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.reader(f):
                if len(r) >= 5 and r[0] != "date":
                    rows.append([r[0], r[1], int(float(r[2])), float(r[3]), r[4]])
    except Exception:
        return []
    rows.sort(key=lambda r: r[0])
    return rows


def _totals_diff(rows, day, show_amount):
    """day 의 기록과 그 직전 기록의 차이를 한 줄로 만든다."""
    cur = [r for r in rows if r[0] == day]
    prev = [r for r in rows if r[0] < day]
    if not cur or not prev:
        return "직전 기록이 없어 차이는 다음 기록부터 나옵니다"
    c, p = cur[0], prev[-1]
    parts = []
    for label, i, unit, fmt in (("원화 계좌", 2, "원", "+,d"), ("해외", 3, "달러", "+,.2f")):
        d = c[i] - p[i]
        pct = (" (%+.2f%%)" % (d / p[i] * 100)) if p[i] else ""
        if show_amount:
            parts.append("%s %s%s%s" % (label, format(d, fmt), unit, pct))
        else:
            parts.append("%s %s" % (label, pct.strip(" ()") or "변동 없음"))
    return "직전 기록(%s) 대비 " % p[0][5:] + ", ".join(parts)


def load_local_checks(out):
    """이 PC에서 도는 예약 작업이 '날짜가 들어간 파일·폴더'를 남겼는지 보고 캐릭터 상태를 정한다.

    office_config.json 의 localChecks 항목 하나가 캐릭터 하나다.
      path  : {date} 자리에 YYYY-MM-DD 가 들어가는 경로
      days  : 도는 요일 (0=월 ... 6=일)
      due   : 이 시각이 지나면 그날 것이 있어야 한다 ("HH:MM")
    결과는 화면에만 쓰고 공유 폴더에는 저장하지 않는다. 파일 내용은 읽지 않고 있는지와 수정 시각만 본다.
    """
    import datetime as _dt
    try:
        conf = json.loads(read_text(os.path.join(HERE, "office_config.json")))
    except Exception:
        return
    now = _dt.datetime.now()
    todo = {"done": 0, "total": 0, "late": 0}
    out["todo"] = todo
    seen = set()  # 같은 id 가 두 번 나오면 한 캐릭터로 합친다
    for idx, c in enumerate(conf.get("localChecks") or []):
        try:
            links = [{"label": str(k.get("label"))[:30], "url": str(k.get("url"))}
                     for k in c.get("links") or [] if str(k.get("url", "")).startswith("https://")]
            if c.get("path"):
                links.append({"label": str(c.get("openLabel") or "결과 폴더 열기")[:30], "open": str(c["id"]), "n": idx})
            if c.get("kind") == "totals":
                # 할 일이 아니라 보기 전용 캐릭터: 평가액 기록의 마지막 줄과 그 직전 줄을 보여준다.
                rows = _read_totals(c.get("totals"))
                if rows:
                    last = rows[-1]
                    doing = "마지막 기록 %s (시트 기준일 %s) · %s" % (
                        last[4][5:16], last[1], _totals_diff(rows, last[0], bool(c.get("showAmount", True))))
                    updated = last[4].replace(" ", "T")
                else:
                    doing, updated = "평가액 기록이 아직 없습니다. 평일 07:45 시트 갱신이 끝나면 생깁니다.", None
                out["agents"][str(c["id"])] = {"state": "대기", "doing": doing[:200], "updatedAt": updated,
                                               "done": None, "unit": None, "pc": "company", "links": links, "today": "none"}
                continue
            hh, mm = [int(x) for x in str(c.get("due", "00:00")).split(":")]
            days = c.get("days") or [0, 1, 2, 3, 4]
            target = None
            for back in range(0, 15):
                d = (now - _dt.timedelta(days=back)).date()
                if d.weekday() in days and _dt.datetime(d.year, d.month, d.day, hh, mm) <= now:
                    target = d
                    break
            if target is None:
                continue
            path = str(c["path"]).replace("{date}", target.isoformat())
            totals = _read_totals(c.get("totals"))
            if totals and totals[0][0] <= target.isoformat():
                # 완료 기록이 있는 작업: 그날 기록이 있어야 끝까지 된 것이다.
                row = [r for r in totals if r[0] == target.isoformat()]
                if row:
                    state = "대기"
                    doing = "%s 분 반영 완료 (%s)" % (target.isoformat(), row[0][4][5:16])
                    diff = _totals_diff(totals, target.isoformat(), bool(c.get("showAmount", True)))
                    if diff:
                        doing += " · " + diff
                    updated = now.astimezone().isoformat(timespec="seconds")
                elif os.path.exists(path):
                    state, doing = "확인 필요", "%s 분은 시작했지만 완료 기록이 없습니다. 반영이나 검증이 실패했을 수 있습니다." % target.isoformat()
                    updated = now.astimezone().isoformat(timespec="seconds")
                else:
                    state, doing = "확인 필요", "%s 분이 없습니다. %s 까지 끝나야 합니다." % (target.isoformat(), c.get("due"))
                    updated = now.astimezone().isoformat(timespec="seconds")
            elif os.path.exists(path):
                when = _dt.datetime.fromtimestamp(os.path.getmtime(path))
                state, doing = "대기", "%s 분 완료 (%s)" % (target.isoformat(), when.strftime("%m-%d %H:%M"))
                updated = when.astimezone().isoformat(timespec="seconds")
            else:
                state, doing = "확인 필요", "%s 분이 없습니다. %s 까지 만들어져야 합니다." % (target.isoformat(), c.get("due"))
                updated = now.astimezone().isoformat(timespec="seconds")
            if state == "확인 필요" and totals:
                # 오늘 것이 안 됐어도 마지막으로 남은 평가액 기록과 그 직전 대비는 보여준다.
                last = totals[-1]
                doing += " · 마지막 기록 %s (시트 기준일 %s) · %s" % (
                    last[4][5:16], last[1], _totals_diff(totals, last[0], bool(c.get("showAmount", True))))
            if c.get("totals") and not (totals and totals[0][0] <= target.isoformat()):
                # 평가액 기록이 아직 이 날짜까지 쌓이지 않았다. 왜 차이가 안 보이는지 화면에 적는다.
                doing += " · 전일 대비는 아직 없음: 평가액 기록이 %s" % (
                    "%d건(%s부터)뿐이라 다음 평일 07:45 실행 뒤부터 나옵니다" % (len(totals), totals[0][0][5:]) if totals else "없습니다")
            if c.get("note"):
                doing += " · " + str(c["note"])
            # 오늘 할 일인지, 했는지.
            today = "none"
            if now.weekday() in days and c.get("todo", True):
                tday = now.date().isoformat()
                did = os.path.exists(str(c["path"]).replace("{date}", tday))
                if did and totals and totals[0][0] <= tday:
                    did = any(r[0] == tday for r in totals)
                today = "done" if did else ("pending" if now < _dt.datetime(now.year, now.month, now.day, hh, mm) else "late")
                todo["total"] += 1
                todo["done"] += 1 if did else 0
                todo["late"] += 1 if today == "late" else 0
            new = {"state": state, "doing": doing[:320], "updatedAt": updated,
                   "done": None, "unit": None, "pc": "company", "links": links, "today": today}
            old = out["agents"].get(str(c["id"])) if str(c["id"]) in seen else None
            if old:
                # 한 캐릭터가 맡은 작업이 여럿: 하나라도 안 됐으면 '확인 필요', 설명은 작업마다 한 줄.
                rank = {"none": 0, "done": 1, "pending": 2, "late": 3}
                if STATE_RANK[old["state"]] > STATE_RANK[state]:
                    new["state"] = old["state"]
                new["doing"] = old["doing"] + "\n" + new["doing"]
                new["links"] = old["links"] + links
                if rank[old["today"]] > rank[today]:
                    new["today"] = old["today"]
                new["updatedAt"] = max(str(old["updatedAt"] or ""), str(updated or "")) or None
            seen.add(str(c["id"]))
            out["agents"][str(c["id"])] = new
        except Exception:
            continue


_EXT_CACHE = {"at": 0.0, "url": None, "info": None, "agents": {}}


def load_external(out):
    """회사 밖 PC(집)의 상태를 주소 하나에서 읽어 합친다. office_config.json 의 external.url 이 비어 있으면 아무것도 안 한다.

    받는 형식은 status 폴더의 company.json 과 같다: {"heartbeatAt": "...", "agents": [{"id","state","doing","updatedAt"}]}
    받은 내용은 남이 쓴 자료로 취급한다. 설정에 있는 external.group 의 캐릭터 id 만, 정해진 항목만 받는다.
    회사 폴더에는 저장하지 않는다(메모리에만 60초 둔다).
    """
    import time
    import urllib.request
    try:
        conf = json.loads(read_text(os.path.join(HERE, "office_config.json")))
    except Exception:
        return
    ext = conf.get("external") or {}
    url = str(ext.get("url") or "").strip()
    if not url:
        return
    pc = "home"
    allowed = set(a["id"] for a in conf.get("agents", []) if a.get("group") == ext.get("group", "personal"))
    c = _EXT_CACHE
    if c["url"] != url or time.time() - c["at"] > 60:
        info = {"present": False, "heartbeatAt": None, "ageMinutes": None, "stale": True, "error": None}
        agents = {}
        try:
            if not (url.startswith("https://") or url.startswith("http://127.0.0.1:")):
                raise ValueError("https 주소만 허용")
            req = urllib.request.Request(url, headers={"User-Agent": "qa-office", "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=5) as r:
                raw = r.read(65537)
            if len(raw) > 65536:
                raise ValueError("응답이 너무 큼")
            data = json.loads(raw.decode("utf-8-sig"))
            info["present"] = True
            info["heartbeatAt"] = data.get("heartbeatAt")
            age = minutes_since(info["heartbeatAt"])
            info["ageMinutes"] = None if age is None else round(age, 1)
            info["stale"] = age is None or age > STALE_MINUTES
            if not info["stale"]:
                for a in data.get("agents") or []:
                    if not isinstance(a, dict) or str(a.get("id")) not in allowed:
                        continue
                    state = a.get("state") if a.get("state") in STATE_RANK else "대기"
                    agents[str(a["id"])] = {
                        "state": state,
                        # 세부 내용을 회사 화면에 띄울지는 설정으로 정한다. 기본은 상태만.
                        "doing": str(a.get("doing") or "")[:200] if ext.get("showDoing") else "",
                        "updatedAt": str(a.get("updatedAt") or "")[:40] or None,
                        "done": None, "unit": None, "pc": pc}
        except Exception as e:
            info["error"] = "%s: %s" % (type(e).__name__, e)
        c.update({"at": time.time(), "url": url, "info": info, "agents": agents})
    out["pcs"][pc] = c["info"]
    out["agents"].update(c["agents"])


_SIG = {"at": 0.0, "busy": False, "res": None}


def _fetch_signals(sig):
    """웹앱에 물어 슈퍼트렌드 전환(BUY/SELL) 종목만 뽑는다. 평단·현재가 같은 나머지 값은 버린다."""
    import time
    import urllib.request
    import uuid
    try:
        url = str(sig.get("url") or "")
        if not url.startswith("https://script.google.com/"):
            raise ValueError("script.google.com 주소만 허용")
        try:
            with open(str(sig.get("tokenFile") or ""), encoding="utf-8-sig") as f:
                token = f.read().strip()
        except OSError:
            token = ""
        if not token:
            _SIG["res"] = {"last": "매매 신호(슈퍼트렌드 전환): 토큰 파일이 없어 읽지 않음", "lastLines": []}
            return
        nonce = uuid.uuid4().hex
        req = urllib.request.Request(url, data=json.dumps({"token": token, "nonce": nonce}).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "User-Agent": "qa-office"})
        with urllib.request.urlopen(req, timeout=45) as r:
            raw = r.read(2000001)
        if len(raw) > 2000000:
            raise ValueError("응답이 너무 큼")
        data = json.loads(raw.decode("utf-8-sig"))
        if data.get("ok") is False:
            raise ValueError("웹앱이 거절: %s" % str(data.get("error"))[:40])
        if data.get("nonce") != nonce:
            raise ValueError("응답 확인값이 다름")
        lines, counts, total = [], [], {"BUY": 0, "SELL": 0}
        for label, key, day in (("일봉", "stDaily", "date"), ("주봉", "stTurn", "week")):
            for side in ("BUY", "SELL"):
                items = [x for x in data.get(key) or [] if isinstance(x, dict) and x.get("signal") == side]
                counts.append("%s %s %d" % (label, side, len(items)))
                total[side] += len(items)
                if items:
                    names = ["%s(%s)" % (str(x.get("name") or x.get("code") or "?")[:20], str(x.get(day) or "")[5:10]) for x in items[:8]]
                    lines.append("%s %s: %s%s" % (label, side, ", ".join(names), " 외 %d" % (len(items) - 8) if len(items) > 8 else ""))
        _SIG["res"] = {"last": "슈퍼트렌드 전환 (%s 확인, 시트 계산값) · %s" % (time.strftime("%H:%M"), " · ".join(counts)),
                       "lastLines": lines,
                       # 아바타 머리 위 말풍선. 신호가 하나도 없으면 띄우지 않는다.
                       "bubble": " · ".join("%s %d" % (k, total[k]) for k in ("BUY", "SELL") if total[k])}
    except Exception as e:
        old = _SIG.get("res") or {}
        why = ("%s: %s" % (type(e).__name__, e))[:120]
        if getattr(e, "code", None) in (401, 403):
            why = "웹앱이 구글 로그인을 요구함. 배포의 액세스 권한이 '모든 사용자'가 아니면 이 PC에서는 못 읽습니다"
        _SIG["res"] = {"last": "매매 신호를 읽지 못함 (%s) %s" % (time.strftime("%H:%M"), why),
                       "lastLines": old.get("lastLines") or [], "bubble": old.get("bubble") or ""}
    finally:
        _SIG["at"] = time.time()
        _SIG["busy"] = False


def load_signals(out):
    """office_config.json 의 signals 가 있으면 그 캐릭터에 BUY/SELL 요약을 붙인다.

    웹앱 응답이 느려서(수 초) 화면 요청을 막지 않도록 뒤에서 읽고, 여기서는 마지막으로 읽은 값만 붙인다.
    """
    import threading
    import time
    try:
        sig = json.loads(read_text(os.path.join(HERE, "office_config.json"))).get("signals") or {}
    except Exception:
        return
    a = out["agents"].get(str(sig.get("agent")))
    if not sig.get("enabled") or not sig.get("url") or a is None:
        return
    every = max(5, float(sig.get("minutes") or 30)) * 60
    if not _SIG["busy"] and time.time() - _SIG["at"] > every:
        _SIG["busy"] = True
        threading.Thread(target=_fetch_signals, args=(sig,), daemon=True).start()
    if _SIG["res"]:
        a["last"] = _SIG["res"]["last"][:300]
        a["lastLines"] = [str(x)[:200] for x in _SIG["res"]["lastLines"][:8]]
        if _SIG["res"].get("bubble"):
            a["bubble"] = str(_SIG["res"]["bubble"])[:24]


_JIRA = {"at": 0.0, "busy": False, "res": {}}
_ISSUE = {"at": 0.0, "busy": False, "res": {}, "keys": ()}


def _query_issue_status(keys):
    """일감 번호 -> {status, done}. Jira 검색(읽기)만 한다. 실패하면 예외를 낸다."""
    import base64
    import urllib.request
    cfg = json.loads(read_text(JIRA_CONFIG))
    base = str(cfg["baseUrl"]).rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("https 아님")
    auth = base64.b64encode(("%s:%s" % (cfg["email"], cfg["apiToken"])).encode("utf-8")).decode("ascii")
    res = {}
    for i in range(0, len(keys), 50):
        body = json.dumps({"jql": "key in (%s)" % ", ".join(keys[i:i + 50]), "fields": ["status"],
                           "maxResults": 100}).encode("utf-8")
        req = urllib.request.Request(base + "/rest/api/3/search/jql", data=body, headers={
            "Authorization": "Basic " + auth, "Accept": "application/json", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
        for it in data.get("issues") or []:
            st = (it.get("fields") or {}).get("status") or {}
            res[str(it.get("key"))] = {"status": str(st.get("name") or "")[:30],
                                       "done": (st.get("statusCategory") or {}).get("key") == "done"}
    return res


def _fetch_issue_status(keys):
    """현황판 일감의 Jira 상태를 읽는다(검색 = 읽기). 실패하면 이전 값을 그대로 둔다."""
    import time
    try:
        _ISSUE["res"] = _query_issue_status(keys)
    except Exception:
        pass
    _ISSUE["at"] = time.time()
    _ISSUE["busy"] = False


_SWEEP = {"at": 0.0, "busy": False, "skipped": {}}


def _sweep_posted_drafts():
    """내가 댓글을 달았고 Jira 에서 완료된 일감의 초안을 보관함으로 옮긴다. 지우지 않는다.
    조건 셋을 다 본다: 초안이 승인 또는 게시 완료 / Jira 상태가 완료 / 초안을 만든 뒤에 내가 단 댓글이 있음.
    하나라도 아니면 그대로 둔다. Jira 에는 읽기만 한다."""
    import time
    try:
        cands = []
        for d in list_drafts():
            meta = d.get("meta") or {}
            key = str(meta.get("issueKey") or "")
            if meta.get("state") in ("승인", "게시 완료") and re.fullmatch(r"[A-Z][A-Z0-9]+-\d+", key):
                cands.append((d["dir"], key, meta.get("state")))
        if not cands:
            return
        status = _query_issue_status(sorted(set(k for _, k, _ in cands)))
        for name, key, state in cands:
            js = status.get(key) or {}
            if not js.get("done"):
                continue
            try:
                if state == "승인":
                    _fetch_posted(name, "createdAt")
                act_archive({"dir": name})
                audit("auto-archive", name, "Jira 완료(%s)" % js.get("status"))
                _SWEEP["skipped"].pop(name, None)
            except Refused as e:
                if _SWEEP["skipped"].get(name) != str(e):  # 같은 이유는 한 번만 적는다
                    _SWEEP["skipped"][name] = str(e)
                    audit("auto-archive-skip", name, str(e)[:200])
            except Exception:
                pass
    except Exception:
        pass
    finally:
        _SWEEP["at"] = time.time()
        _SWEEP["busy"] = False


def _sweep_kick():
    """10분에 한 번, 뒤에서 초안 자동 보관을 돌린다."""
    import threading
    import time
    if _SWEEP["busy"] or time.time() - _SWEEP["at"] < 600:
        return
    _SWEEP["busy"] = True
    threading.Thread(target=_sweep_posted_drafts, daemon=True).start()


def _issue_status(keys):
    """일감 번호 -> {status, done}. 뒤에서 10분마다 새로 읽고, 지금 가진 값을 바로 돌려준다."""
    import re
    import threading
    import time
    keys = tuple(sorted(set(k for k in keys if re.match(r"^[A-Z][A-Z0-9]+-\d+$", str(k)))))
    try:
        on = (json.loads(read_text(os.path.join(HERE, "office_config.json"))).get("jira") or {}).get("enabled")
    except Exception:
        on = False
    if on and keys and not _ISSUE["busy"] and (time.time() - _ISSUE["at"] > 600 or keys != _ISSUE["keys"]):
        _ISSUE["busy"], _ISSUE["keys"] = True, keys
        threading.Thread(target=_fetch_issue_status, args=(list(keys),), daemon=True).start()
    return _ISSUE["res"] or {}


def _fetch_jira(checks):
    """Jira 검색(읽기)으로 캐릭터별 건수와 목록을 만든다. Jira 에 쓰는 호출은 없다."""
    import base64
    import time
    import urllib.parse
    import urllib.request
    res = {}
    try:
        cfg = json.loads(read_text(JIRA_CONFIG))
        base = str(cfg["baseUrl"]).rstrip("/")
        if not base.startswith("https://"):
            raise ValueError("Jira 주소가 https 가 아님")
        auth = base64.b64encode(("%s:%s" % (cfg["email"], cfg["apiToken"])).encode("utf-8")).decode("ascii")
    except Exception as e:
        cfg, base, auth = None, "", ""
        setup_error = "Jira 설정을 읽지 못함 (%s)" % type(e).__name__
    for c in checks:
        agent = str(c.get("agent") or "")
        if not agent:
            continue
        label = str(c.get("label") or "Jira")[:40]
        try:
            if cfg is None:
                raise ValueError(setup_error)
            jql, skip, since = str(c.get("jql") or ""), set(), ""
            if c.get("seenFile"):
                seen = json.loads(read_text(str(c["seenFile"])))
                skip = set((seen.get("checked") or {}).keys())
                since = str(seen.get("baselineAt") or "")
                jql = jql.replace("{baseline}", since[:16].replace("-", "/").replace("T", " "))
            if not jql or "{baseline}" in jql:
                raise ValueError("검색식이 비어 있음")
            body = json.dumps({"jql": jql, "fields": ["summary", "status"], "maxResults": 100}).encode("utf-8")
            req = urllib.request.Request(base + "/rest/api/3/search/jql", data=body, headers={
                "Authorization": "Basic " + auth, "Accept": "application/json", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            issues = [i for i in data.get("issues") or [] if i.get("key") not in skip]
            more = "+" if data.get("nextPageToken") else ""
            keys = [str(i.get("key")) for i in issues]
            doing = "%s %d%s건" % (label, len(issues), more)
            if keys:
                doing += ": " + ", ".join(keys[:4]) + (" 외" if len(keys) > 4 else "")
            if since:
                doing += " (%s 이후 등록분, 확인 기록 %d건 제외)" % (since[:10], len(skip))
            res[agent] = {
                "state": "대기", "doing": doing, "last": "%s Jira 확인 (읽기만 함)" % time.strftime("%H:%M"),
                "lastLines": ["%s  %s" % (i.get("key"), str((i.get("fields") or {}).get("summary") or "")[:80]) for i in issues[:8]],
                "links": [{"label": "Jira 에서 보기", "url": base + "/issues/?jql=" + urllib.parse.quote(jql)}]}
        except Exception as e:
            old = (_JIRA.get("res") or {}).get(agent) or {}
            why = ("%s: %s" % (type(e).__name__, e))[:120]
            res[agent] = {"state": "확인 필요", "doing": "%s: Jira 를 읽지 못함 (%s) %s" % (label, time.strftime("%H:%M"), why),
                          "last": old.get("last") or "", "lastLines": old.get("lastLines") or [], "links": old.get("links") or []}
    _JIRA["res"] = res
    _JIRA["at"] = time.time()
    _JIRA["busy"] = False


def load_jira(out):
    """office_config.json 의 jira.checks 를 뒤에서 주기적으로 읽어 캐릭터에 붙인다."""
    import threading
    import time
    try:
        conf = json.loads(read_text(os.path.join(HERE, "office_config.json"))).get("jira") or {}
    except Exception:
        return
    checks = [c for c in conf.get("checks") or [] if isinstance(c, dict)]
    if not conf.get("enabled") or not checks:
        return
    every = max(5, float(conf.get("minutes") or 10)) * 60
    if not _JIRA["busy"] and time.time() - _JIRA["at"] > every:
        _JIRA["busy"] = True
        threading.Thread(target=_fetch_jira, args=(checks,), daemon=True).start()
    for c in checks:
        r = (_JIRA["res"] or {}).get(str(c.get("agent")))
        if r is None:
            r = {"state": "대기", "doing": "%s: Jira 확인 중" % str(c.get("label") or "Jira")[:40], "links": []}
        a = {"state": r["state"], "doing": r["doing"][:320], "updatedAt": now_iso(), "done": None, "unit": None,
             "pc": "company", "links": r.get("links") or []}
        if r.get("last"):
            a["last"] = r["last"][:300]
            a["lastLines"] = [str(x)[:200] for x in (r.get("lastLines") or [])[:8]]
        out["agents"][str(c.get("agent"))] = a


# ---------------------------------------------------------------- 동작
class Refused(Exception):
    def __init__(self, message, lines=None):
        Exception.__init__(self, message)
        self.lines = lines or []


def act_save(body):
    p = draft_path(body.get("dir"))
    with WRITE_LOCK:
        meta = read_meta(p)
        if meta.get("state") not in OPEN_STATES:
            raise Refused("상태가 %s 이라 본문을 고칠 수 없습니다." % meta.get("state"))
        write_atomic(os.path.join(p, "post.md"), body.get("post", ""))
    audit("save", body.get("dir"))
    return {"ok": True, "message": "post.md를 저장했습니다."}


def act_approve(body):
    name = body.get("dir")
    p = draft_path(name)
    post = body.get("post", "")
    if not post.strip():
        raise Refused("본문이 비어 있어 승인하지 않았습니다.")
    hits = scan_secrets(post)
    if hits:
        raise Refused("인증 정보로 보이는 값이 %d곳 있어 승인을 멈췄습니다. 가린 뒤 다시 누르세요." % len(hits),
                      ["%d번째 줄 (%s): %s" % (h["line"], h["rule"], h["text"]) for h in hits])
    with WRITE_LOCK:
        meta = read_meta(p)
        if meta.get("state") not in OPEN_STATES:
            raise Refused("그 사이 상태가 %s (으)로 바뀌어 승인하지 않았습니다." % meta.get("state"))
        problems = len(items_of(meta.get("unsupported"))) + len(items_of(meta.get("missing")))
        if problems and not body.get("ack"):
            raise Refused("확인할 문제 %d건에 체크하지 않아 승인하지 않았습니다." % problems)
        post_path = os.path.join(p, "post.md")
        write_atomic(post_path, post)
        meta["state"] = "승인"
        meta["approvedAt"] = now_iso()
        meta["approvedHash"] = md5_file(post_path)
        if problems:
            meta["problemsAcknowledged"] = problems
        meta.pop("holdReason", None)
        meta.pop("heldAt", None)
        write_meta(p, meta)
    audit("approve", name, meta["approvedHash"])
    return {"ok": True, "message": "승인으로 표시했습니다. 승인 해시 " + meta["approvedHash"], "meta": meta}


def act_hold(body):
    name = body.get("dir")
    p = draft_path(name)
    reason = (body.get("reason") or "").strip() or "사유 없음"
    with WRITE_LOCK:
        meta = read_meta(p)
        if meta.get("state") not in OPEN_STATES:
            raise Refused("그 사이 상태가 %s (으)로 바뀌었습니다." % meta.get("state"))
        meta["state"] = "보류"
        meta["holdReason"] = reason
        meta["heldAt"] = now_iso()
        write_meta(p, meta)
    audit("hold", name, reason)
    return {"ok": True, "message": "보류로 표시했습니다.", "meta": meta}


def act_cancel(body):
    name = body.get("dir")
    p = draft_path(name)
    with WRITE_LOCK:
        meta = read_meta(p)
        if meta.get("state") != "승인" or meta.get("commentPosted"):
            raise Refused("이미 게시가 시작되었거나 승인 상태가 아니라 취소할 수 없습니다.")
        meta["state"] = "검토 대기"
        meta["approvedAt"] = None
        meta["approvedHash"] = None
        meta.pop("problemsAcknowledged", None)
        write_meta(p, meta)
    audit("cancel", name)
    return {"ok": True, "message": "승인을 취소했습니다.", "meta": meta}


def act_check_attachments(body):
    p = draft_path(body.get("dir"))
    meta = read_meta(p)
    results = {}
    for a in meta.get("attachments") or []:
        nm = str(a.get("name", ""))
        if not nm or "/" in nm or "\\" in nm or nm in (".", ".."):
            results[nm] = "잘못된 파일 이름"
            continue
        fp = os.path.join(p, "attach", nm)
        try:
            results[nm] = "ok" if md5_file(fp) == str(a.get("md5", "")).lower() else "해시가 다릅니다"
        except OSError as e:
            results[nm] = "읽지 못함: %s" % e.__class__.__name__
    return {"ok": True, "results": results}


def act_archive(body):
    """초안 폴더를 drafts 에서 archive 로 옮긴다. 지우지 않는다."""
    name = body.get("dir")
    p = draft_path(name)
    with WRITE_LOCK:
        try:
            meta = read_meta(p)
        except Exception:  # meta 가 깨진 초안도 보관은 할 수 있어야 한다
            meta = None
        if meta is not None:
            if meta.get("state") == "승인" and not meta.get("commentPosted"):
                raise Refused("승인만 하고 아직 Jira에 올리지 않은 초안입니다. 승인을 취소하거나, 올린 뒤에 보관하세요.")
            meta["archivedAt"] = now_iso()
            write_meta(p, meta)
        os.makedirs(archive_dir(), exist_ok=True)
        dest_name = name
        if os.path.exists(os.path.join(archive_dir(), dest_name)):
            dest_name = "%s_%s" % (name, datetime.now(KST).strftime("%H%M%S"))
        os.rename(p, os.path.join(archive_dir(), dest_name))
    audit("archive", name, dest_name)
    return {"ok": True, "message": "보관함으로 옮겼습니다.", "dir": dest_name}


def act_restore(body):
    """보관함의 초안을 다시 검토함(drafts)으로 되돌린다."""
    name = body.get("dir")
    p = draft_path(name, "archive")
    with WRITE_LOCK:
        if os.path.exists(os.path.join(drafts_dir(), name)):
            raise Refused("검토함에 같은 이름의 초안이 이미 있습니다. 그쪽을 먼저 보관하세요.")
        try:
            meta = read_meta(p)
            meta.pop("archivedAt", None)
            write_meta(p, meta)
        except Exception:
            pass
        os.rename(p, os.path.join(drafts_dir(), name))
    audit("restore", name)
    return {"ok": True, "message": "검토함으로 되돌렸습니다.", "dir": name}


def act_open_folder(body):
    p = draft_path(body.get("dir"), body.get("box") or "drafts")
    if sys.platform != "win32":
        raise Refused("폴더 열기는 윈도우에서만 됩니다.")
    os.startfile(p)  # noqa: 탐색기로 폴더만 연다
    return {"ok": True}


def act_open_local(body):
    """사무실 화면의 '결과 폴더 열기'. office_config.json 의 localChecks 에 적힌 경로만 연다."""
    import datetime as _dt
    if sys.platform != "win32":
        raise Refused("폴더 열기는 윈도우에서만 됩니다.")
    conf = json.loads(read_text(os.path.join(HERE, "office_config.json")))
    for idx, c in enumerate(conf.get("localChecks") or []):
        if str(c.get("id")) != str(body.get("id")) or not c.get("path"):
            continue
        if body.get("n") is not None and body.get("n") != idx:
            continue
        now = _dt.datetime.now()
        for back in range(0, 15):  # 가장 최근에 만들어진 날짜의 것을 연다
            path = str(c["path"]).replace("{date}", (now - _dt.timedelta(days=back)).date().isoformat())
            if os.path.exists(path):
                os.startfile(path if os.path.isdir(path) else os.path.dirname(path))  # noqa: 탐색기로 폴더만 연다
                return {"ok": True}
        raise Refused("최근 2주 안에 만들어진 결과가 없습니다.")
    raise Refused("설정에 없는 항목입니다.")


# ---- 올린 뒤 읽어오기: Jira 에는 읽기(GET)만 한다. 쓰는 요청은 이 파일 어디에도 없다.
JIRA_CONFIG = os.path.join(os.path.expanduser("~"), ".claude", "skills", "tc-review", "config.local.json")


def _adf_text(node):
    """Jira 댓글 본문(ADF)을 줄글로 바꾼다."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    t = node.get("type")
    if t == "text":
        return node.get("text", "")
    if t == "hardBreak":
        return "\n"
    if t in ("mention", "emoji", "status", "date"):
        return str((node.get("attrs") or {}).get("text") or "")
    if t in ("inlineCard", "blockCard"):
        return str((node.get("attrs") or {}).get("url") or "")
    kids = [_adf_text(c) for c in node.get("content", [])]
    if t == "tableRow":
        return " | ".join(k.strip() for k in kids) + "\n"
    inner = "".join(kids)
    if t in ("paragraph", "heading", "codeBlock", "rule") and not inner.endswith("\n"):
        inner += "\n"
    return inner


def _jira_time(text):
    import datetime as _dt
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return _dt.datetime.strptime(text, fmt)
        except (ValueError, TypeError):
            pass
    return None


def jira_my_comments(issue_key):
    """그 일감에 내가 단 댓글을 최신순으로 돌려준다. 읽기만 한다."""
    import base64
    import urllib.parse
    import urllib.request
    cfg = json.loads(read_text(JIRA_CONFIG))
    auth = base64.b64encode(("%s:%s" % (cfg["email"], cfg["apiToken"])).encode("utf-8")).decode("ascii")
    url = "%s/rest/api/3/issue/%s/comment?orderBy=-created&maxResults=100" % (
        cfg["baseUrl"].rstrip("/"), urllib.parse.quote(issue_key))
    req = urllib.request.Request(url, headers={"Authorization": "Basic " + auth, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    mine = []
    for c in data.get("comments") or []:
        if (c.get("author") or {}).get("accountId") != cfg.get("myAccountId"):
            continue
        mine.append({"id": str(c.get("id")), "created": _jira_time(c.get("created")), "createdRaw": c.get("created"),
                     "updatedRaw": c.get("updated"), "text": _adf_text(c.get("body")).strip() + "\n"})
    mine.sort(key=lambda c: c["createdRaw"] or "", reverse=True)
    return mine


_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_LEAD = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+|#{1,6}\s+|>\s*)+")


def _norm(line):
    """마크다운 기호와 공백 차이를 지운다. Jira 가 붙여넣을 때 기호를 서식으로 바꾸기 때문이다."""
    t = _MD_LINK.sub(r"\1", line)
    t = _MD_LEAD.sub("", t)
    t = re.sub(r"[|`*_~]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if re.fullmatch(r"[-: ]*", t):  # 표 구분선, 가로줄
        return ""
    return t


def compare_post_final(post, final):
    """초안 줄 가운데 올린 댓글에서 못 찾은 줄, 댓글 줄 가운데 초안에 없던 줄을 찾는다."""
    final_flat = " ".join(_norm(l) for l in final.splitlines())
    post_flat = " ".join(_norm(l) for l in post.splitlines())
    final_flat = re.sub(r"\s+", " ", final_flat)
    post_flat = re.sub(r"\s+", " ", post_flat)
    missing = [l.strip() for l in post.splitlines() if len(_norm(l)) >= 2 and _norm(l) not in final_flat]
    added = [l.strip() for l in final.splitlines() if len(_norm(l)) >= 2 and _norm(l) not in post_flat]
    return {"missing": missing[:200], "added": added[:200]}


def act_fetch_posted(body):
    return _fetch_posted(body.get("dir"), "approvedAt")


def _fetch_posted(name, since_field):
    """since_field 시각 뒤에 내가 단 댓글을 읽어 온다. 버튼은 승인 시각, 자동 보관은 초안을 만든 시각을 쓴다
    (댓글을 먼저 올리고 승인을 나중에 누른 경우가 있어서)."""
    import datetime as _dt
    p = draft_path(name)
    meta = read_meta(p)
    if meta.get("state") not in ("승인", "게시 완료"):
        raise Refused("승인한 초안만 읽어올 수 있습니다. 지금 상태: %s" % meta.get("state"))
    key = str(meta.get("issueKey") or "")
    if not re.fullmatch(r"[A-Z][A-Z0-9]+-\d+", key):
        raise Refused("meta.json 의 일감 번호가 올바르지 않습니다: %s" % key)
    try:
        since = _dt.datetime.fromisoformat(str(meta.get(since_field)))
    except ValueError:
        raise Refused("기준 시각(%s)을 읽지 못했습니다." % since_field)
    try:
        mine = jira_my_comments(key)
    except Exception as e:
        raise Refused("Jira 에서 댓글을 읽지 못했습니다: %s: %s" % (type(e).__name__, e))
    after = [c for c in mine if c["created"] and c["created"] >= since]
    if not after:
        raise Refused("%s 에 %s(%s) 이후에 내가 단 댓글이 없습니다. Jira 에 올린 뒤 다시 누르세요. (내 댓글 전체 %d개)"
                      % (key, "승인 시각" if since_field == "approvedAt" else "초안을 만든 시각", meta.get(since_field), len(mine)))
    c = after[0]
    post = read_text(os.path.join(p, "post.md"), "")
    diff = compare_post_final(post, c["text"])
    with WRITE_LOCK:
        meta = read_meta(p)
        if meta.get("state") not in ("승인", "게시 완료"):
            raise Refused("그 사이 상태가 %s (으)로 바뀌었습니다." % meta.get("state"))
        write_atomic(os.path.join(p, "final.md"), c["text"])
        write_atomic(os.path.join(p, "final_diff.json"), json.dumps(diff, ensure_ascii=False, indent=2) + "\n")
        meta["state"] = "게시 완료"
        meta["commentPosted"] = c["created"].isoformat(timespec="seconds")
        meta["jiraCommentId"] = c["id"]
        meta["finalFetchedAt"] = now_iso()
        meta["finalMissing"] = len(diff["missing"])
        meta["finalAdded"] = len(diff["added"])
        write_meta(p, meta)
    audit("fetch-posted", name, "comment %s" % c["id"])
    msg = "올린 댓글을 읽어 왔습니다 (%s). 초안에서 못 찾은 줄 %d건, 더하거나 고친 줄 %d건." % (
        meta["commentPosted"], len(diff["missing"]), len(diff["added"]))
    if len(after) > 1:
        msg += " 승인 뒤에 단 댓글이 %d개라 가장 최근 것을 골랐습니다." % len(after)
    return {"ok": True, "message": msg, "meta": meta, "final": c["text"], "diff": diff}


def act_unpost(body):
    """'게시 완료'를 '승인'으로 되돌린다. Jira 의 댓글은 건드리지 않는다(이 서버는 Jira 에 쓰지 못한다)."""
    name = body.get("dir")
    p = draft_path(name)
    with WRITE_LOCK:
        meta = read_meta(p)
        if meta.get("state") != "게시 완료":
            raise Refused("게시 완료 상태가 아니라 되돌릴 것이 없습니다. 지금 상태: %s" % meta.get("state"))
        old_id = meta.get("jiraCommentId")
        # 읽어 온 최종본은 지우지 않고 이름만 바꿔 둔다.
        for fn in ("final.md", "final_diff.json"):
            src = os.path.join(p, fn)
            if os.path.exists(src):
                os.replace(src, os.path.join(p, fn.replace("final", "final.reverted", 1)))
        meta["state"] = "승인"
        meta["commentPosted"] = None
        meta["jiraCommentId"] = None
        for k in ("finalFetchedAt", "finalMissing", "finalAdded"):
            meta.pop(k, None)
        write_meta(p, meta)
    audit("unpost", name, "comment %s" % old_id)
    return {"ok": True, "meta": meta,
            "message": "게시 완료를 되돌려 승인 상태로 바꿨습니다. Jira 에 올린 댓글은 그대로 있습니다. 지우거나 고치려면 Jira 에서 직접 하세요."}


ACTIONS = {
    "/api/save": act_save,
    "/api/approve": act_approve,
    "/api/hold": act_hold,
    "/api/cancel": act_cancel,
    "/api/check-attachments": act_check_attachments,
    "/api/open-folder": act_open_folder,
    "/api/archive": act_archive,
    "/api/restore": act_restore,
    "/api/open-local": act_open_local,
    "/api/fetch-posted": act_fetch_posted,
    "/api/unpost": act_unpost,
    "/api/verify-request": act_verify_request,
    "/api/verify-ack": act_verify_ack,
    "/api/verify-skip": act_verify_skip,
    "/api/job-close": act_job_close,
    "/api/job-close-auto": act_job_close_auto,
    "/api/job-remove": act_job_remove,
    "/api/build-request": act_build_request,
    "/api/regress-approve": act_regress_approve,
    "/api/regress-run": act_regress_run,
    "/api/escape-draft": act_escape_draft,
    "/api/escape-trial": act_escape_trial,
    "/api/escape-approve": act_escape_approve,
}


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "QAReview/1"

    def log_message(self, fmt, *args):  # 콘솔을 조용하게
        pass

    def _host_ok(self):
        """DNS 리바인딩 방지: Host 가 이 PC 주소일 때만 받는다."""
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, payload, ctype="application/json; charset=utf-8"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"ok": False, "message": "이 PC에서만 접속할 수 있습니다."})
        url = urlparse(self.path)
        try:
            if url.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "review.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if url.path in ("/me", "/me.html"):
                with open(os.path.join(HERE, "me.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if url.path in ("/escape", "/escape.html"):
                with open(os.path.join(HERE, "escape.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if url.path == "/api/escape":
                import escape_tc
                return self._send(200, {"ok": True, "now": now_iso(), "source": os.path.basename(escape_tc.rows()[1]), "items": escape_tc.targets(BASE)})
            if url.path == "/escape-view":
                import escape_tc
                key = (parse_qs(url.query).get("key") or [""])[0]
                st = escape_tc.load_state(BASE, key) if re.match(r"^[A-Z][A-Z0-9]+-\d+$", key) else {}
                if not st:
                    return self._send(404, {"ok": False, "message": "아직 초안이 없습니다."})
                return self._send(200, escape_tc.to_md(st).encode("utf-8"), "text/plain; charset=utf-8")
            if url.path in ("/office", "/office.html"):
                with open(os.path.join(HERE, "office.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if url.path == "/api/office-config":
                with open(os.path.join(HERE, "office_config.json"), "rb") as f:
                    return self._send(200, f.read(), "application/json; charset=utf-8")
            if url.path == "/api/status":
                return self._send(200, load_status())
            if url.path == "/skeleton":
                # 초안 뼈대 보기(읽기만). 작업 id 는 queue 에 있는 이름만 받는다.
                jid = (parse_qs(url.query).get("id") or [""])[0]
                if not jid or os.path.basename(jid) != jid or not os.path.isfile(os.path.join(BASE, "queue", jid + ".json")):
                    return self._send(404, {"ok": False, "message": "그런 작업이 없습니다."})
                text = read_text(os.path.join(BASE, "work", jid, "draft_skeleton.md"), "")
                if not text:
                    return self._send(404, {"ok": False, "message": "아직 초안 뼈대가 없습니다."})
                return self._send(200, text.encode("utf-8"), "text/plain; charset=utf-8")
            if url.path == "/api/regress":
                try:
                    return self._send(200, regress_view((parse_qs(url.query).get("id") or [""])[0]))
                except Refused as e:
                    return self._send(404, {"ok": False, "message": str(e)})
            if url.path == "/regress":
                # 회귀 후보 보기(읽기만). 작업 id 는 queue 나 archive\\jobs 에 있는 이름만 받는다.
                jid = (parse_qs(url.query).get("id") or [""])[0]
                if not _job_file(jid):
                    return self._send(404, {"ok": False, "message": "그런 작업이 없습니다."})
                text = read_text(os.path.join(BASE, "work", jid, "regress_candidates.md"), "")
                if not text:
                    return self._send(404, {"ok": False, "message": "아직 회귀 후보가 없습니다."})
                return self._send(200, text.encode("utf-8"), "text/plain; charset=utf-8")
            if url.path == "/api/drafts":
                box = "archive" if (parse_qs(url.query).get("box") or [""])[0] == "archive" else "drafts"
                return self._send(200, {"ok": True, "base": BASE, "box": box, "drafts": list_drafts(box),
                                        "archivedCount": count_archived(), "now": now_iso()})
            if url.path == "/api/draft":
                name = (parse_qs(url.query).get("dir") or [""])[0]
                p = draft_path(name, "archive" if (parse_qs(url.query).get("box") or [""])[0] == "archive" else "drafts")
                post = read_text(os.path.join(p, "post.md"), "")
                meta = read_meta(p)
                # 승인 뒤에 누가 post.md 를 바꿨으면 복사를 막기 위해 화면에 알려준다.
                hash_ok = None
                if meta.get("approvedHash"):
                    try:
                        hash_ok = md5_file(os.path.join(p, "post.md")) == meta["approvedHash"]
                    except OSError:
                        hash_ok = False
                return self._send(200, {
                    "ok": True, "dir": name, "meta": meta, "post": post, "approvedHashOk": hash_ok,
                    "final": read_text(os.path.join(p, "final.md"), ""),
                    "finalDiff": (json.loads(read_text(os.path.join(p, "final_diff.json"), "null"))),
                    "original": read_text(os.path.join(p, "original.md"), post),
                    "evidence": read_text(os.path.join(p, "evidence.md"), ""),
                })
            return self._send(404, {"ok": False, "message": "없는 주소"})
        except (ValueError, FileNotFoundError) as e:
            return self._send(404, {"ok": False, "message": str(e)})
        except Exception as e:
            return self._send(500, {"ok": False, "message": "%s: %s" % (type(e).__name__, e)})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"ok": False, "message": "이 PC에서만 접속할 수 있습니다."})
        # 다른 사이트가 몰래 요청을 보내지 못하게, 화면이 붙이는 머리말을 요구한다.
        if self.headers.get("X-QA-Review") != "1":
            return self._send(403, {"ok": False, "message": "검토함 화면에서 보낸 요청이 아닙니다."})
        fn = ACTIONS.get(urlparse(self.path).path)
        if not fn:
            return self._send(404, {"ok": False, "message": "없는 주소"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 2 * 1024 * 1024:
                return self._send(413, {"ok": False, "message": "본문이 너무 큽니다."})
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            return self._send(200, fn(body))
        except Refused as e:
            return self._send(409, {"ok": False, "message": str(e), "lines": e.lines})
        except (ValueError, FileNotFoundError) as e:
            return self._send(400, {"ok": False, "message": str(e)})
        except Exception as e:
            return self._send(500, {"ok": False, "message": "%s: %s" % (type(e).__name__, e)})


# ---------------------------------------------------------------- 윈도우 알림
TOAST_PS = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml('<toast><visual><binding template="ToastGeneric"><text>QA 검토함</text><text>' + $env:QA_TOAST + '</text></binding></visual></toast>')
$t = New-Object Windows.UI.Notifications.ToastNotification $x
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe').Show($t)
"""


def toast(text):
    """실패해도 서버는 계속 돈다. 알림 문구에는 일감 키와 한 줄만 넣는다."""
    if sys.platform != "win32":
        return
    try:
        env = dict(os.environ, QA_TOAST=re.sub(r"[<>&'\"]", " ", text)[:120])
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", TOAST_PS],
                       env=env, timeout=20, capture_output=True)
    except Exception:
        pass


def watch_new_drafts(interval):
    seen = None
    while True:
        try:
            waiting = {d["dir"]: d["meta"] for d in list_drafts()
                       if d["meta"] and d["meta"].get("state") == "검토 대기"}
            if seen is not None:
                fresh = [n for n in waiting if n not in seen]
                if len(fresh) == 1:
                    toast("[검토 대기] %s" % (waiting[fresh[0]].get("issueKey") or fresh[0]))
                elif fresh:
                    toast("[검토 대기] 새 초안 %d건" % len(fresh))
            seen = set(waiting)
        except Exception:
            pass
        time.sleep(interval)


class SingleServer(ThreadingHTTPServer):
    """같은 포트에 서버가 두 개 뜨지 않게 한다.

    윈도우에서는 기본 설정(주소 재사용)이면 이미 쓰는 포트에도 오류 없이 붙어서,
    브라우저가 옛 서버와 새 서버 중 어느 쪽에 연결될지 알 수 없게 된다.
    """
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32":
            import socket
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        ThreadingHTTPServer.server_bind(self)


def main():
    global BASE
    ap = argparse.ArgumentParser(description="QA 검토함 로컬 서버")
    ap.add_argument("--base", default=os.environ.get("QA_REVIEW_BASE", DEFAULT_BASE), help="검토함 폴더")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-toast", action="store_true", help="윈도우 알림 끄기")
    args = ap.parse_args()
    BASE = args.base.rstrip("\\/")
    if not os.path.isdir(drafts_dir()):
        print("drafts 폴더를 찾지 못했습니다: " + drafts_dir())
        return 2
    if not os.path.isfile(os.path.join(HERE, "review.html")):
        print("review.html 이 이 스크립트와 같은 폴더에 있어야 합니다.")
        return 2
    if not os.path.isfile(os.path.join(HERE, "office.html")):
        print("참고: office.html 이 없어 사무실 화면(/office)은 열리지 않습니다.")
    try:
        httpd = SingleServer(("127.0.0.1", args.port), Handler)  # 이 PC에서만 접속된다
    except OSError:
        print("포트 %d 을 이미 다른 프로그램이 쓰고 있습니다. 먼저 띄운 검토함 서버 창을 닫거나 --port 로 다른 번호를 주세요." % args.port)
        return 2
    if not args.no_toast:
        threading.Thread(target=watch_new_drafts, args=(30,), daemon=True).start()
    threading.Thread(target=_auto_flow_loop, daemon=True).start()      # 설정에 켜 둔 제품이 없으면 아무것도 하지 않는다
    print("QA 검토함: http://127.0.0.1:%d/   (검토함 폴더: %s)" % (args.port, BASE))
    print("끝내려면 Ctrl+C")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
