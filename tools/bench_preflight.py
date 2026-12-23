# -*- coding: utf-8 -*-
"""콘솔로 붙는 장비(CRX3212·TRX3208·VMC8PRO·XVM508·IX3000)의 검증1 시작 전 점검.

    python bench_preflight.py <장비 이름>      # bench\\config\\duts.yaml 의 name

장비에는 아무것도 보내지 않는다. CoTerm 에서 읽기만 한다(console_list, power_status).
  - 그 장비의 콘솔이 CoTerm 에 열려 있고 연결돼 있는지
  - 콘솔 수신량이 늘고 있는지(최대 45초 지켜본다. 그대로면 장비가 꺼졌거나 멈춘 것으로 본다)
  - ACC·VCC 릴레이가 켜져 있고, 채널 별칭이 duts.yaml 과 맞는지

마지막 줄에 JSON 한 줄을 찍는다: {"ok", "dut", "problems"}. 문제가 없으면 종료 코드 0, 있으면 1.
로그인해서 보는 것(설정 백업이 남았는지 등)은 하지 않는다.
"""
import json
import os
import sys
import time
import urllib.request

import yaml

DUTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bench", "config", "duts.yaml")
WATCH_S, STEP_S = 45, 5


def call(url, name):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": {}}}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                           "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=5) as r:
        data = json.loads(r.read().decode("utf-8"))
    return "".join(str(x.get("text", "")) for x in ((data.get("result") or {}).get("content") or []) if isinstance(x, dict))


def console(url, port):
    for c in json.loads(call(url, "console_list") or "[]"):
        if str(c.get("port", "")).upper() == port.upper():
            return c
    return None


def check(name):
    with open(DUTS, encoding="utf-8") as f:
        conf = yaml.safe_load(f)
    dut = next((d for d in conf.get("duts") or [] if d.get("name") == name), None)
    if dut is None:
        return ["duts.yaml 에 없는 장비: %s" % name]
    url, port = str(dut.get("coterm_url") or ""), str(dut.get("serial_port") or "")
    if not url:
        return ["duts.yaml 에 coterm_url 이 없음(CoTerm 을 거치지 않는 장비는 이 점검으로 볼 수 없음)"]
    problems = []
    try:
        con = console(url, port)
    except Exception as e:
        return ["CoTerm 이 응답하지 않음(%s): %s" % (url, type(e).__name__)]
    if con is None:
        problems.append("%s 콘솔이 CoTerm 에 열려 있지 않음. CoTerm 에서 그 콘솔 탭을 열어야 함" % port)
    elif not con.get("connected"):
        problems.append("%s 콘솔이 CoTerm 에서 연결 끊김" % port)
    else:
        first, grew, t0 = con.get("rx_bytes"), False, time.time()
        while time.time() - t0 < WATCH_S:
            time.sleep(STEP_S)
            try:
                now = (console(url, port) or {}).get("rx_bytes")
            except Exception:
                continue
            if now != first:
                grew = True
                break
        if not grew:
            problems.append("%s 콘솔에 %d초 동안 출력이 없음. 장비가 꺼졌거나 멈췄을 수 있음" % (port, WATCH_S))
    pdu_url = str(dut.get("pdu_url") or "")
    if pdu_url:
        try:
            st = json.loads(call(pdu_url, "power_status"))
            chans = dict((int(c["n"]), c) for c in st.get("ch") or [])
            for label, ch_key, alias_key in (("VCC", "pdu_vcc_channel", "pdu_vcc_alias"), ("ACC", "pdu_channel", "pdu_alias")):
                ch = dut.get(ch_key)
                if not ch:
                    continue
                cur = chans.get(int(ch))
                if cur is None:
                    problems.append("%s 릴레이 CH%s 를 CoTerm 에서 찾지 못함" % (label, ch))
                    continue
                want = str(dut.get(alias_key) or "")
                if want and want.split()[0].lower() not in str(cur.get("alias", "")).lower():
                    problems.append("%s 릴레이 CH%s 의 별칭이 '%s' 임(duts.yaml 은 '%s'). 배선이나 별칭 확인" % (label, ch, cur.get("alias"), want))
                if not cur.get("on"):
                    problems.append("%s 릴레이 CH%s 가 꺼져 있음" % (label, ch))
        except Exception as e:
            problems.append("릴레이 상태를 읽지 못함: %s" % type(e).__name__)
    return problems


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    name = sys.argv[1]
    try:
        problems = check(name)
    except Exception as e:
        problems = ["점검 자체가 실패함: %s: %s" % (type(e).__name__, str(e)[:160])]
    print(json.dumps({"ok": not problems, "dut": name, "problems": problems}, ensure_ascii=False))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
