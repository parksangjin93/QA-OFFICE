# -*- coding: utf-8 -*-
"""CRX3212-698 검증1 (trx3208) 임시 spec. 판정은 uart.log 를 직접 읽어서 한다.
- T02 : TC-02 (TC-01 조건) + TC-04 (같은 조건, 키 없음 확인)
- T34A/T34B : TC-34 1차(DTADAS_ENABLE=0) / 2차(DTADAS_ENABLE=1)
- T10 : TC-10 (EBA=1, PCW=1)
- T11 : TC-11 (EBA 키 없음, PCW=1)
ACTION 은 하네스가 CHECK 보다 먼저 전부 실행한다. WAIT:<초> 로 부팅 뒤 로그를 모은다(harness/dut.py WAIT)."""
import sys
sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m

P = "TRX"
T = "v698,fresh_boot"
INI = "/mnt/user0/config/setting.ini"
ACT = "/tmp/system/actual_setting.ini"
BASE = ["DTADAS_ENABLE=1", "DTADAS_CHANNEL=0"]
NOKEY = r"^(DTADAS_EBA_|DTADAS_TO_|DTADAS_TRAFFIC_LIGHT_|DTADAS_STOP_SIGN_WATCH_DISTANCE|DTADAS_STOP_SIGN_PASS_MARGIN)"


def case(tc, name, kvs, wait, extra):
    steps = [m.S(kv) for kv in kvs] + [m.A("HARD_REBOOT"), m.A(f"WAIT:{wait}"),
                                       m.C(1, "RecorderFWVersion", 300)]
    steps += extra
    return m.rows_for(tc, name, steps, ordered="Y", tag=T, product=P)


def dump(no, tc):
    return [m.SC(no, f"grep -nE '^DTADAS_' {INI}; echo {tc}_INI_DONE", f"{tc}_INI_DONE"),
            m.SC(no + 1, f"grep -nE '^DTADAS_' {ACT}; echo {tc}_ACT_DONE", f"{tc}_ACT_DONE")]


m.CASES["T02"] = case("T02", "TC-02/TC-04 TRX3208 기본 로딩, 기본값", BASE, 300, [
    m.SC(2, "ls /mnt/mmc0/dtai; echo T02_LS_DONE", "T02_LS_DONE"),
    m.SC(3, f"grep -cE '{NOKEY}' {INI}; echo T02_NOKEY_DONE", "T02_NOKEY_DONE"),
] + dump(4, "T02"))

m.CASES["T34A"] = case("T34A", "TC-34 1차 DTADAS_ENABLE=0", ["DTADAS_ENABLE=0"], 240, [
    m.C(2, "BSD statistics", 400),
] + dump(3, "T34A"))

m.CASES["T34B"] = case("T34B", "TC-34 2차 DTADAS_ENABLE=1", ["DTADAS_ENABLE=1"], 240, [
    m.C(2, "BSD statistics", 400),
] + dump(3, "T34B"))

m.CASES["T10"] = case("T10", "TC-10 EBA=1, PCW=1", BASE + ["DTADAS_EBA_ENABLE=1", "DTADAS_PCW_ENABLE=1"], 180, [
    m.C(2, "pcw_enable(", 300),
] + dump(3, "T10"))

m.CASES["T11"] = case("T11", "TC-11 EBA 키 없음, PCW=1", BASE + ["DTADAS_PCW_ENABLE=1"], 180, [
    m.C(2, "pcw_enable(", 300),
    m.SC(3, f"grep -c '^DTADAS_EBA_ENABLE' {INI}; echo T11_EBA_DONE", "T11_EBA_DONE"),
] + dump(4, "T11"))

# 1차 적용 실패(DTADAS_ENABLE 를 넣을 자리가 없음) 뒤 나눠서 한 번만 다시 시도하는 묶음
m.CASES["T02S"] = case("T02S", "TC-02/TC-04 재시도 (DTADAS_ENABLE=1 만)", ["DTADAS_ENABLE=1"], 300, [
    m.SC(2, "ls /mnt/mmc0/dtai; echo T02_LS_DONE", "T02_LS_DONE"),
    m.SC(3, f"grep -cE '{NOKEY}' {INI}; echo T02_NOKEY_DONE", "T02_NOKEY_DONE"),
] + dump(4, "T02S"))
m.CASES["T10S"] = case("T10S", "TC-10 재시도 (EBA=1, PCW=1 만)", ["DTADAS_EBA_ENABLE=1", "DTADAS_PCW_ENABLE=1"], 180, [
    m.C(2, "pcw_enable(", 300),
] + dump(3, "T10S"))
m.CASES["T11S"] = case("T11S", "TC-11 재시도 (PCW=1 만)", ["DTADAS_PCW_ENABLE=1"], 180, [
    m.C(2, "pcw_enable(", 300),
    m.SC(3, f"grep -c '^DTADAS_EBA_ENABLE' {INI}; echo T11_EBA_DONE", "T11_EBA_DONE"),
] + dump(4, "T11S"))

if __name__ == "__main__":
    m.build(sys.argv[1], sys.argv[2].split(","))
