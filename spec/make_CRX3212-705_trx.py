# -*- coding: utf-8 -*-
"""CRX3212-705 검증1 (trx3208) 임시 spec. 판정은 uart.log 의 명령 출력으로 한다.
SHELL_CHECK 기대값은 끝에 붙인 완료 표시라서, 하네스 PASS 는 '명령이 돌았다'는 뜻일 뿐이다."""
import sys
sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m

P = "TRX"
T = "v705"

m.CASES["T06"] = m.rows_for("T06", "TC-06 g_serial.ko 존재", [
    m.SC(1, "find /lib/modules/$(uname -r) -name g_serial.ko; echo T06_FIND_DONE", "T06_FIND_DONE"),
], ordered="Y", tag=T, product=P)

m.CASES["T01"] = m.rows_for("T01", "TC-01 인자 없음 -> legacy tacho", [
    m.A("HARD_REBOOT"),
    m.C(1, "RecorderFWVersion", 300),
    m.SC(2, "cat /proc/cmdline; echo T01_CMDLINE_DONE", "T01_CMDLINE_DONE"),
    m.SC(3, "/opt/usb-adb/usb-adb status; echo T01_STATUS_DONE", "T01_STATUS_DONE"),
    m.SC(4, "[ -f /run/usb-adb.active ] && echo ACTIVE_PRESENT || echo ACTIVE_ABSENT", "ACTIVE_(PRESENT|ABSENT)"),
    m.N(5, "USB ADB: daemon did not become ready"),
    m.N(6, "USB ADB: kernel/module version mismatch"),
    m.N(7, "USB ADB: tacho serial is active"),
], ordered="Y", tag=T, product=P)

m.CASES["T03"] = m.rows_for("T03", "TC-03 usb-adb 패키지 구성", [
    m.SC(1, "ls -1 /opt/usb-adb; echo T03_LS_DONE", "T03_LS_DONE"),
    m.SC(2, "ls /etc/init.d/S99crx3212-usb-adb; echo T03_INIT_DONE", "T03_INIT_DONE"),
    m.SC(3, "grep '\"issue\"' /opt/usb-adb/manifest.json; echo T03_GREP_DONE", "T03_GREP_DONE"),
], ordered="Y", tag=T, product=P)

m.CASES["T04"] = m.rows_for("T04", "TC-04 커널 릴리스·모듈", [
    m.SC(1, '[ "$(uname -r)" = "$(cat /opt/usb-adb/kernel.release)" ] && echo KREL_MATCH || echo KREL_MISMATCH',
         "KREL_(MATCH|MISMATCH)"),
    m.SC(2, "find /lib/modules/$(uname -r) -name usb_f_fs.ko; echo T04_FFS_DONE", "T04_FFS_DONE"),
    m.SC(3, "find /lib/modules/$(uname -r) -name g_ffs.ko; echo T04_GFFS_DONE", "T04_GFFS_DONE"),
    m.SC(4, "uname -r; cat /opt/usb-adb/kernel.release; echo T04_REL_DONE", "T04_REL_DONE"),
], ordered="Y", tag=T, product=P)

m.CASES["T08"] = m.rows_for("T08", "TC-08 이더넷 ADB 없음", [
    m.SC(1, "[ -e /usr/sbin/adbd_eth ] && echo ETH_PRESENT || echo ETH_ABSENT", "ETH_(PRESENT|ABSENT)"),
    m.SC(2, "[ -e /etc/init.d/S99ethernet-adb ] && echo ETHHOOK_PRESENT || echo ETHHOOK_ABSENT",
         "ETHHOOK_(PRESENT|ABSENT)"),
], ordered="Y", tag=T, product=P)

m.CASES["T09"] = m.rows_for("T09", "TC-09 수동 설치 훅 없음", [
    m.SC(1, "grep -h '^# USB-ADB legacy boot hook$' /etc/init.d/S50mosquitto 2>/dev/null; echo HOOK_CHECK_DONE",
         "HOOK_CHECK_DONE"),
    m.SC(2, "[ -e /mnt/user0/usb-adb ] && echo MANUAL_PRESENT || echo MANUAL_ABSENT", "MANUAL_(PRESENT|ABSENT)"),
], ordered="Y", tag=T, product=P)

if __name__ == "__main__":
    ids = sys.argv[2].split(",")
    m.build(sys.argv[1], ids)
