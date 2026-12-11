# -*- coding: utf-8 -*-
"""ACC 채널 하나를 같이 쓰는 장비들에서, 끄기·켜기가 모두 반영되는지 본다. VCC 는 건드리지 않는다.

    ..\\.venv\\Scripts\\python acc_probe2.py 10 vmc8pro trx3208
"""
import re
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from harness.coterm_source import CotermLogSource   # noqa: E402
from harness.pdu import PduClient                    # noqa: E402

off_s = float(sys.argv[1])
names = sys.argv[2:]
conf = yaml.safe_load((Path(__file__).parent / "config" / "duts.yaml").read_text(encoding="utf-8"))
duts = [x for x in conf["duts"] if x["name"] in names]
chs = {int(d["pdu_channel"]) for d in duts}
assert len(chs) == 1, "같은 채널을 쓰는 장비만 함께 시험한다"
ch = chs.pop()
url = duts[0]["pdu_url"]
client = PduClient(base_url=url, allowed_channels=[ch])
for d in duts:                                    # 같은 채널을 쓰므로 장비마다 따로 대조한다
    client.preflight({d["name"]: ch}, {d["name"]: d["pdu_alias"]})

OFF_RX = re.compile(r"ACC Remove")
ON_RX = re.compile(r"ACC Detect|System turned on by ACC|Ignition changed 0 -> 1|-> NET_IGNITION_ON")
stamp = time.strftime("%Y%m%d-%H%M%S")
srcs = {}
for d in duts:
    s = CotermLogSource(d["coterm_url"], d["serial_port"], run_dir=Path("C:/qa-bench/log") / d["name"] / ("acc_probe_" + stamp))
    s.start()
    srcs[d["name"]] = s


def watch(rx, secs):
    found = {}
    end = time.time() + secs
    while time.time() < end and len(found) < len(srcs):
        for n, s in srcs.items():
            if n in found:
                continue
            ln = s.next_line(0.1)
            if ln and rx.search(ln.text):
                found[n] = ln.text[:100]
    return found


try:
    client.set_channel(ch, False, verify=False)
    t = time.time()
    print(f"{time.strftime('%H:%M:%S')} CH{ch} 끔")
    for n, v in watch(OFF_RX, 15).items():
        print(f"  {n}: {v}")
    time.sleep(max(0.0, off_s - (time.time() - t)))
    for s in srcs.values():
        s.drain()
    client.set_channel(ch, True, verify=False)
    print(f"{time.strftime('%H:%M:%S')} CH{ch} 켬 (끈 지 {time.time() - t:.0f}초)")
    on = watch(ON_RX, 30)
    for n in srcs:
        print(f"  {n}: {'켜짐 반영 - ' + on[n] if n in on else '켜짐 로그 없음 (30초)'}")
    print("RESULT", "BOTH_OK" if len(on) == len(srcs) else "ON_NOT_SEEN")
finally:
    for s in srcs.values():
        s.stop()
