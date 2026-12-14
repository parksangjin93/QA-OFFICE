# -*- coding: utf-8 -*-
"""회사 PC 하네스 첫 시험: 로그인 → 버전·setting.ini md5 읽기 → ACC 사이클 → 다시 읽어 같은지 확인.

설정을 바꾸지 않고 FW 도 올리지 않는다. 이 장비의 ACC 채널 하나만 건드린다.

    ..\\.venv\\Scripts\\python smoke_cycle.py trx3208
"""
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from harness.coterm_source import CotermLogSource, coterm_login   # noqa: E402
from harness.dut import DutConfig, UartDut                   # noqa: E402
from harness.pdu import PduClient, PduRelay                  # noqa: E402
from harness.secrets import dut_password                     # noqa: E402

name = sys.argv[1] if len(sys.argv) > 1 else "trx3208"
conf = yaml.safe_load((Path(__file__).parent / "config" / "duts.yaml").read_text(encoding="utf-8"))
raw = {**(conf.get("defaults") or {}), **[d for d in conf["duts"] if d["name"] == name][0]}
if not str(raw.get("login_user") or "").strip() or not dut_password(name):
    sys.exit("로그인 계정(duts.yaml login_user)이나 비밀번호(config/secrets.yaml)가 비어 있습니다.")
raw["login_password"] = dut_password(name)
known = {f for f in DutConfig.__dataclass_fields__}
cfg = DutConfig(**{k: v for k, v in raw.items() if k in known})

art = Path("C:/qa-bench/log") / name / ("smoke_" + time.strftime("%Y%m%d-%H%M%S"))
src = CotermLogSource(raw["coterm_url"], cfg.serial_port, run_dir=art)
client = PduClient(base_url=raw["pdu_url"], allowed_channels=[cfg.pdu_channel])
relay = PduRelay(client)
relay.preflight({name: cfg.pdu_channel}, {name: raw["pdu_alias"]})
print(f"[{name}] PDU CH{cfg.pdu_channel} 대조 통과, 로그: {art}")

src.start()
dut = UartDut(cfg, src, relay=relay)


def snapshot(tag):
    if not dut._logged_in:
        coterm_login(src.client, cfg.serial_port, cfg.login_user, cfg.login_password)
        dut._logged_in = True
    ver = dut.shell("grep -m1 RecorderFWVersion /tmp/system/actual_setting.ini 2>/dev/null; "
                    "cat /etc/version /version 2>/dev/null | head -1", check=False)
    md5 = dut.shell("md5sum /mnt/user0/config/setting.ini", check=False)
    files = dut.shell("ls --color=never /mnt/user0/config", check=False)
    out = {"ver": ver[1].strip()[:120], "md5": (md5[1].strip().split() or [""])[0], "files": " ".join(files[1].split())}
    print(f"[{tag}] {out}")
    return out


try:
    before = snapshot("전")
    t = time.time()
    dut.acc_cycle()
    dut._logged_in = False                                   # 재부팅했으니 다시 로그인한다
    print(f"[ACC 사이클] {time.time() - t:.0f}초")
    after = snapshot("후")
    same = before["md5"] == after["md5"] and before["files"] == after["files"]
    print("RESULT", "OK" if same else "DIFF", "| md5 같음" if before["md5"] == after["md5"] else "| md5 다름",
          "| 파일 목록 같음" if before["files"] == after["files"] else "| 파일 목록 다름")
finally:
    try:
        st = client.channels().get(int(cfg.pdu_channel))
        if st is not None and not st["on"]:
            relay.set(cfg.pdu_channel, True)
            print("[정리] ACC 가 꺼져 있어 다시 켬")
    finally:
        src.stop()
