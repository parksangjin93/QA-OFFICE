# -*- coding: utf-8 -*-
"""폰에서 보는 QA 사무실(아티팩트)용 상태 파일을 만든다.

로컬 서버(/api/status)와 office_config.json 을 읽어 mobile\\status.json 을 쓴다. 읽기만 하고 서버 상태를 바꾸지 않는다.
개인 캐릭터는 실행 여부만 남기고 금액과 시트 링크는 뺀다. 로컬 파일을 여는 링크도 뺀다.

    python office_mobile_export.py
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mobile", "status.json")
GROUPS = [("common", "공통 작업"), ("product", "제품 검증"), ("rack", "랙 하네스"), ("personal", "개인")]


def main():
    with urllib.request.urlopen("http://127.0.0.1:8790/api/status", timeout=20) as r:
        st = json.loads(r.read().decode("utf-8"))
    with open(os.path.join(HERE, "office_config.json"), encoding="utf-8-sig") as f:
        conf = json.load(f)
    agents = []
    for a in conf.get("agents") or []:
        s = (st.get("agents") or {}).get(a.get("id"))
        row = {"id": a.get("id"), "name": a.get("name"), "group": a.get("group"),
               "state": "연결 안 됨", "doing": "", "last": "", "lastLines": [], "links": [], "updatedAt": None}
        if s:
            personal = a.get("group") == "personal"
            doing = str(s.get("doing") or "")
            if personal:  # 금액이 들어가는 뒷부분은 버린다
                doing = "\n".join(line.split(" · ")[0] for line in doing.split("\n"))
            row.update({
                "state": s.get("state") or "대기", "doing": doing[:320],
                "last": "" if personal else str(s.get("last") or "")[:300],
                "lastLines": [] if personal else [str(x)[:200] for x in (s.get("lastLines") or [])[:8]],
                "links": [] if personal else [{"label": str(l.get("label"))[:30], "url": l["url"]}
                                              for l in (s.get("links") or [])
                                              if str(l.get("url") or "").startswith("https://")][:3],
                "updatedAt": s.get("updatedAt")})
        agents.append(row)
    pcs = dict((k, {"present": v.get("present"), "stale": v.get("stale"), "heartbeatAt": v.get("heartbeatAt")})
               for k, v in (st.get("pcs") or {}).items())
    data = {"exportedAt": datetime.now(timezone(timedelta(hours=9))).replace(microsecond=0).isoformat(),
            "groups": [{"id": g, "title": t} for g, t in GROUPS], "pcs": pcs, "agents": agents}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print("ok %d agents" % len(agents))
    return 0


if __name__ == "__main__":
    sys.exit(main())
