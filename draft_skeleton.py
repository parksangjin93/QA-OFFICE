# -*- coding: utf-8 -*-
r"""검증2 가 끝난 일감의 초안 뼈대를 만든다.

tc.md, verify1.json, verify2.json 에 이미 적힌 내용만 옮겨 적는다. Claude 를 부르지 않고, 새 판단을 만들지 않는다.
직접 시험할 TC 는 결과 칸을 비워 둔다. Jira·GitLab 에 쓰지 않고 장비를 건드리지 않는다.

    python draft_skeleton.py --job <작업 id>        한 건 (이미 있으면 덮어쓰지 않는다. --force 로 다시 만든다)
    python draft_skeleton.py --missing             검증2 가 끝났는데 뼈대도 초안도 없는 일감 전부

결과: <검토함>\work\<작업 id>\draft_skeleton.md, 작업 파일의 skeleton = {at, file, counts, copy}
      같은 내용을 TC_자료\<제품>\<일감>\(XVD302 는 XT 또는 vz 아래)<일감>_초안뼈대.md 로도 둔다. 이미 있으면 덮어쓰지 않는다.
"""
import argparse
import glob
import os
import re
import sys

import verify_report as vr

NAME = "draft_skeleton.md"
TC_ROOT = r"\\fs2\TEAM_ds1\FW팀\박상진\TC_자료"
TC_PRODUCT = {"CRX3212": "CRX3212", "TRX": "TRX3208", "XVM": "XVM508", "IX": "IX3000", "XVD302": "XVD302", "PNX": "PNX"}
COLS = {"no": "번호", "kind": "구분", "pre": "사전 조건", "steps": "절차", "log": "기대 결과(로그 판정)",
        "eye": "기대 결과(화면·사람 판정)", "how": "실행 방법"}


def parse_tc(path):
    """tc.md 의 표를 {번호: {열 이름: 값}} 으로 읽는다. 8열 옛 형식이면 있는 열만 들어간다."""
    rows, head = {}, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").replace("\\|", "\u0001").split("|")]
            cells = [c.replace("\u0001", "|") for c in cells]
            if head is None:
                if "번호" in cells:
                    head = cells
                continue
            if set("".join(cells)) <= set("-: "):
                continue
            row = dict(zip(head, cells))
            no = row.get("번호", "")
            if no.startswith("TC-"):
                rows[no] = row
    return rows


def one_line(text):
    return " ".join(str(text or "").split())


def split_sentences(text):
    """긴 요약을 읽기 좋게 문장 단위로 나눈다. 글자는 바꾸지 않는다.
    따옴표('...')와 괄호 안에서는 나누지 않고, '(1) (2)' 같은 번호가 나오면 거기서도 나눈다."""
    t = one_line(text)
    out, buf, quote, depth, i = [], "", False, 0, 0
    while i < len(t):
        ch = t[i]
        # 번호 항목 시작: 따옴표·괄호 밖의 "(숫자) "
        if not quote and depth == 0 and ch == "(" and i + 2 < len(t) and t[i + 1].isdigit() and t[i + 2:i + 4] == ") " and buf.strip():
            out.append(buf.strip())
            buf = ""
        if ch == "'":
            # 여는 따옴표는 앞이 글자·숫자가 아닐 때(공백, 괄호 등), 그 밖에는 닫는 따옴표로 본다.
            # 한글 조사가 바로 붙는 경우('미실행'이라)를 닫힘으로 읽기 위해서다.
            prev = t[i - 1] if i else " "
            if quote:
                quote = False
            elif not prev.isalnum():
                quote = True
        elif not quote and ch in "([":
            depth += 1
        elif not quote and ch in ")]" and depth:
            depth -= 1
        buf += ch
        if ch == "." and not quote and depth == 0 and t[i + 1:i + 2] == " " and len(buf.strip()) > 12:
            out.append(buf.strip())
            buf = ""
        i += 1
    if buf.strip():
        out.append(buf.strip())
    return out


def cell(text):
    return one_line(text).replace("|", "\\|") or " "


RE_ACTUAL = re.compile(r"\[((?:\\.|[^\]\\])+)\]\s*(\d+)\s*줄|`([^`]{1,200})`|(?<![A-Za-z0-9가-힣])'([^']{1,200})'(?![A-Za-z0-9가-힣])")


RE_BOILER = re.compile(r"\(LogWriter:?\d*\) BOOT$|FW_VERSION|RecorderFWVersion|^수집 시작|^버전: 시작|^VERSION=|^[A-Z][a-z]{2} +\d+ [\d:]{8}$|^로그 파일 바뀜|^reboot 보냄|^#### |^cat /version$")


def actual_from_evidence(ev, limit=400):
    """검증1 근거 글에서 실제로 나온 것만 뽑는다: '[문자열] N줄' 과 `인용한 로그 줄`. 경로·줄 번호·설명은 뺀다.
    글자를 새로 만들지 않는다. 검증1 이 actual 을 직접 적은 결과(2026-12-21 부터)에는 쓰지 않는다."""
    out, seen = [], set()
    for m in RE_ACTUAL.finditer(str(ev or "")):
        if m.group(1):
            item = "`%s` %s줄" % (re.sub(r"\\([^A-Za-z0-9])", r"\1", m.group(1)), m.group(2))
        else:
            q = (m.group(3) or m.group(4)).strip()
            if re.match(r"^([A-Za-z]:|\\\\|/)\S*$", q):
                continue        # 경로나 명령만 있는 인용
            if RE_BOILER.search(q):
                continue        # 부팅 완료·버전 줄처럼 어느 TC 에나 붙는 줄
            q = re.sub(r"^\([A-Za-z_]+:\d+\) ", "", q)       # (media_server:1772) 같은 프로세스 번호
            item = "`%s`" % q
        if item in seen:
            continue
        seen.add(item)
        if sum(len(x) + 3 for x in out) + len(item) > limit:
            out.append("…")
            break
        out.append(item)
    return " · ".join(out)


def build(job, tcs, v1, v2):
    c1 = dict((c["no"], c) for c in v1.get("cases", []))
    c2 = dict((c["no"], c) for c in v2.get("cases", []))
    order = list(tcs) or list(c1)
    groups = {"확인됨": [], "문제": [], "미실행": [], "직접": []}
    for no in order:
        o = (c1.get(no) or {}).get("outcome")
        r = (c2.get(no) or {}).get("outcome")
        if o == vr.DIRECT or no not in c1:
            groups["직접"].append(no)
        elif o == "미실행":
            groups["미실행"].append(no)
        elif o == "통과" and r == "동의":
            groups["확인됨"].append(no)
        else:
            groups["문제"].append(no)      # 실패, 확인 필요, 또는 검증2 가 반박·근거 부족

    j1, j2 = job.get("verify1") or {}, job.get("verify2") or {}
    L = []
    L.append("<!-- 자동으로 만든 초안 뼈대입니다. tc.md, verify1.json, verify2.json 내용을 그대로 옮겼습니다. "
             "빈칸은 직접 시험 뒤 채웁니다. 이대로 Jira 에 올리지 않습니다. -->")
    L.append("")
    L.append("# %s 시험 결과 초안 뼈대" % (job.get("issueKey") or job.get("id")))
    L.append("")
    L.append("- 브랜치·커밋: %s %s" % (job.get("branch", ""), str(job.get("sha", ""))[:8]))
    L.append("- 제품: %s" % ", ".join(job.get("products") or []))
    L.append("- 검증1: 장비 %s, FW %s, %s (%s)" % (j1.get("device") or "기록 없음", v1.get("fw") or "기록 없음",
                                              str(j1.get("at") or "")[:16], v1.get("by", "")))
    L.append("- 검증2: %s (%s). 장비는 건드리지 않고 로그로만 검토" % (str(j2.get("at") or "")[:16], v2.get("by", "")))
    L.append("- TC %d건: 장비에서 확인 %d · 다시 볼 것 %d · 미실행 %d · 직접 시험 %d" % (
        len(order), len(groups["확인됨"]), len(groups["문제"]), len(groups["미실행"]), len(groups["직접"])))
    neg = [no for no in order if str(tcs.get(no, {}).get(COLS["kind"]) or "").startswith("경계값")]
    if neg:
        neg_ok = [no for no in neg if no in groups["확인됨"]]
        L.append("- 예외값 TC(구분 경계값) %d건: %s · 그중 장비에서 확인 %d건" % (len(neg), ", ".join(neg), len(neg_ok)))
    else:
        L.append("- 예외값 TC(구분 경계값) 0건. tc.md 의 \"예외값 TC\" 구역에 없는 이유가 적혀 있는지 볼 것")
    L.append("")
    # 한눈에 보기: TC 마다 한 줄. 요점 칸은 검증 메모의 첫 문장을 그대로 옮긴다(새 판단을 만들지 않는다).
    L.append("## 한눈에 보기")
    L.append("")
    has_before = any(isinstance(c.get("before"), dict) for c in c1.values())
    if has_before:
        L.append("수정 전 열: 같은 TC 를 수정 전 펌웨어(%s)로 돌린 결과입니다. 수정 전 실패 → 수정 후 통과여야 TC 가 이번 수정을 잡는 것입니다." % (
            (v1.get("fwBefore") or "버전 기록 없음") + (", " + v1["fwBeforeFrom"] if v1.get("fwBeforeFrom") else "")))
        L.append("")
    L.append("| 번호 | 구분 | 분류 | %s검증1 | 검증2 | 요점 | 실제 나온 값 | 직접 시험 결과 |" % ("수정 전 | " if has_before else ""))
    L.append("|---|---|---|---|---|---|---|---|" + ("---|" if has_before else ""))
    label = {"확인됨": "장비 확인", "문제": "다시 볼 것", "미실행": "검증1 못 돌림", "직접": "직접 시험"}
    where = dict((no, g) for g, nos in groups.items() for no in nos)
    for no in order:
        a, b = c1.get(no) or {}, c2.get(no) or {}
        g = where.get(no, "직접")
        pt = one_line((v2.get("points") or {}).get(no))
        if pt:
            # 검증2 가 TC 마다 쓴 요점(2026-12-18 부터). 없으면 아래처럼 기존 기록에서 옮긴다.
            first = pt
        elif g == "확인됨":
            # 통과한 TC 는 메모 첫 문장이 로그 경로뿐인 경우가 많다. 무엇을 확인했는지(기대 결과)를 보여준다.
            first = "확인한 것: " + one_line(tcs.get(no, {}).get(COLS["log"]))
        else:
            if b.get("outcome") in ("반박", "근거 부족") and b.get("note"):
                src = b["note"]
            else:
                src = a.get("note") or a.get("evidence") or ""
            sents = [x for x in split_sentences(src) if not re.match(r"^[A-Za-z]:\\\S*\.?$", x)]
            first = (sents or [""])[0]
        if len(first) > 110 and not pt:
            first = first[:110].rstrip() + "…"
        result = "(장비 확인)" if g == "확인됨" else ""
        # 실제 나온 값: 검증1 이 적은 actual 을 그대로. 없는 옛 결과는 근거 글에서 인용한 줄과 줄 수만 뽑는다.
        actual = ""
        if a.get("outcome") in ("통과", "실패", "확인 필요"):
            actual = one_line(a.get("actual")) or actual_from_evidence(a.get("evidence"))
        bcell = ""
        if has_before:
            bf = a.get("before") if isinstance(a.get("before"), dict) else None
            if bf:
                bcell = "%s (%s)" % (bf.get("outcome"), vr.before_label(bf, a.get("outcome")) or "-")
                if bf.get("actual"):
                    bcell += "<br>" + one_line(bf.get("actual"))
            bcell = cell(bcell or "-").replace("&lt;br&gt;", "<br>") + " | "
        L.append("| %s | %s | %s | %s%s | %s | %s | %s | %s |" % (
            no, cell(tcs.get(no, {}).get(COLS["kind"])), label[g], bcell, cell(a.get("outcome") or "-"),
            cell(b.get("outcome") or "-"), cell(first), cell(actual), result))
    L.append("")
    L.append("TC 별 근거와 메모는 아래에 있습니다.")
    L.append("")
    L.append("## 결론")
    L.append("")
    L.append("(직접 시험 뒤 작성)")
    L.append("")

    L.append("## 검증2 가 짚은 것")
    L.append("")
    L.append("검증2 요약 원문을 문장 단위로 나눈 것입니다. 내용은 고치지 않았습니다. 직접 시험 때 확인할 거리입니다.")
    L.append("")
    for s in split_sentences(v2.get("summary")) or ["(요약 없음)"]:
        L.append("- " + s)
    L.append("")

    def detail(no, with_v2=True):
        t, a, b = tcs.get(no, {}), c1.get(no, {}), c2.get(no, {})
        L.append("### %s %s" % (no, t.get(COLS["kind"], "")))
        if t.get(COLS["steps"]):
            L.append("- 절차: " + one_line(t[COLS["steps"]]))
        if t.get(COLS["log"]):
            L.append("- 기대 결과(로그): " + one_line(t[COLS["log"]]))
        def sub(label, text):
            # 긴 글은 문장 단위 하위 목록으로. 글자는 바꾸지 않는다.
            parts = split_sentences(text)
            if len(parts) <= 1:
                L.append("  - %s: %s" % (label, one_line(text)))
            else:
                L.append("  - %s:" % label)
                for p in parts:
                    L.append("    - " + p)

        L.append("- 검증1: **%s**" % a.get("outcome", "기록 없음"))
        if a.get("evidence"):
            sub("근거", a["evidence"])
        if a.get("note"):
            sub("메모", a["note"])
        if with_v2 and b:
            L.append("- 검증2: **%s**" % b.get("outcome", ""))
            if b.get("note"):
                sub("메모", b["note"])
            if b.get("evidence") and b.get("outcome") != "동의":
                sub("근거", b["evidence"])
        eye = one_line(t.get(COLS["eye"]))
        if eye and eye != "없음":
            L.append("- 화면·사람 판정(직접 확인): " + eye)
            L.append("  - 결과: ")
        L.append("")

    if groups["문제"]:
        L.append("## 다시 볼 것 (%d건)" % len(groups["문제"]))
        L.append("")
        L.append("검증1 이 실패·확인 필요로 적었거나, 검증2 가 반박·근거 부족으로 본 TC 입니다.")
        L.append("")
        for no in groups["문제"]:
            detail(no)
    L.append("## 장비에서 확인된 것 (%d건)" % len(groups["확인됨"]))
    L.append("")
    if groups["확인됨"]:
        L.append("검증1 통과, 검증2 동의. 로그 판정만 본 것입니다.")
        L.append("")
        for no in groups["확인됨"]:
            detail(no)
    else:
        L.append("없음")
        L.append("")
    if groups["미실행"]:
        L.append("## 검증1 에서 못 돌린 것 (%d건)" % len(groups["미실행"]))
        L.append("")
        L.append("| 번호 | 구분 | 못 돌린 사유 | 직접 시험 결과 | 메모 |")
        L.append("|---|---|---|---|---|")
        for no in groups["미실행"]:
            L.append("| %s | %s | %s |  |  |" % (no, cell(tcs.get(no, {}).get(COLS["kind"])), cell(c1[no].get("note"))))
        L.append("")
    L.append("## 직접 시험할 것 (%d건)" % len(groups["직접"]))
    L.append("")
    if groups["직접"]:
        L.append("| 번호 | 구분 | 절차 | 기대 결과(로그) | 기대 결과(화면·사람) | 결과 | 메모 |")
        L.append("|---|---|---|---|---|---|---|")
        for no in groups["직접"]:
            t = tcs.get(no, {})
            L.append("| %s | %s | %s | %s | %s |  |  |" % (no, cell(t.get(COLS["kind"])), cell(t.get(COLS["steps"])),
                                                         cell(t.get(COLS["log"])), cell(t.get(COLS["eye"]))))
    else:
        L.append("없음")
    L.append("")
    counts = dict((k, len(v)) for k, v in groups.items())
    return "\n".join(L), counts


def issue_folder(tc_root, job):
    """jira-draft 스킬이 쓰는 일감 폴더. 규칙을 모르는 일감이면 None."""
    key = job.get("issueKey") or ""
    prod = TC_PRODUCT.get(key.split("-")[0])
    if not prod or not os.path.isdir(tc_root):
        return None
    folder = os.path.join(tc_root, prod, key)
    if prod == "XVD302":                       # XVD302 는 라인 폴더를 한 단계 더 둔다
        branch = str(job.get("branch") or "")
        line = "XT" if "_xt" in branch else "vz" if "_vz" in branch else None
        if not line:
            return None
        folder = os.path.join(folder, line)
    return folder


def copy_to_issue(tc_root, job, text, force=False):
    """뼈대를 일감 폴더에 <일감>_초안뼈대.md 로 둔다. 이미 있으면 덮어쓰지 않는다. 돌려주는 값은 (경로 또는 None, 설명)."""
    folder = issue_folder(tc_root, job)
    if not folder:
        return None, "일감 폴더 규칙을 모르는 일감이라 복사하지 않음"
    dst = os.path.join(folder, "%s_초안뼈대.md" % job["issueKey"])
    if os.path.isfile(dst) and not force:
        return dst, "일감 폴더에 이미 있어 그대로 둠"
    os.makedirs(folder, exist_ok=True)
    vr.write_text_atomic(dst, text)
    return dst, "일감 폴더에 복사"


def make(base, jid, force=False, tc_root=TC_ROOT):
    """뼈대 한 건. 만들었거나 일감 폴더에 새로 복사했으면 (True, 설명), 아니면 (False, 사유)."""
    job_path = os.path.join(base, "queue", jid + ".json")
    work = os.path.join(base, "work", jid)
    job = vr.load_json(job_path)
    steps = job.get("steps") or {}
    if steps.get("verify1") != "완료" or steps.get("verify2") != "완료":
        return False, "검증1·검증2 가 둘 다 끝난 일감이 아님"
    if job.get("draftDir"):
        return False, "이미 초안이 있음 (%s)" % job["draftDir"]
    out = os.path.join(work, NAME)
    made = force or not os.path.isfile(out)
    if made:
        tcs = parse_tc(os.path.join(work, "tc.md"))
        v1 = vr.load_json(os.path.join(work, "verify1.json"))
        v2 = vr.load_json(os.path.join(work, "verify2.json"))
        text, counts = build(job, tcs, v1, v2)
        vr.write_text_atomic(out, text)
    else:
        with open(out, encoding="utf-8") as f:
            text = f.read()
        counts = (job.get("skeleton") or {}).get("counts") or {}
    had = (job.get("skeleton") or {}).get("copy")
    try:
        copy, cmsg = copy_to_issue(tc_root, job, text, force) if tc_root else (None, "복사 안 함")
    except OSError as e:
        copy, cmsg = None, "일감 폴더에 복사하지 못함 (%s)" % type(e).__name__
    if not made and (copy is None or copy == had):
        return False, "이미 뼈대가 있음. " + cmsg
    job = vr.load_json(job_path)          # 그 사이 바뀐 값을 덮지 않게 다시 읽는다
    sk = dict(job.get("skeleton") or {})
    if made:
        sk.update(at=vr.now_iso(), file=NAME, counts=counts)
    if copy:
        sk["copy"] = copy
    job["skeleton"] = sk
    vr.write_json_atomic(job_path, job)
    return True, "%s (%s). %s%s" % (out, ", ".join("%s %d" % kv for kv in counts.items()), cmsg,
                                    ": " + copy if copy else "")


def main():
    ap = argparse.ArgumentParser(description="검증2 가 끝난 일감의 초안 뼈대 만들기")
    ap.add_argument("--base", default=vr.DEFAULT_BASE)
    ap.add_argument("--job")
    ap.add_argument("--missing", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--tc-root", default=TC_ROOT, help="일감 폴더 기준 경로. 빈 값이면 복사하지 않는다")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if a.job:
        ids = [a.job]
    elif a.missing:
        ids = sorted(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(a.base, "queue", "*.json")))
    else:
        ap.error("--job 또는 --missing")
    bad = 0
    for jid in ids:
        try:
            ok, msg = make(a.base, jid, a.force, a.tc_root)
        except Exception as e:
            ok, msg, bad = False, "실패 %s: %s" % (type(e).__name__, e), bad + 1
        if ok or a.job or msg.startswith("실패"):
            print("%s  %s  %s" % ("만듦" if ok else "건너뜀", jid, msg))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
