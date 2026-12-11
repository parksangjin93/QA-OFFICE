# -*- coding: utf-8 -*-
"""CRX3212-705 검증1 (회사 PC, trx3208) 임시 spec. TC-03 만."""
import sys; sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m

ABSENT = [
    "crx3212.usb_mode",
    "USB ADB: kernel/module version mismatch",
    "USB ADB: tacho serial is active; select ADB and reboot",
    "USB ADB: another FunctionFS gadget is active; reboot before switching",
    "USB ADB: device controller unavailable",
    "USB ADB: daemon did not become ready",
    "USB ADB: cleanup failed; USB reserved until reboot",
    "USB ADB: FunctionFS endpoint unavailable",
]

steps = [m.A("HARD_REBOOT"),
         m.C(1, "RecorderFWVersion", 300),
         m.C(2, "BSD statistics", 400, "PREV_STEP"),
         m.SC(3, "cat /version", "VERSION=")]
steps += [m.N(10 + i, s) for i, s in enumerate(ABSENT)]

m.CASES["T03"] = m.rows_for("T03", "TC-03 usb_mode 인자 없이 부팅: USB ADB 오류 줄 0", steps,
                            ordered="Y", tag="bench", product="CRX,TRX")
m.build(r"C:\qa-bench\spec\CRX3212-705_trx.xlsx", ["T03"])
