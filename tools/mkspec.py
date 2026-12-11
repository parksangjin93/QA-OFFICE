# -*- coding: utf-8 -*-
"""CRX3212-674 검증1 용 임시 spec 생성. spec_v2.xlsx 와 같은 열 구성. 원본 시트는 건드리지 않는다."""
import sys
import openpyxl

HEADERS = ["출처", "TC_ID", "PRODUCT", "TC_NAME", "TEST_PURPOSE", "STEP", "TEST_METHOD", "TYPE", "VALUE",
           "FAIL", "TIMEOUT", "TIMEOUT_FROM", "MATCH", "ORDERED", "SCOPE", "TAG", "CAPTURE", "BLOCKED_BY", "비고"]
PROD = "CRX,TRX,VMC"


def rows_for(tc_id, name, steps, ordered="N", tag="v674", product=PROD):
    out = []
    for (no, method, typ, value, timeout, tfrom, match, scope) in steps:
        out.append(["verify1", tc_id, product, name, "CRX3212-674 검증1", no, method, typ, value, "",
                    timeout, tfrom, match, ordered, scope, tag, "", "", ""])
    return out


def S(key_val):            # SETTING (없으면 추가)
    return (0, f"설정 {key_val}", "SETTING", "+" + key_val, None, "ACTION", "CONTAINS", "")


def A(action):
    return (0, f"자극 {action}", "ACTION", action, None, "", "", "")


def C(no, value, timeout=300, tfrom="ACTION", match="CONTAINS", method=""):
    return (no, method or value, "CHECK", value, timeout, tfrom, match, "")


def N(no, value, method=""):
    return (no, method or f"없어야 함: {value}", "ABSENT", value, None, "ACTION", "CONTAINS", "TC")


CASES = {}

CASES["V01"] = rows_for("V01", "TC-01 부팅 로그 BSD LIB 2.0.0", [
    A("ACC_CYCLE"),
    C(1, "(bsd-lib) library version : CHI_DB_DT0_2.0.0"),
    C(2, r"_DtegAIBSD2Configure:0x(?!0+\b)[0-9a-fA-F]+", match="REGEX"),
    C(3, r"(?<![_A-Za-z])DtegAIBSD2Configure\s*$", match="REGEX"),
    C(4, "UpdateConfig i:7 zone_usage:"),
    N(5, "symbol is not found"),
], tag="v674,fresh_boot")


def SC(no, cmd, expect, method=""):      # SHELL_CHECK (ORDERED=Y 에서만)
    return (no, method or cmd, "SHELL_CHECK", f"{cmd}::{expect}", 30, "ACTION", "REGEX", "")


ACT = "/tmp/system/actual_setting.ini"


def setting_case(tc_id, name, kvs, dump, product=PROD):
    """설정 추가 -> HARD_REBOOT -> BSD 설정 전달까지 기다림 -> 실행 중 설정 덤프.
    통과·실패는 하네스 스텝이 아니라 uart.log 를 직접 읽어 정한다 (analyze.py)."""
    steps = [S(kv) for kv in kvs] + [
        A("HARD_REBOOT"),
        C(1, "UpdateConfig i:7 zone_usage:", 300),
        C(2, r"(?<![_A-Za-z])DtegAIBSD2Configure\s*$", 60, "PREV_STEP", "REGEX"),
        SC(3, f"grep -E '{dump}' {ACT}", "BSD_CAM"),
    ]
    return rows_for(tc_id, name, steps, ordered="Y", tag="v674,fresh_boot", product=product)


def sq(cam):      # PT2 사각형 (0,0)(1,0)(1,1)(0,1)
    return [f"BSD_CAM{cam}_PT2_X1=1", f"BSD_CAM{cam}_PT2_X2=1", f"BSD_CAM{cam}_PT2_Y2=1", f"BSD_CAM{cam}_PT2_Y3=1"]


def tri(cam):     # PT2 삼각형 (0,0)(1,0)(0,1)
    return [f"BSD_CAM{cam}_PT2_X1=1", f"BSD_CAM{cam}_PT2_Y2=1"]


CAMS = (3, 4, 5, 6)
kv = []
for c in CAMS:
    kv += [f"BSD_CAM{c}_PT2_NUM=4"] + sq(c)
CASES["V03"] = setting_case("V03", "TC-03 PT2_USE 없이 PT2_NUM=4", kv, r"^BSD_CAM[3-6]_(TYPE|PT2_)")

CASES["V03D"] = setting_case("V03D", "TC-03 DOOR2 (crx3212 CAM6)",
                             ["BSD_CAM6_TYPE=6", "BSD_CAM6_PT2_NUM=4"] + sq(6),
                             r"^BSD_CAM6_(TYPE|PT2_)", product="CRX")

CASES["V08A"] = setting_case("V08A", "TC-08 PT2_NUM=3",
                             ["BSD_CAM4_PT2_USE=1", "BSD_CAM4_PT2_NUM=3"] + tri(4), r"^BSD_CAM4_PT2_")

P12 = [(0.5, 0.1), (0.7, 0.15), (0.85, 0.3), (0.9, 0.5), (0.85, 0.7), (0.7, 0.85),
       (0.5, 0.9), (0.3, 0.85), (0.15, 0.7), (0.1, 0.5), (0.15, 0.3), (0.3, 0.15)]
kv = ["BSD_CAM4_PT2_USE=1", "BSD_CAM4_PT2_NUM=12"]
for i, (x, y) in enumerate(P12):
    kv += [f"BSD_CAM4_PT2_X{i}={x}", f"BSD_CAM4_PT2_Y{i}={y}"]
CASES["V08B"] = setting_case("V08B", "TC-08 PT2_NUM=12", kv, r"^BSD_CAM4_PT2_")

CASES["V12"] = setting_case("V12", "TC-12 일직선 3점(PT0) / 같은 점 4개(PT2)",
                            ["BSD_CAM3_PT0_NUM=3", "BSD_CAM3_PT0_Y0=0.555", "BSD_CAM3_PT0_Y1=0.555",
                             "BSD_CAM3_PT0_Y2=0.555", "BSD_CAM4_PT2_USE=1", "BSD_CAM4_PT2_NUM=4"],
                            r"^BSD_CAM3_PT0_|^BSD_CAM4_PT2_")

kv = []
for c, th in zip(CAMS, ("0.01", "0.99", "0.001", "1.0")):
    kv += [f"BSD_CAM{c}_PT2_USE=1", f"BSD_CAM{c}_PT2_NUM=3"] + tri(c) + [f"BSD_CAM{c}_PT2_IOU_THRESHOLD={th}"]
CASES["V15"] = setting_case("V15", "TC-15 PT2_IOU_THRESHOLD 경계", kv, r"^BSD_CAM[3-6]_PT2_(USE|NUM|IOU)")

CASES["V16"] = setting_case("V16", "TC-16/17 CLASS_USAGE", [
    "BSD_CAM3_CLASS_USAGE=0:0.9,127:0.5",
    "BSD_CAM4_CLASS_USAGE=0:0.9,128:0.5",
    "BSD_CAM5_CLASS_USAGE=0:0.001,1:1.5,-1:0.5,80:0.5,84:0.5",
    "BSD_CAM6_CLASS_USAGE=128:0.5",
], r"^BSD_CAM[3-6]_CLASS_USAGE")

kv = []
for c, n in zip(CAMS, (1, 2, 1, 2)):
    kv += [f"BSD_CAM{c}_PT2_USE=1", f"BSD_CAM{c}_PT2_NUM={n}"]
CASES["V09"] = setting_case("V09", "TC-09 PT2_NUM=1/2", kv, r"^BSD_CAM[3-6]_PT2_(USE|NUM)")

CASES["V07"] = setting_case("V07", "TC-07 PT0_NUM 2/0/-1/13",
                            [f"BSD_CAM{c}_PT0_NUM={n}" for c, n in zip(CAMS, (2, 0, -1, 13))],
                            r"^BSD_CAM[3-6]_PT0_NUM")

kv = []
for c, n in zip(CAMS, (13, -1, 13, -1)):
    kv += [f"BSD_CAM{c}_PT2_USE=1", f"BSD_CAM{c}_PT2_NUM={n}"]
CASES["V10"] = setting_case("V10", "TC-10 PT2_NUM 13/-1", kv, r"^BSD_CAM[3-6]_PT2_(USE|NUM)")

CASES["V11"] = setting_case("V11", "TC-11 좌표 0/1, -0.001/1.001",
                            ["BSD_CAM3_PT1_Y1=0", "BSD_CAM3_PT1_Y2=1",
                             "BSD_CAM3_PT0_X0=-0.001", "BSD_CAM3_PT0_Y1=1.001"],
                            r"^BSD_CAM3_PT[01]_[XY][0-3]")


# ---------------------------------------------------------------- 새 규칙 표(tc.새규칙_시험.md) 용
# 표의 CH0~3 -> 랙의 CAM3~6 (CAM0~2 는 type OFF). TC-35 의 CH4~7 은 CAM4~7 그대로.
DUMP = r"^BSD_CAM[3-7]_(TYPE|PT[0-2]_NUM|PT2_USE|PT2_IOU|EVENT2_OSD|CLASS_USAGE)"
INI = "/mnt/user0/config/setting.ini"
L6 = [(0.3, 0.4), (0.7, 0.4), (0.7, 0.8), (0.55, 0.8), (0.55, 0.55), (0.3, 0.55)]


def pts(cam, zone, points):
    out = []
    for i, (x, y) in enumerate(points):
        out += [f"BSD_CAM{cam}_PT{zone}_X{i}={x}", f"BSD_CAM{cam}_PT{zone}_Y{i}={y}"]
    return out


CASES["N01"] = rows_for("N01", "새TC-01/02/32/34 설정 변경 없이 부팅", [
    A("HARD_REBOOT"),
    C(1, "UpdateConfig i:7 zone_usage:", 300),
    C(2, r"(?<![_A-Za-z])DtegAIBSD2Configure\s*$", 60, "PREV_STEP", "REGEX"),
    C(3, "BSD statistics.. ch6", 400, "PREV_STEP"),
    SC(4, f"grep -cE 'PT[0-2]_NUM|_PT2_|EVENT2_OSD' {INI} /dev/null", r"setting\.ini:\d+"),
    SC(5, f"grep -E '{DUMP}' {ACT}", "BSD_CAM"),
], ordered="Y", tag="v674,fresh_boot")

kv = []
for c in CAMS:
    kv += [f"BSD_CAM{c}_PT2_USE=1", f"BSD_CAM{c}_PT2_NUM=3"] + tri(c)
CASES["N03"] = setting_case("N03", "새TC-03 PT2_NUM=3 삼각형", kv, DUMP)

kv = []
for c in CAMS:
    kv += [f"BSD_CAM{c}_PT2_USE=1", f"BSD_CAM{c}_PT2_NUM=12"] + pts(c, 2, P12)
CASES["N04"] = setting_case("N04", "새TC-04 PT2_NUM=12", kv, DUMP)

for c in CAMS:      # crx3212 용: 채널별로 나눈 TC-04
    CASES[f"N04C{c}"] = setting_case(f"N04C{c}", f"새TC-04 PT2_NUM=12 (CAM{c} 만)",
                                     [f"BSD_CAM{c}_PT2_USE=1", f"BSD_CAM{c}_PT2_NUM=12"] + pts(c, 2, P12), DUMP,
                                     product="CRX")

CASES["N07"] =setting_case("N07", "새TC-07 PT2_NUM=12, 좌표 4점만",
                            ["BSD_CAM6_PT2_USE=1", "BSD_CAM6_PT2_NUM=12"]
                            + pts(6, 2, [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]), DUMP)

CASES["N10"] = setting_case("N10", "새TC-10 L자 6점(CAM3,4) / 새TC-12 EVENT2_OSD=0(CAM6)",
                            ["BSD_CAM3_PT2_NUM=6"] + pts(3, 2, L6) + ["BSD_CAM4_PT2_NUM=6"] + pts(4, 2, L6)
                            + ["BSD_CAM6_PT2_NUM=4"] + pts(6, 2, [(0.3, 0.3), (0.7, 0.3), (0.7, 0.7), (0.3, 0.7)])
                            + ["BSD_CAM6_EVENT2_OSD=0"], DUMP)

CASES["N17"] = setting_case("N17", "새TC-17 PT2_USE=0(CAM4) / 새TC-18 CLASS 0,127(CAM3)",
                            ["BSD_CAM4_PT2_USE=0", "BSD_CAM4_PT2_NUM=6"] + pts(4, 2, L6)
                            + ["BSD_CAM3_CLASS_USAGE=0:0.9,127:0.5"], DUMP)

kv = []
for c in (4, 5, 6, 7):
    kv += [f"BSD_CAM{c}_PT2_USE=1", f"BSD_CAM{c}_PT2_NUM=6"] + pts(c, 2, L6)
CASES["N35"] = setting_case("N35", "새TC-35 CAM4~7 PT2_NUM=6", kv, DUMP, product="TRX,VMC")

CASES["N0506"] = setting_case("N0506", "새TC-05 PT0/PT1_NUM 범위 밖 / 새TC-06 PT2_NUM 13,2,-1",
                              ["BSD_CAM3_PT0_NUM=2", "BSD_CAM5_PT0_NUM=0", "BSD_CAM6_PT0_NUM=-1",
                               "BSD_CAM6_PT1_NUM=13", "BSD_CAM3_PT2_NUM=13", "BSD_CAM4_PT2_NUM=2",
                               "BSD_CAM5_PT2_NUM=-1"], DUMP)

CASES["N0813"] = setting_case("N0813", "새TC-08 좌표 범위 밖(CAM3) / 새TC-13 EVENT2_OSD=2(CAM4)",
                              ["BSD_CAM3_PT0_Y0=-0.001", "BSD_CAM3_PT0_X1=1.001", "BSD_CAM4_EVENT2_OSD=2"],
                              DUMP + r"|^BSD_CAM3_PT0_[XY][0-3]")

CASES["N09"] = setting_case("N09", "새TC-09 일직선 3점(PT0) / 같은 점 4개(PT2), CAM5",
                            ["BSD_CAM5_PT0_NUM=3", "BSD_CAM5_PT0_Y0=0.555", "BSD_CAM5_PT0_Y1=0.555",
                             "BSD_CAM5_PT0_Y2=0.555", "BSD_CAM5_PT2_NUM=4"]
                            + pts(5, 2, [(0.5, 0.5)] * 4), DUMP + r"|^BSD_CAM5_PT0_[XY][0-3]")

CASES["N1415"] = setting_case("N1415", "새TC-14/15 PT2_IOU_THRESHOLD 0.01/0.99/0.001/1.0",
                              [f"BSD_CAM{c}_PT2_IOU_THRESHOLD={th}"
                               for c, th in zip(CAMS, ("0.01", "0.99", "0.001", "1.0"))], DUMP)

CASES["N1920"] = setting_case("N1920", "새TC-19 CLASS 128,-1 등(CAM4,6) / 새TC-20 128 만(CAM5)", [
    "BSD_CAM4_CLASS_USAGE=0:0.9,128:0.5",
    "BSD_CAM6_CLASS_USAGE=0:0.001,1:1.5,-1:0.5,80:0.5,84:0.5",
    "BSD_CAM5_CLASS_USAGE=128:0.5",
], DUMP)

CASES["N21"] = setting_case("N21", "새TC-21 CLASS 40개(CAM3)",
                            ["BSD_CAM3_CLASS_USAGE=" + ",".join(f"{i}:0.9" for i in range(40))], DUMP)


def build(path, ids):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SPEC"
    ws.append(HEADERS)
    for i in ids:
        for r in CASES[i]:
            ws.append(r)
    wb.save(path)
    print("saved", path, ids)


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2].split(","))
