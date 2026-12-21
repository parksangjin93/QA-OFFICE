# -*- coding: utf-8 -*-
"""CRX3212-697 검증1 (회사 PC, crx3212) 임시 spec.
하네스는 TC 안의 ACTION 을 전부 먼저 하고 판정하므로, TC-07(재부팅 5회)은 P07A~E 다섯 개로 나눈다.
SHELL_CHECK 기대값은 느슨하게 둔다(뒤 스텝이 이어서 돌게). 통과·실패는 uart.log 를 직접 읽어 정한다."""
import sys; sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m

LS_DHCP = "ls -l /var/lib/dhcp"
LS_LEASE = "ls -l /tmp/dhcpd.leases /var/lib/dhcp/dhcpd.leases"


def boot(act="HARD_REBOOT"):
    return [m.A(act), m.C(1, "RecorderFWVersion", 300), m.C(2, "(LogWriter) BOOT", 120, "PREV_STEP")]   # crx3212 는 BSD statistics 를 안 찍음(2026-12-14)


def case(tc_id, name, steps):
    m.CASES[tc_id] = m.rows_for(tc_id, name, steps, ordered="Y", tag="bench", product="CRX")


case("P01", "TC-01 재부팅 후 ls -l /var/lib/dhcp", boot() + [m.SC(3, LS_DHCP, "dhcp")])
case("P02", "TC-02 readlink -f /var/lib/dhcp", boot() + [m.SC(3, "readlink -f /var/lib/dhcp", ".")])
case("P03", "TC-03 재부팅 후 dhcpd.leases 두 경로", boot() + [m.SC(3, LS_LEASE, "dhcpd.leases")])
case("P04", "TC-04 ls -l /var/lib", boot() + [m.SC(3, "ls -l /var/lib", "dhcp")])
for s in "ABCDE":
    case(f"P07{s}", f"TC-07 반복 {'ABCDE'.index(s) + 1}/5: 재부팅 후 TC-01, TC-03",
         boot() + [m.SC(3, LS_DHCP, "dhcp"), m.SC(4, LS_LEASE, "dhcpd.leases")])
# 2026-12-14: crx3212 는 (LogWriter) BOOT 가 RecorderFWVersion 보다 먼저 찍힐 때가 있다(순서 판정이 놓침).
# 다시 돌리는 TC-07 은 준비 줄을 (LogWriter) BOOT 하나로 둔다. 버전 줄은 evid.py 가 부팅 범위에서 찾는다.
for s in "ABCDE":
    case(f"Q07{s}", f"TC-07 반복 {'ABCDE'.index(s) + 1}/5: 재부팅 후 TC-01, TC-03",
         [m.A("HARD_REBOOT"), m.C(1, "(LogWriter) BOOT", 300),
          m.SC(2, LS_DHCP, "dhcp"), m.SC(3, LS_LEASE, "dhcpd.leases")])
case("P08", "TC-08 ACC 차단·재인가 후 TC-01, TC-03",
     boot("ACC_CYCLE") + [m.SC(3, LS_DHCP, "dhcp"), m.SC(4, LS_LEASE, "dhcpd.leases")])

if __name__ == "__main__":
    ids = sys.argv[1].split(",") if len(sys.argv) > 1 else ["P01"]
    out = sys.argv[2] if len(sys.argv) > 2 else r"C:\qa-bench\spec\CRX3212-697_%s.xlsx" % "_".join(ids)
    m.build(out, ids)
