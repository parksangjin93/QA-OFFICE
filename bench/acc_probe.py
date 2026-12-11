# -*- coding: utf-8 -*-
"""ACC 릴레이가 끄기·켜기 둘 다 장비에 반영되는지 본다. VCC 는 건드리지 않는다.

    ..\\.venv\\Scripts\\python acc_probe.py trx3208 10
"""
import re
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from harness.coterm_source import CotermLogSource   # noqa: E402
from harness.pdu import PduClient                    # noqa: E402

name = sys.argv[1] if len(sys.argv) > 1 else "trx3208"
off_s = float(sys.argv[2]) if len(sys.argv) > 2 else 10
conf = yaml.safe_load((Path(__file__).parent / "config" / "duts.yaml").read_text(encoding="utf-8"))
d = [x for x in conf["duts"] if x["name"] == name][0]
ch = int(d["pdu_channel"])
client = PduClient(base_url=d["pdu_url"], allowed_channels=[ch])
client.preflight({name: ch}, {name: d["pdu_alias"]})

OFF_RX = re.compile(r"ACC Remove|Ignition changed 1 -> 0|ACC status changed to 0")
ON_RX = re.compile(r"ACC Insert|Ignition changed 0 -> 1|ACC status changed to 1|-> NET_IGNITION_ON|POWER OFF.*cancel", re.I)

art = Path("C:/qa-bench/log") / name / ("acc_probe_" + time.strftime("%Y%m%d-%H%M%S"))
src = CotermLogSource(d["coterm_url"], d["serial_port"], run_dir=art)
src.start()


def watch(rx, secs):
    end = time.time() + secs
    while time.time() < end:
        ln = src.next_line(0.5)
        if ln and rx.search(ln.text):
            return ln.text[:120]
    return None


try:
    t = time.time()
    client.set_channel(ch, False, verify=False)
    print(f"{time.strftime('%H:%M:%S')} CH{ch} 끔")
    got = watch(OFF_RX, 15)
    print(f"  끄기 반영: {'예 - ' + got if got else '아니오 (15초 안에 ACC 꺼짐 로그 없음)'}")
    time.sleep(max(0.0, off_s - (time.time() - t)))
    src.drain()                                   # 끄기 때 쌓인 줄을 버린다(켜기 판정에 섞이지 않게)
    client.set_channel(ch, True, verify=False)
    print(f"{time.strftime('%H:%M:%S')} CH{ch} 켬 (끈 지 {time.time() - t:.0f}초)")
    got = watch(ON_RX, 20)
    print(f"  켜기 반영: {'예 - ' + got if got else '아니오 (20초 안에 ACC 켜짐 로그 없음)'}")
    print("RESULT", "BOTH_OK" if got else "ON_NOT_SEEN")
finally:
    src.stop()
    print("로그:", art)
