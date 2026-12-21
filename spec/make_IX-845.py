# -*- coding: utf-8 -*-
"""IX-845 검증1 (ix3000, 커밋 빌드 X845.1). 판정은 uart.log 를 직접 읽어서 한다.
T01 = TC-01, T02 = TC-02, T03 = TC-03(재부팅 후 10분 관찰), T04_01..10 = TC-04 ACC 사이클 10회."""
import sys; sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m

ADAS_P1 = '"ADAS":"DA_2.3.0.RC3.P1"'
ADAS_RC3 = '"ADAS":"DA_2.3.0.RC3"'   # 닫는 따옴표까지. .P1 줄에는 안 맞는다


def case(tc_id, name, steps):
    m.CASES[tc_id] = m.rows_for(tc_id, name, steps, ordered="Y", tag="bench", product="IX")


case("T01", "TC-01 ADAS 버전 문자열", [
    m.A("HARD_REBOOT"),
    m.C(1, "(LogWriter) BOOT", 300),
    m.C(2, ADAS_P1, 180),
    m.N(3, ADAS_RC3),
    m.SC(4, "cat /version", "VERSION="),
])

case("T02", "TC-02 ADAS 초기화 줄", [
    m.A("HARD_REBOOT"),
    m.C(1, "(LogWriter) BOOT", 300),
    m.C(2, "initialize(0) succeed", 180),
    m.C(3, "ADAS Init() time:", 60, "PREV_STEP"),
    m.C(4, "Initialization done, state=READY", 60, "PREV_STEP"),
])

case("T03", "TC-03 재부팅 후 10분 ADAS 재초기화 없음", [
    m.A("HARD_REBOOT"),
    m.A("WAIT:600"),
    m.C(1, "(LogWriter) BOOT", 60),
    m.C(2, "Initialization done, state=READY", 60, "PREV_STEP"),
])

# HARD_REBOOT 완료 표시가 reboot 를 보낸 직후라 BOOT 줄까지 약 20초 빈다. 부팅 완료 뒤 10분을 넘기도록 660초.
case("T03B", "TC-03 재부팅 후 10분 ADAS 재초기화 없음 (WAIT 660)", [
    m.A("HARD_REBOOT"),
    m.A("WAIT:660"),
    m.C(1, "(LogWriter) BOOT", 60),
    m.C(2, "Initialization done, state=READY", 60, "PREV_STEP"),
    m.SC(3, "cat /version", "VERSION="),
])

for i in range(1, 11):
    case("T04_%02d" % i, "TC-04 ACC 사이클 %d/10" % i, [
        m.A("ACC_CYCLE"),
        m.C(1, "(LogWriter) BOOT", 300),
        m.C(2, "Initialization done, state=READY", 180),
        m.C(3, ADAS_P1, 120),
    ])

if __name__ == "__main__":
    ids = sys.argv[1].split(",")
    name = sys.argv[2]
    m.build(r"C:\qa-bench\spec\IX-845_%s.xlsx" % name, ids)
