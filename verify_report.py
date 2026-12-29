# -*- coding: utf-8 -*-
"""기기 검증 결과 기록 도구 (랙 PC 에서 쓴다).

검토함 queue 의 작업에 검증1(기기 검증)·검증2(검증1 을 반박하는 검토) 결과를 적는다.
장비를 직접 다루지 않는다. 시험은 랙 PC 세션이 하고, 이 도구는 결과를 정해진 형식으로 남기기만 한다.
Jira·GitLab 에는 아무것도 쓰지 않는다. 쓰는 곳은 검토함의 queue\\<작업>.json 과 work\\<작업>\\ 뿐이다.

    python verify_report.py --list
        검증을 기다리는 작업 목록. TC 파일 위치도 같이 나온다.
    python verify_report.py --job <작업 id> --step verify1 --start --by rack-A
        시작 표시(현황판에 '진행 중'으로 보인다).
    python verify_report.py --job <작업 id> --step verify1 --result 결과.json
        결과 기록. 형식이 틀리면 아무것도 쓰지 않고 이유를 알려준다.

    python verify_report.py --job <작업 id> --skip --by <누가> --why "이유"
        이 작업은 기기 검증을 하지 않기로 표시한다. 대기 목록에서 빠지고 현황판에는 '검증 제외'로 보인다.

결과.json 형식:
    {
      "by": "rack-A",                       누가 했는지. 검증2 는 검증1 과 다른 이름이어야 한다.
      "fw": "1.3.0.RC11",                   시험한 펌웨어(검증1 은 필수)
      "summary": "한두 줄 요약",
      "cases": [
        {"no": "TC-01", "outcome": "통과", "evidence": "로그 파일 경로와 줄, 또는 로그 인용", "actual": "실제 나온 값(검증1 만)", "note": "",
         "before": {"outcome": "실패", "evidence": "...", "actual": "...", "note": ""}}   # before 는 수정 전 FW 로도 돌린 TC 만
      ]
    }
  검증1 outcome: 통과 / 실패 / 확인 필요 / 미실행
      미실행은 note 에 이유(예: 에이징 중, 명령 근거 없음).
      확인 필요는 돌려서 동작은 봤지만 맞는 동작인지 판단할 사양 근거가 없을 때 쓴다. evidence 에 본 동작, note 에 무엇을 확인해야 하는지.
  검증2 outcome: 동의 / 반박 / 근거 부족   (반박·근거 부족은 note 에 이유. 다시 돌렸으면 evidence 에 새 로그)
  통과·실패·반박은 evidence 가 있어야 한다. tc.md 에 없는 번호는 받지 않는다.
  검증1 대상은 랙에서 재부팅과 로그만으로 판정되는 TC 다. --list 의 scope 에 나온다. 대상은 전부 다뤄야 한다(안 돌린 것은 미실행으로 적는다).
  tc.md 에 '기대 결과(로그 판정)' 열이 있으면 검증1 은 그 열만 보고 통과·실패를 낸다. '화면·사람 판정' 열은 직접 시험 몫이라 보지 않는다.
  tc.md 에 '검증1 대상' 열이 있으면 그 값을 그대로 따른다. 없는 옛 표는 아래 기준으로 가른다.
  카메라가 필요한 TC, 실행 방법이 수동인 TC, N시간짜리 TC 는 대상이 아니다(--list 의 direct). 적지 않아도 된다.
  빠져 있으면 '직접 시험'(사람이 하는 시험으로 넘김)으로 자동 기록한다.

파이썬 표준 라이브러리만 쓴다.
"""
import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

DEFAULT_BASE = r"\\fs2\TEAM_ds1\FW팀\박상진\검토함"
# 이 파일이 <검토함>\tools\ 안에 있으면 그 검토함을 쓴다. 랙 PC 에서 사람 없이 돌 때는 로컬로 복사해 둔 검토함에서 돈다.
_NEAR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.isdir(os.path.join(_NEAR, "queue")):
    DEFAULT_BASE = _NEAR
KST = timezone(timedelta(hours=9))
OUTCOMES = {"verify1": ("통과", "실패", "확인 필요", "미실행"), "verify2": ("동의", "반박", "근거 부족")}
NEED_EVIDENCE = ("통과", "실패", "확인 필요", "반박")
NEED_NOTE = ("미실행", "확인 필요", "반박", "근거 부족")
DIRECT = "직접 시험"   # 랙에서 자동으로 판정할 수 없어 검증1 대상이 아닌 TC. 도구가 자동으로 채운다.
# 머지 빌드 펌웨어가 떨어지는 곳. <여기>\\<일감 번호>\\<제품>_X<번호>.img 로 쌓인다(fota-portal 의 머지 빌드 설정과 같은 경로).
FW_ROOTS = {
    "CRX3212": r"\\fs2\PROJECT_ds1\202305_CHICAGOIII_CRX3212\400_FW\420_Release\423_MERGE",
    "TRX3208": r"\\fs2\PROJECT_ds1\202501_CHICAGOIII_TRX3208\400_FW\420_Release\423_MERGE",
    "VMC8PRO": r"\\fs2\PROJECT_ds1\202411_CHICAGOIII_VMC8Pro\400_FW\420_Release\423_MERGE",
    "IX3000": r"\\fs2\PROJECT_ds1\202204_ITHACA\400_FW\420_Release\423_MERGE",
    "KP2": r"\\fs2\PROJECT_ds1\202004_PHOENIX\400_FW\420_Release\423_MERGE",
}
# 머지 빌드 폴더가 없는 제품(XVM508)은 사용자가 fw-test-prep 스킬로 태그 빌드를 받는다.
# 그 스킬이 받는 곳(config.json 의 downloadDir)에서 <제품>_<커밋 앞 6자>_<날짜>.img 를 찾는다(2026-12-14).
TAG_BUILD_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "fota-prep")
TAG_BUILD_PRODUCTS = ("XVM508",)
SKIP = "검증 제외"
# 수정 전 FW 로도 돌려 보는 TC 의 구분(2026-12-22). 수정 전에는 실패하고 수정 후에는 통과해야 TC 가 결함을 잡는 것이다.
BEFORE_KINDS = ("원래 증상 재현", "정상 경로")
BEFORE_OUTCOMES = ("통과", "실패", "확인 필요", "미실행")
# 수정 전 FW 실행을 하지 않는 제품: XVM508 은 롤백 방지가 있고 태그 빌드뿐이라 직전 빌드로 내릴 수 없다.
NO_BEFORE_PRODUCTS = ("XVM508",)
# 수정 전 실행을 어떤 FW 로 했는지(2026-12-22). 장비에 있던 빌드가 이 커밋보다 먼저 만들어진 것이면 FW 를 바꾸지 않고 먼저 돌린다.
# 장비에 있던 빌드가 커밋보다 이만큼 넘게 오래됐으면 쓰지 않는다(그 사이 다른 수정이 많이 섞여 비교가 흐려진다). 그때는 직전 빌드를 올린다.
BEFORE_MAX_AGE_DAYS = 14
BEFORE_FROM = ("장비에 있던 빌드", "직전 빌드 설치")
# 검증1 이 올린 수정 FW 를 제품별로 몇 개 보관해 두는 곳(verify_trigger 가 채운다). 빌드 폴더가 정리돼도 직전 빌드를 찾을 수 있다.
FW_CACHE = os.environ.get("QA_FW_CACHE") or os.path.join(os.path.expanduser("~"), ".qa-verify", "fw_cache")
LABEL = {"verify1": "검증1 (기기 검증)", "verify2": "검증2 (반대 검증)"}


def now_iso():
    return datetime.now(KST).replace(microsecond=0).isoformat()


def load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def write_text_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def write_json_atomic(path, data):
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def tc_numbers(work):
    """tc.md 표의 TC 번호를 순서대로."""
    out = []
    with open(os.path.join(work, "tc.md"), encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^\|\s*(TC-\d+)\s*\|", line.strip())
            if m and m.group(1) not in out:
                out.append(m.group(1))
    return out


def before_numbers(work):
    """수정 전 FW 로도 돌려 볼 TC 번호. tc.md 의 '구분' 이 BEFORE_KINDS 로 시작하는 것."""
    out, col = [], None
    with open(os.path.join(work, "tc.md"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip("|"))]
            if col is None:
                if "번호" in cells:
                    col = cells.index("구분") if "구분" in cells else -1
                continue
            if col < 0 or not re.match(r"^TC-\d+$", cells[0]) or cells[0] in out or col >= len(cells):
                continue
            if cells[col].startswith(BEFORE_KINDS):
                out.append(cells[0])
    return out


def before_label(before, after):
    """수정 전·후 판정을 한 낱말로. 뼈대 표와 회귀 후보에 쓴다."""
    b = (before or {}).get("outcome")
    if not b:
        return ""
    if b == "미실행":
        return "수정 전 못 돌림"
    if b == "확인 필요" or after == "확인 필요":
        return "가릴 수 없음"
    if b == "실패" and after == "통과":
        return "수정 확인됨"
    if b == "통과" and after == "통과":
        return "구분 못 함"
    if b == "실패" and after == "실패":
        return "그대로 실패"
    if b == "통과" and after == "실패":
        return "수정 후 나빠짐"
    return ""


def direct_numbers(work):
    """검증1 대상이 아닌 TC 번호 -> 이유. 랙에서 재부팅과 로그만으로 판정할 수 없는 것들이다.

    tc.md 표의 '카메라 필요' 가 예, '실행 방법' 이 수동, '절차' 에 N시간짜리 동작이 있는 TC.
    해당 열이 없으면 그 기준은 건너뛴다(열이 하나도 없으면 전부 검증1 대상).
    """
    out, cols = {}, None
    with open(os.path.join(work, "tc.md"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip("|"))]
            if cols is None:
                if "번호" in cells:
                    cols = dict((name, cells.index(name)) for name in ("카메라 필요", "실행 방법", "절차", "검증1 대상")
                                if name in cells)
                continue
            if not re.match(r"^TC-\d+$", cells[0]) or cells[0] in out:
                continue

            def val(name):
                i = cols.get(name)
                return cells[i] if i is not None and i < len(cells) else ""
            if "검증1 대상" in cols:
                # TC 를 만들 때 대상 여부를 직접 적은 표. 그 값만 따른다.
                v = val("검증1 대상")
                if not v.startswith("예"):
                    m = re.search(r"\((.+)\)", v)
                    out[cells[0]] = (m.group(1).strip() if m else "검증1 대상 아님 표시")[:60]
            elif val("카메라 필요").startswith("예"):
                out[cells[0]] = "카메라 필요"
            elif val("실행 방법").startswith("수동"):
                out[cells[0]] = "수동 TC"
            elif re.search(r"\d+\s*시간", val("절차")):
                out[cells[0]] = "장시간 TC"
    return out


def check(step, res, numbers, job, camera=()):
    """결과 파일이 형식에 맞는지 본다. 틀린 점을 전부 모아 돌려준다."""
    errs = []
    if not isinstance(res, dict):
        return ["결과 파일의 최상위가 객체({...})가 아닙니다"]
    by = str(res.get("by") or "").strip()
    if not by:
        errs.append("by(누가 했는지)가 비어 있습니다")
    if step == "verify1" and not str(res.get("fw") or "").strip():
        errs.append("fw(시험한 펌웨어 버전)가 비어 있습니다")
    if step == "verify2":
        v1 = job.get("verify1") or {}
        if (job.get("steps") or {}).get("verify1") != "완료":
            errs.append("검증1 이 아직 끝나지 않았습니다. 검증2 는 검증1 결과를 보고 합니다")
        elif by and by == v1.get("by"):
            errs.append("검증2 는 검증1 을 한 쪽(%s)과 다른 세션이 해야 합니다" % by)
    cases = res.get("cases")
    if not isinstance(cases, list) or not cases:
        return errs + ["cases 가 비어 있습니다"]
    seen = []
    any_before = False
    for i, c in enumerate(cases):
        if not isinstance(c, dict):
            errs.append("cases[%d] 가 객체가 아닙니다" % i)
            continue
        no, oc = str(c.get("no") or ""), str(c.get("outcome") or "")
        if no not in numbers:
            errs.append("%s: tc.md 에 없는 번호입니다" % (no or "cases[%d]" % i))
            continue
        if no in seen:
            errs.append("%s: 두 번 나옵니다" % no)
        seen.append(no)
        if oc not in OUTCOMES[step]:
            errs.append("%s: outcome 은 %s 중 하나여야 합니다 (받은 값: %s)" % (no, " / ".join(OUTCOMES[step]), oc or "없음"))
            continue
        if oc in NEED_EVIDENCE and not str(c.get("evidence") or "").strip():
            errs.append("%s: %s 인데 evidence(로그 근거)가 없습니다" % (no, oc))
        if oc in NEED_NOTE and not str(c.get("note") or "").strip():
            errs.append("%s: %s 인데 note(이유)가 없습니다" % (no, oc))
        if step == "verify1" and oc in ("통과", "실패", "확인 필요"):
            # actual: 초안 뼈대 요약표의 '실제 나온 값' 칸(2026-12-21). 장비에서 실제로 본 줄·값만 짧게.
            act = str(c.get("actual") or "").strip()
            if not act:
                errs.append("%s: %s 인데 actual(실제 나온 값)이 없습니다. 장비에서 본 줄·값·줄 수를 400자 이내로 적습니다" % (no, oc))
            elif len(act) > 400:
                errs.append("%s: actual 이 너무 깁니다(400자 넘음)" % no)
        bf = c.get("before")
        if step == "verify1" and bf is not None:
            # before: 같은 TC 를 수정 전 FW 로 돌린 결과(2026-12-22). 있을 때만 본다.
            if not isinstance(bf, dict) or str(bf.get("outcome") or "") not in BEFORE_OUTCOMES:
                errs.append("%s: before.outcome 은 %s 중 하나여야 합니다" % (no, " / ".join(BEFORE_OUTCOMES)))
            elif bf["outcome"] == "미실행":
                if not str(bf.get("note") or "").strip():
                    errs.append("%s: before 가 미실행인데 note(이유)가 없습니다" % no)
            else:
                any_before = True
                if not str(bf.get("evidence") or "").strip():
                    errs.append("%s: before 에 evidence(수정 전 FW 로그 근거)가 없습니다" % no)
                ba = str(bf.get("actual") or "").strip()
                if not ba:
                    errs.append("%s: before 에 actual(수정 전 FW 에서 실제 나온 값)이 없습니다" % no)
                elif len(ba) > 400:
                    errs.append("%s: before.actual 이 너무 깁니다(400자 넘음)" % no)
    if step == "verify1" and any_before and not str(res.get("fwBefore") or "").strip():
        errs.append("fwBefore(수정 전 FW 로 돌릴 때 장비에서 읽은 버전)가 비어 있습니다")
    if step == "verify1" and any_before and str(res.get("fwBefore") or "").strip() == str(res.get("fw") or "").strip():
        errs.append("fwBefore 와 fw 가 같습니다. 수정 전 FW 와 수정 FW 는 버전이 달라야 합니다")
    if step == "verify1" and res.get("fwBeforeFrom") not in (None, "") + BEFORE_FROM:
        errs.append("fwBeforeFrom 은 %s 중 하나여야 합니다" % " / ".join(BEFORE_FROM))
    if step == "verify2":
        # points: 초안 뼈대 요약표에 들어가는 TC 별 요점(2026-12-18). tc.md 의 모든 TC 에 하나씩.
        pts = res.get("points")
        if not isinstance(pts, dict):
            errs.append("points(TC 별 요점, {\"TC-01\": \"...\"})가 없습니다. tc.md 의 모든 TC 에 하나씩 적습니다")
        else:
            lack = [n for n in numbers if not str(pts.get(n) or "").strip()]
            if lack:
                errs.append("points 가 빠진 TC %d개: %s%s" % (len(lack), ", ".join(lack[:8]), " 외" if len(lack) > 8 else ""))
            extra = [k for k in pts if k not in numbers]
            if extra:
                errs.append("points 에 tc.md 에 없는 번호: %s" % ", ".join(str(k) for k in extra[:8]))
            long_ = [n for n in numbers if len(str(pts.get(n) or "")) > 300]
            if long_:
                errs.append("points 가 너무 깁니다(300자 넘음): %s" % ", ".join(long_[:8]))
    if step == "verify1":
        missing = [n for n in numbers if n not in seen and n not in camera]
        if missing:
            errs.append("빠진 TC %d개: %s%s (안 돌린 것은 미실행으로 적습니다. --list 의 direct 에 있는 TC 는 안 적어도 됩니다)" % (
                len(missing), ", ".join(missing[:8]), " 외" if len(missing) > 8 else ""))
    return errs


def cell(text):
    return str(text or "").replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def to_markdown(step, job, res, counts, at):
    lines = ["<!-- %s / %s / %s / %s -->" % (job.get("issueKey") or "일감 없음", LABEL[step], res["by"], at), "",
             "# %s — %s" % (job.get("issueKey") or job["id"], LABEL[step]), "",
             "- 실행: %s" % res["by"]]
    if res.get("fw"):
        lines.append("- 펌웨어: %s" % res["fw"])
    has_before = any(isinstance(c.get("before"), dict) for c in res["cases"])
    if has_before:
        lines.append("- 수정 전 펌웨어: %s%s" % (res.get("fwBefore") or "기록 없음", " (%s)" % res["fwBeforeFrom"] if res.get("fwBeforeFrom") else ""))
    lines.append("- 결과: " + " · ".join("%s %d" % (k, counts.get(k, 0)) for k in OUTCOMES[step]))
    if counts.get(DIRECT):
        lines.append("- 검증1 대상 아님(→ 직접 시험): %d건" % counts[DIRECT])
    if res.get("summary"):
        lines += ["", str(res["summary"]).strip()]
    lines += ["", "| 번호 | 결과 | 근거 | 비고 |", "|---|---|---|---|"]
    for c in res["cases"]:
        lines.append("| %s | %s | %s | %s |" % (c["no"], c["outcome"], cell(c.get("evidence")), cell(c.get("note"))))
    if has_before:
        lines += ["", "## 수정 전 펌웨어로 돌린 결과", "",
                  "수정 전에는 실패하고 수정 후에는 통과해야 그 TC 가 이번 수정을 잡는 것입니다.", "",
                  "| 번호 | 수정 전 | 수정 후 | 뜻 | 수정 전 실제 나온 값 | 근거 | 비고 |", "|---|---|---|---|---|---|---|"]
        for c in res["cases"]:
            b = c.get("before")
            if isinstance(b, dict):
                lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                    c["no"], b.get("outcome"), c["outcome"], before_label(b, c["outcome"]),
                    cell(b.get("actual")), cell(b.get("evidence")), cell(b.get("note"))))
    return "\n".join(lines) + "\n"


# XVD-302 는 머지 빌드 폴더가 아니라 CI 산출물 폴더에 커밋별로 쌓인다:
#   <여기>\\<시각>_<sha 6자리>_<날짜>_p<파이프라인>\\FW\\XVD-302_<sha6>_<날짜>.img (X 붙은 것은 XVD-302X)
XVD_ARTIFACTS = r"\\fs2\PROJECT_ds1\202503_XVD-302\400_FW\30_Release\gitlab_artifacts"


def _xvd_firmware(job):
    # fwSha: 이 커밋의 태그 빌드가 없을 때 현황판이 골라 적는, 같은 브랜치의 뒤 빌드 커밋(이 커밋을 포함한다)
    sha6 = str(job.get("fwSha") or job.get("sha") or "")[:6]
    if len(sha6) < 6:
        return []
    out = []
    try:
        dirs = sorted(d for d in os.listdir(XVD_ARTIFACTS) if ("_%s_" % sha6) in d)
    except OSError:
        return []
    for d in dirs[-1:]:                       # 같은 커밋이 여러 번 빌드됐으면 가장 최근 것
        folder = os.path.join(XVD_ARTIFACTS, d, "FW")
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            if not (name.startswith("XVD-302_") and name.endswith(".img")):
                continue
            product = "XVD-302X" if name[:-4].endswith("X") else "XVD-302"
            if product not in (job.get("products") or []):
                continue
            path = os.path.join(folder, name)
            st = os.stat(path)
            out.append({"product": product, "file": path, "sizeMB": round(st.st_size / 1048576),
                        "builtAt": datetime.fromtimestamp(st.st_mtime, KST).replace(microsecond=0).isoformat(),
                        "releaseNote": None})
    return out


def find_firmware(job, base=None):
    """이 일감의 머지 빌드 펌웨어 파일을 찾는다. 찾기만 하고 장비에 올리지 않는다.

    파일 이름만으로는 이 작업의 커밋으로 만든 빌드인지 알 수 없다. 만든 시각과 릴리즈 노트를 같이 돌려주니
    올리기 전에 커밋(sha)과 맞는지 확인한다.
    """
    out = []
    key = job.get("issueKey")
    if not key:
        return out
    if any(str(x).startswith("XVD-302") for x in job.get("products") or []):
        local = os.path.join(base, "fw", key) if base else ""
        if local and os.path.isdir(local):
            for name in sorted(os.listdir(local)):
                if name.startswith("XVD-302_") and name.endswith(".img"):
                    p = os.path.join(local, name)
                    out.append({"product": "XVD-302X" if name[:-4].endswith("X") else "XVD-302", "file": p,
                                "sizeMB": round(os.path.getsize(p) / 1048576), "builtAt": "", "releaseNote": None})
            return out
        return _xvd_firmware(job)
    # 로컬로 복사해 둔 검토함이면 <검토함>\fw\<일감 번호>\ 에 이미지가 같이 와 있다. 그쪽을 먼저 본다.
    local = os.path.join(base, "fw", key) if base else ""
    for product in job.get("products") or []:
        root = FW_ROOTS.get(str(product))
        if local and os.path.isdir(local):
            folder = local
        elif root:
            folder = os.path.join(root, key)
        else:
            continue
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            if not (name.lower().endswith(".img") and name.upper().startswith(str(product).upper() + "_")):
                continue
            path = os.path.join(folder, name)
            note = os.path.join(folder, name[:-4] + "_release_note.html")
            try:
                st = os.stat(path)
            except OSError:
                continue
            out.append({"product": product, "file": path, "sizeMB": round(st.st_size / 1048576),
                        "builtAt": datetime.fromtimestamp(st.st_mtime, KST).replace(microsecond=0).isoformat(),
                        "releaseNote": note if os.path.exists(note) else None})
    sha6 = str(job.get("sha") or "")[:6].lower()
    for product in job.get("products") or []:
        if str(product) not in TAG_BUILD_PRODUCTS or len(sha6) < 6 or any(x["product"] == product for x in out):
            continue
        try:
            names = sorted(os.listdir(TAG_BUILD_DIR))
        except OSError:
            continue
        for name in names:
            if name.lower().endswith(".img") and name.startswith("%s_%s_" % (product, sha6)):
                path = os.path.join(TAG_BUILD_DIR, name)
                st = os.stat(path)
                out.append({"product": product, "file": path, "sizeMB": round(st.st_size / 1048576),
                            "builtAt": datetime.fromtimestamp(st.st_mtime, KST).replace(microsecond=0).isoformat(),
                            "releaseNote": None})
    return out


def _commit_time(job):
    """이 일감 커밋 중 가장 이른 것의 시각. 이보다 먼저 만들어진 빌드에는 이 커밋이 들어 있을 수 없다."""
    ds = sorted(str(c.get("date") or "") for c in job.get("commits") or [] if c.get("date"))
    if not ds:
        return None
    try:
        t = datetime.fromisoformat(ds[0])
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=KST)


def _device_product(device, product):
    # 랙 장비 이름(rack_<이름>)은 앞의 rack_ 을 떼고 제품과 맞춘다(2026-12-29)
    dev = re.sub(r"^rack_", "", str(device or "").lower())
    return not device or re.sub(r"[^a-z0-9]", "", str(product).lower()) == re.sub(r"[^a-z0-9]", "", dev)


def fw_version(product, name):
    """이미지 파일 이름 -> 장비가 보여 주는 버전. XVD-302_dc8d61_261217.img -> dc8d61_261217, IX3000_X834.5.img -> X834.5"""
    stem = name[:-4] if name.lower().endswith(".img") else name
    for pre in ("XVD-302_", str(product).upper() + "_"):
        if stem.upper().startswith(pre.upper()):
            return stem[len(pre):]
    return stem


_NOTE_BRANCH = {}


def note_branch(image_path):
    """머지 빌드 이미지 옆 릴리즈 노트(<이름>_release_note.html|md)의 "브랜치" 값. 노트가 없거나 못 읽으면 ""."""
    if image_path in _NOTE_BRANCH:
        return _NOTE_BRANCH[image_path]
    found = ""
    stem = os.path.splitext(image_path)[0]
    for ext in ("_release_note.html", "_release_note.md"):
        try:
            with open(stem + ext, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        text = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<style.*?</style>", " ", text))
        m = re.search(r"브랜치[\s|:*`]*([A-Za-z0-9_.\-]+)", text)
        found = m.group(1) if m else ""
        break
    _NOTE_BRANCH[image_path] = found
    return found


def before_candidates(job, device=None):
    """이 일감의 커밋 시각보다 먼저 만들어진 같은 제품·같은 계열 빌드 전부. 찾기만 한다.
    커밋보다 먼저 끝난 빌드라 이 커밋은 들어 있지 않다. XVM508 도 넣는다(내려 올리지는 못해도 장비에 있던 빌드인지 가리는 데 쓴다)."""
    when = _commit_time(job)
    if when is None or not job.get("issueKey"):
        return []
    products = [str(p) for p in job.get("products") or []]
    vz = "_vz" in str(job.get("branch") or "").lower()
    mine = set(str(job.get(k) or "")[:6].lower() for k in ("sha", "fwSha")) - set([""])
    # 장비가 받는 이미지: 회사 PC 의 XT 만 X 없는 이미지, 나머지(회사 VZ, 랙 #4 XT, 랙 #5 VZ)는 X 이미지(2026-12-29 랙 실측)
    want_x = {"xvd302_xt": False, "xvd302_vz": True, "rack_xvd302_xt": True, "rack_xvd302_vz": True}.get(str(device or "").lower())
    out = []

    my_branch = str(job.get("branch") or "")

    def add(product, path, t, src, size=None, branch=""):
        name = os.path.basename(path)
        if any(m in name.lower() for m in mine) or not t < when:
            return
        # 다른 브랜치의 머지 빌드는 수정 전 FW 로 쓰지 않는다(2026-12-29). 한 폴더에 여러 브랜치 빌드가 섞여 있다
        # (crx_1.3.x / crx_1.4.x, ithaca_1.0.x / ithaca_2.0.x). 브랜치를 모르는 빌드는 예전대로 둔다.
        if branch and my_branch and branch != my_branch:
            return
        out.append({"product": product, "version": fw_version(product, name), "file": path, "t": t,
                    "sizeMB": round((os.path.getsize(path) if size is None else size) / 1048576),
                    "builtAt": t.replace(microsecond=0).isoformat(), "from": src})

    if any(p.startswith("XVD-302") for p in products):
        try:
            names = os.listdir(XVD_ARTIFACTS)
        except OSError:
            names = []
        for d in names:
            m = re.match(r"^(\d{8}_\d{6})_(VZ_)?([0-9a-f]{6})_\d{6}_p\d+$", d)
            if not m or bool(m.group(2)) != vz or m.group(3) in mine:
                continue
            t = datetime.strptime(m.group(1), "%Y%m%d_%H%M%S").replace(tzinfo=KST)
            if not t < when:
                continue
            folder = os.path.join(XVD_ARTIFACTS, d, "FW")
            try:
                imgs = sorted(os.listdir(folder))
            except OSError:
                continue
            for name in imgs:
                if not (name.startswith("XVD-302_") and name.endswith(".img")):
                    continue
                is_x = name[:-4].endswith("X")
                if want_x is not None and is_x != want_x:
                    continue
                add("XVD-302X" if is_x else "XVD-302", os.path.join(folder, name), t, d)
    for product in products:
        if product.startswith("XVD-302") or not _device_product(device, product):
            continue
        root = FW_ROOTS.get(product)
        folders = []
        if root:
            try:
                folders = [e.path for e in os.scandir(root) if e.is_dir()]
            except OSError:
                folders = []
        elif product in TAG_BUILD_PRODUCTS:
            folders = [TAG_BUILD_DIR]
        for folder in folders:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for e in entries:
                if e.name.lower().endswith(".img") and e.name.upper().startswith(product.upper() + "_"):
                    st = e.stat()
                    add(product, e.path, datetime.fromtimestamp(st.st_mtime, KST), os.path.basename(folder), st.st_size,
                        note_branch(e.path) if root else "")
    # 태그 빌드 제품(XVM508): 받은 폴더는 7일 지나면 비워지므로, 본 적 있는 빌드의 이름·시각을 적어 둔 목록도 본다(이미지는 없다)
    for product in products:
        if product not in TAG_BUILD_PRODUCTS:
            continue
        try:
            seen = load_json(os.path.join(FW_CACHE, product, "seen.json"))
        except (OSError, ValueError):
            seen = {}
        for name, at in sorted(seen.items()):
            try:
                t = datetime.fromisoformat(at)
            except ValueError:
                continue
            if not any(o["product"] == product and o["version"] == fw_version(product, name) for o in out):
                add(product, name, t if t.tzinfo else t.replace(tzinfo=KST), "본 적 있는 태그 빌드", 0)
    # 보관해 둔 이미지: 빌드 폴더에서 지워진 것도 여기 남아 있을 수 있다
    for product in products:
        folder = os.path.join(FW_CACHE, re.sub(r"[^A-Za-z0-9_-]", "", product))
        try:
            names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".img"))
        except OSError:
            continue
        for name in names:
            try:
                meta = load_json(os.path.join(folder, name + ".json"))
                t = datetime.fromisoformat(meta["builtAt"])
            except (OSError, ValueError, KeyError):
                continue
            if product.startswith("XVD-302"):
                is_x = name[:-4].endswith("X")
                if ("_VZ_" in name.upper()) != vz or (want_x is not None and is_x != want_x) or (product == "XVD-302X") != is_x:
                    continue
            elif not _device_product(device, product):
                continue
            if not any(o["product"] == product and o["version"] == fw_version(product, name) for o in out):
                add(product, os.path.join(folder, name), t if t.tzinfo else t.replace(tzinfo=KST), "보관: " + str(meta.get("from") or ""),
                    branch=str(meta.get("branch") or ""))
    return out


def find_prev_firmware(job, base=None, device=None, local_only=False):
    """수정 전 FW: 이 일감의 커밋 시각보다 먼저 만들어진 같은 제품·같은 계열의 빌드 중 가장 최근 것. 찾기만 한다.

    커밋보다 먼저 끝난 빌드라 이 커밋은 들어 있지 않다. 바로 앞 커밋의 빌드라는 보장은 없다(그 사이 커밋이 빠져 있을 수 있다).
    로컬로 복사해 둔 검토함이면 <검토함>\\fw_prev\\<일감 번호>\\ 만 본다. device 를 주면 그 장비가 받는 이미지만 돌려준다.
    """
    key = job.get("issueKey")
    if not key:
        return []
    local = os.path.join(base, "fw_prev", key) if base else ""
    if local and os.path.isdir(local):
        try:
            meta = load_json(os.path.join(local, "prev.json"))
        except (OSError, ValueError):
            meta = {}
        out = []
        for name in sorted(os.listdir(local)):
            if name.lower().endswith(".img"):
                p = os.path.join(local, name)
                m = (meta.get("files") or {}).get(name) or {}
                out.append({"product": m.get("product", ""), "file": p, "sizeMB": round(os.path.getsize(p) / 1048576),
                            "builtAt": m.get("builtAt", ""), "from": m.get("from", "")})
        return out
    if local_only:
        return []
    best = {}
    for c in before_candidates(job, device):
        if c["product"] in NO_BEFORE_PRODUCTS:
            continue
        k = "XVD" if c["product"].startswith("XVD-302") else c["product"]
        if k not in best or c["t"] > best[k][0]["t"]:
            best[k] = [c]
        elif c["t"] == best[k][0]["t"] and c["from"] == best[k][0]["from"]:
            best[k].append(c)                 # XVD 한 빌드 폴더의 X / X 아닌 이미지
    return [dict((kk, v) for kk, v in c.items() if kk not in ("t", "version")) for cs in best.values() for c in cs]


def known_before(job, base):
    """로컬 검토함 복사본의 fw_prev\\<일감>\\prev.json 에 적어 둔 '이 커밋보다 먼저 만들어진 빌드' 목록."""
    try:
        return load_json(os.path.join(base, "fw_prev", str(job.get("issueKey")), "prev.json")).get("known") or []
    except (OSError, ValueError):
        return []


def before_on_device(job, base, version):
    """장비에 지금 있는 버전을 수정 전 FW 로 써도 되는지. 그 버전의 빌드가 이 커밋보다 먼저 만들어진 것으로 확인될 때만 된다."""
    v = str(version or "").strip()
    for pre in ["XVD-302_"] + [str(p).upper() + "_" for p in job.get("products") or []]:
        if v.upper().startswith(pre.upper()):
            v = v[len(pre):]
    if not v:
        return {"usable": False, "why": "버전이 비어 있음"}
    mine = set(str(job.get(k) or "")[:6].lower() for k in ("sha", "fwSha")) - set([""])
    if any(m in v.lower() for m in mine):
        return {"usable": False, "why": "장비에 이미 이 일감의 수정 FW 가 있음"}
    when = _commit_time(job)
    for k in known_before(job, base):
        if str(k.get("version") or "").lower() == v.lower():
            try:
                age = (when - datetime.fromisoformat(k["builtAt"])).days if when else 0
            except (KeyError, ValueError, TypeError):
                age = 0
            if age > BEFORE_MAX_AGE_DAYS:
                return {"usable": False, "why": "장비에 있던 빌드가 커밋보다 %d일 앞선 것이라 쓰지 않음(%d일까지)" % (age, BEFORE_MAX_AGE_DAYS)}
            return {"usable": True, "version": v, "builtAt": k.get("builtAt"), "from": k.get("from"),
                    "why": "이 커밋보다 먼저 만들어진 빌드(%s, %s)" % (k.get("builtAt"), k.get("from"))}
    return {"usable": False, "why": "이 버전이 커밋보다 먼저 만들어진 빌드인지 확인할 수 없음(빌드 목록에 없음)"}


def cmd_list(base):
    rows = []
    for path in sorted(glob.glob(os.path.join(base, "queue", "*.json"))):
        try:
            job = load_json(path)
        except (OSError, ValueError):
            continue
        st = job.get("steps") or {}
        if st.get("tc") != "완료" or st.get("verify1") == SKIP:
            continue
        if st.get("verify1") != "완료":
            todo = "verify1"
        elif st.get("verify2") != "완료":
            todo = "verify2"
        else:
            continue
        work = os.path.join(base, "work", str(job.get("id")))
        try:
            nums, cam = tc_numbers(work), direct_numbers(work)
        except OSError:
            nums, cam = [], {}
        try:
            bnums = [n for n in before_numbers(work) if n not in cam]
        except OSError:
            bnums = []
        prev = find_prev_firmware(job, base, local_only=True) if todo == "verify1" else []
        known = known_before(job, base) if todo == "verify1" else []
        rows.append({"job": job.get("id"), "issueKey": job.get("issueKey"), "products": job.get("products"),
                     "branch": job.get("branch"), "sha": str(job.get("sha"))[:8],
                     "fwSha": str(job.get("fwSha"))[:8] if job.get("fwSha") else None, "todo": todo,
                     "state": st.get(todo), "tc": os.path.join(work, "tc.md"),
                     "review": os.path.join(work, "review.md"),
                     "scope": [n for n in nums if n not in cam], "direct": [{"no": n, "why": cam[n]} for n in nums if n in cam],
                     "verify1": os.path.join(work, "verify1.md") if todo == "verify2" else None,
                     "verify1By": (job.get("verify1") or {}).get("by"),
                     "commitDate": max([str(c.get("date") or "") for c in job.get("commits") or []] or [""]),
                     "firmware": find_firmware(job, base),
                     # 수정 전 FW 실행(2026-12-22): firmwareBefore 가 비어 있으면 하지 않는다
                     # beforeOnDevice: 장비에 지금 이 버전 중 하나가 있으면 FW 를 바꾸지 않고 수정 전 실행을 먼저 한다(--before-check)
                     "firmwareBefore": prev, "beforeOnDevice": [k.get("version") for k in known],
                     "beforeScope": bnums if (prev or known) else []})
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


def main():
    ap = argparse.ArgumentParser(description="기기 검증 결과 기록")
    ap.add_argument("--base", default=os.environ.get("QA_REVIEW_BASE", DEFAULT_BASE), help="검토함 폴더")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--job")
    ap.add_argument("--step", choices=["verify1", "verify2"])
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--by", default="")
    ap.add_argument("--result")
    ap.add_argument("--skip", action="store_true", help="이 작업은 기기 검증을 하지 않는다")
    ap.add_argument("--why", default="")
    ap.add_argument("--before-check", metavar="버전", help="장비의 지금 버전을 수정 전 FW 로 써도 되는지 본다(--job 과 함께)")
    args = ap.parse_args()
    base = args.base.rstrip("\\/")
    if not os.path.isdir(os.path.join(base, "queue")):
        print("검토함 폴더에 닿지 않습니다: " + base)
        return 2
    if args.list:
        return cmd_list(base)
    if args.job and args.before_check is not None:
        if not re.match(r"^[A-Za-z0-9._-]+$", args.job):
            print("작업 id 형식이 아닙니다")
            return 2
        try:
            job = load_json(os.path.join(base, "queue", args.job + ".json"))
        except FileNotFoundError:
            print("그런 작업이 없습니다: " + args.job)
            return 2
        print(json.dumps(before_on_device(job, base, args.before_check), ensure_ascii=False))
        return 0
    if args.job and args.skip:
        args.step = args.step or "verify1"
    if not args.job or not args.step or not (args.start or args.result or args.skip):
        print("--job, --step 과 함께 --start 또는 --result 가 필요합니다. 목록은 --list")
        return 2
    if not re.match(r"^[A-Za-z0-9._-]+$", args.job):
        print("작업 id 형식이 아닙니다")
        return 2
    job_path = os.path.join(base, "queue", args.job + ".json")
    try:
        job = load_json(job_path)
    except FileNotFoundError:
        print("그런 작업이 없습니다: " + args.job)
        return 2
    steps = job.setdefault("steps", {})
    if steps.get("tc") != "완료":
        print("이 작업은 TC 가 없습니다(리뷰만 하는 작업이거나 아직 리뷰 전). 검증 대상이 아닙니다")
        return 2
    work = os.path.join(base, "work", job["id"])

    if args.skip:
        if not args.by.strip() or not args.why.strip():
            print("--skip 에는 --by(누가 정했는지)와 --why(이유)가 필요합니다")
            return 2
        if steps.get("verify1") in ("완료", "진행 중"):
            print("검증1 이 이미 %s 입니다. 제외로 바꾸지 않았습니다" % steps.get("verify1"))
            return 2
        steps["verify1"] = steps["verify2"] = SKIP
        job["verifySkip"] = {"by": args.by.strip(), "at": now_iso(), "why": args.why.strip()[:300]}
        if job.get("state") == "장비 시험 대기":
            job["state"] = SKIP
        write_json_atomic(job_path, job)
        print("검증 제외로 표시: %s" % job["id"])
        return 0
    if steps.get("verify1") == SKIP:
        print("이 작업은 검증 제외로 표시돼 있습니다 (%s)" % ((job.get("verifySkip") or {}).get("why") or ""))
        return 2

    if args.start:
        if not args.by.strip():
            print("--start 에는 --by(누가 하는지)가 필요합니다")
            return 2
        if args.step == "verify2" and steps.get("verify1") != "완료":
            print("검증1 이 아직 끝나지 않았습니다")
            return 2
        if args.step == "verify2" and args.by.strip() == (job.get("verify1") or {}).get("by"):
            print("검증2 는 검증1 을 한 쪽과 다른 세션이 해야 합니다")
            return 2
        steps[args.step] = "진행 중"
        job[args.step] = {"by": args.by.strip(), "startedAt": now_iso()}
        write_json_atomic(job_path, job)
        print("%s 시작 표시: %s" % (LABEL[args.step], job["id"]))
        return 0

    try:
        res = load_json(args.result)
        numbers = tc_numbers(work)
        camera = direct_numbers(work) if args.step == "verify1" else {}
    except (OSError, ValueError) as e:
        print("파일을 읽지 못했습니다: %s" % e)
        return 2
    errs = check(args.step, res, numbers, job, camera)
    if errs:
        print("기록하지 않았습니다. 고칠 점 %d개:" % len(errs))
        for e in errs:
            print(" - " + e)
        return 1
    res["by"] = str(res["by"]).strip()
    given = set(c["no"] for c in res["cases"])
    res["cases"] += [{"no": n, "outcome": DIRECT, "evidence": "", "note": camera[n] + " — 검증1 대상 아님"}
                     for n in camera if n not in given]
    res["cases"].sort(key=lambda c: numbers.index(c["no"]))
    counts = {}
    for c in res["cases"]:
        counts[c["outcome"]] = counts.get(c["outcome"], 0) + 1
    at = now_iso()
    write_json_atomic(os.path.join(work, args.step + ".json"), dict(res, at=at, jobId=job["id"]))
    write_text_atomic(os.path.join(work, args.step + ".md"), to_markdown(args.step, job, res, counts, at))
    started = (job.get(args.step) or {}).get("startedAt")
    job[args.step] = {"by": res["by"], "at": at, "startedAt": started, "fw": res.get("fw"),
                      "counts": counts, "total": len(numbers)}
    steps[args.step] = "완료"
    write_json_atomic(job_path, job)
    print("%s 기록: %s  %s" % (LABEL[args.step], job["id"], " · ".join("%s %d" % (k, v) for k, v in counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
