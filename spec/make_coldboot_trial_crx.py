import sys; sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m
m.CASES["CB02"] = m.rows_for("CB02", "COLD_BOOT 실기 확인(CRX3212): ACC 차단 -> 종료 -> VCC 10초 차단 -> 재인가 -> 부팅",
                             [m.A("COLD_BOOT"), m.C(1, "Loader Start", 120), m.C(2, "(LogWriter) BOOT", 300), m.SC(3, "uname -s", "Linux")],
                             ordered="Y", tag="bench", product="CRX")
m.build(r"C:\qa-bench\spec\coldboot_trial_crx.xlsx", ["CB02"])
