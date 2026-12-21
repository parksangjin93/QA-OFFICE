import sys; sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m
m.CASES["CB01"] = m.rows_for("CB01", "COLD_BOOT 실기 확인: ACC 차단 -> 종료 -> VCC 10초 차단 -> 재인가 -> 부팅",
                             [m.A("COLD_BOOT"), m.C(1, "U-Boot 20", 120), m.C(2, "(LogWriter) BOOT", 300), m.SC(3, "cat /version", "VERSION=")],
                             ordered="Y", tag="bench", product="IX")
m.build(r"C:\qa-bench\spec\coldboot_trial.xlsx", ["CB01"])
