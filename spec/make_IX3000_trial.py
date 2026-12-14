# -*- coding: utf-8 -*-
"""IX3000 하네스 첫 시험(회사 PC, 2026-12-14). 일감과 무관한 점검용 TC.
I01 셸 재부팅, I02 ACC 사이클, I03 설정 한 개 바꾸고 원복."""
import sys; sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m


def case(tc_id, name, steps):
    m.CASES[tc_id] = m.rows_for(tc_id, name, steps, ordered="Y", tag="bench", product="IX")


case("I01", "셸 재부팅 후 부팅 완료와 버전", [m.A("HARD_REBOOT"), m.C(1, "(LogWriter) BOOT", 300), m.SC(2, "cat /version", "VERSION=")])
case("I02", "ACC 차단·재인가 후 부팅 완료와 버전", [m.A("ACC_CYCLE"), m.C(1, "(LogWriter) BOOT", 300), m.SC(2, "cat /version", "VERSION=")])
case("I03", "설정 한 개 바꾸고 부팅 후 값 확인", [m.S("NET_EVENT_ADAS_IGNORE_TIME=61"), m.A("HARD_REBOOT"), m.C(1, "(LogWriter) BOOT", 300),
                                    m.SC(2, "grep -n NET_EVENT_ADAS_IGNORE_TIME= /mnt/user0/config/setting.ini", "=61")])

if __name__ == "__main__":
    ids = sys.argv[1].split(",") if len(sys.argv) > 1 else ["I01", "I02", "I03"]
    m.build(r"C:\qa-bench\spec\IX3000_trial_%s.xlsx" % "_".join(ids), ids)
