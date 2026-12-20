"""
DUT 추상화.

테스트 코드는 Dut 인터페이스만 쓴다. Serial / 릴레이를 직접 부르지 않는다.
제품마다 다른 인터페이스는 구현체가 흡수한다.
"""

from __future__ import annotations

import msvcrt
import random
import re
import struct
import tempfile
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from .logsource import LogSource, SerialLogSource, SRC_RE

# --------------------------------------------------------------------------
# 리부팅 자극 스태거링
# --------------------------------------------------------------------------
#
# 2026-09-21 실측: DUT 4대가 물리적으로 CP2108 쿼드 브리지 하나를 공유한다
# (USB 링크 하나, 인터페이스 4개). 여러 대가 동시에 리부팅하면 부팅/종료
# 로그 burst 가 겹쳐 이 브리지의 포트별 FIFO 를 넘긴다 - Python 이나
# Windows 드라이버가 바이트를 보기도 전에 하드웨어 단에서 유실되므로
# flush 주기나 OS 수신 버퍼를 조정해도 안 고쳐졌다.
#
# 전체 사이클(약 80초)을 직렬화하면 4대 병렬 실행의 이점이 없어지므로,
# 리부팅 자극의 '시작 시각'만 프로세스 간에 최소 간격을 두고 스태거링
# 한다. burst 는 각 사이클 시작 후 정해진 시점(수 초~수십 초)에 나므로,
# 시작을 벌리면 burst 끼리 겹칠 확률이 낮아진다.
_ACTION_STAGGER_LOCK_PATH = Path(tempfile.gettempdir()) / "crx_harness_action_stagger.lock"
# 2026-09-21: 10s 로는 부족했다. 실측상 "시작 시각"만 벌려도 그 뒤로는
# 각 DUT 가 TC 마다 다른 소요시간으로 독립적으로 흘러가면서 시간이
# 지날수록 다시 겹친다 (vmc8pro 190초 창에서 나머지 3대가 계속 리부팅
# 중이었음). 간격을 늘려 겹칠 확률 자체를 더 낮춘다. 완전한 보장은
# 아니고, 확률을 줄이는 완화책이라는 점은 그대로다.
ACTION_STAGGER_MIN_GAP_S = 20.0
_STAGGERED_ACTIONS = frozenset({"POWER_CYCLE", "ACC_CYCLE", "COLD_BOOT", "SOFT_CYCLE", "HARD_REBOOT"})


def _stagger_action_start(min_gap_s: float = ACTION_STAGGER_MIN_GAP_S) -> None:
    """다른 DUT 프로세스의 마지막 리부팅 자극 시작 시각과 최소 간격을 둔다.

    프로세스 간에 공유해야 하므로 monotonic 이 아니라 wall clock(time.time())
    을 쓴다.

    2026-09-21 실측: 처음엔 락을 쥔 채로 필요한 만큼 sleep 했는데,
    min_gap_s 를 10s -> 20s 로 올리자마자 'OSError: Resource deadlock
    avoided' 로 TC 가 통째로 깨졌다. msvcrt.locking(LK_LOCK) 의 내장
    재시도는 최대 ~10초(1초 간격 10회)까지만 기다리고 포기하는데, 락을
    쥔 쪽이 20초씩 자고 있으니 뒤에 기다리는 프로세스가 그 한도를
    넘겨버린 것이다. 락 보유 시간을 sleep 에 결합시키면 안 된다.

    그래서 '표(ticket)' 방식으로 바꾼다: 락은 다음 시작 가능 시각을
    읽고-쓰는 짧은 순간에만 쥐고(수 ms), 실제 대기는 락을 놓은 뒤
    프로세스 자신의 sleep 으로 한다. 여러 프로세스가 동시에 와도 각자
    자기 차례(slot)를 예약만 하고 바로 풀어주므로 락 경합 시간이
    min_gap_s 와 무관하게 항상 짧다.

    'a+b' 모드는 write() 가 seek() 위치를 무시하고 항상 파일 끝에 붙는다
    (실제로 이 버그로 타임스탬프가 저장이 안 됐었다). 'r+b' 로 열어야
    seek 한 위치에 그대로 덮어써진다. 파일이 없거나 너무 작으면 먼저
    16바이트로 만들어 둔다.
    """
    if not _ACTION_STAGGER_LOCK_PATH.exists() or \
            _ACTION_STAGGER_LOCK_PATH.stat().st_size < 16:
        with open(_ACTION_STAGGER_LOCK_PATH, "a+b") as init_fh:
            init_fh.seek(0, 2)
            if init_fh.tell() < 16:
                init_fh.write(b"\x00" * (16 - init_fh.tell()))

    with open(_ACTION_STAGGER_LOCK_PATH, "r+b") as fh:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        try:
            fh.seek(8)
            raw = fh.read(8)
            reserved_until = struct.unpack("d", raw)[0] if len(raw) == 8 else 0.0
            now = time.time()
            my_slot = max(now, reserved_until + min_gap_s)
            fh.seek(8)
            fh.write(struct.pack("d", my_slot))
            fh.flush()
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

    wait = my_slot - time.time()
    if wait > 0:
        time.sleep(wait)


class DutTimeout(Exception):
    """기대한 이벤트가 시간 내에 발생하지 않음 -> FW 결함 후보"""


class InfraError(Exception):
    """릴레이/시리얼/케이블 등 장비 문제 -> 테스트 실패로 집계하지 않는다"""


# 자극 구간 로그 버퍼 상한. 정상 사이클 1회가 3000~3800줄이라 예전 4000 은
# 부팅이 한 번만 더 끼어도 앞쪽(SHUTDOWN/UNMOUNT)이 잘렸다 (2026-11-25 crx3212 TC011,
# 워치독 리셋으로 5223줄). 사이클 6회 분량으로 잡는다.
ACTION_BUF_MAX = 24000
ACTION_BUF_DROP = 4000


class SettingError(Exception):
    """SETTING 적용 실패 (키 없음, 값 미반영 등). 원복은 이미 끝난 상태로 올라온다."""


# setting.ini 편집용 awk. busybox 셸에서 돈다.
#  - 섹션(s)이 비면 파일 전체에서 키를 찾는다. 정확히 1개여야 한다.
#  - CRLF 파일이라 줄 끝 \r 을 보존한다. sed 로 바꾸면 \r 이 사라진다.
#  - 이 명령은 임시 파일만 만든다. 설정 파일을 덮는 건 _setting_set 이
#    임시 파일을 검증한 뒤 따로 보내는 cp 다.
#    2026-11-26 trx3208 TC155: 만들기와 덮어쓰기가 한 줄(... > tmp && cat tmp > path)
#    이었는데 UART 에서 글자가 빠져 도착했고, 재시도는 "키 0개"(rc=3)였다.
#    중간이 빠지면 "awk ... > path" 가 되어 설정 파일이 비워질 수 있는 구조였다.
#    그래서 설정 파일로 가는 리다이렉트(>)를 없앴다. cp 는 인자가 깨져도
#    대상 파일을 비우지 않는다 (기존 파일에 덮으므로 inode·권한 유지).
_SET_TMP = "/tmp/harness_set.ini"
_AWK_SET = (
    "awk -v s='{sec}' -v k='{key}' -v v='{val}' "
    "'/^\\[/{{sec=$0;sub(/\\r$/,\"\",sec)}} "
    "{{if((s==\"\"||sec==\"[\"s\"]\")&&index($0,k\"=\")==1)"
    "{{cr=\"\";if(substr($0,length($0),1)==\"\\r\")cr=\"\\r\";print k\"=\"v cr;n++}}else print}} "
    "END{{if(n!=1)exit 3}}' {path} > {tmp}"
)
_AWK_GET = (
    "awk -v s='{sec}' -v k='{key}' "
    "'/^\\[/{{sec=$0;sub(/\\r$/,\"\",sec)}} "
    "(s==\"\"||sec==\"[\"s\"]\")&&index($0,k\"=\")==1"
    # "HVAL" 과 "[" 를 따로 쓴다. 붙여 쓰면 명령 에코에 HVAL[" x "] 가 그대로
    # 찍혀, 에코가 출력에 섞였을 때 " x " 를 값으로 읽는다
    # (2026-11-26 trx3208 TC155). 떼어 쓰면 에코에는 HVAL[ 이 안 나온다.
    "{{x=substr($0,length(k)+2);sub(/\\r$/,\"\",x);print \"HVAL\" \"[\" x \"]\"}} "
    # 끝 표시. 이게 없으면 "키 없음" 이 아니라 명령이 깨진 것이다
    # (2026-11-25 trx3208: 경로가 /mnt/useronfig 로 깨져 도착).
    "END{{print \"HEND\" \"[\" NR \"]\"}}' {path}"
)
# 없는 키 추가용 (SETTING 값 앞의 "+"). 2026-12-03.
#  - _AWK_CNT: 접두어 p 로 시작하는 줄 수를 센다. 새 줄을 넣을 자리를 고르는 데 쓴다.
#  - _AWK_ADD: 파일을 두 번 읽는다. 첫 번째에 p 로 시작하는 마지막 줄 번호를 찾고,
#    두 번째에 그 줄 바로 뒤에 "키=값" 을 한 줄 넣는다. 줄 끝 \r 은 그 줄을 따른다.
#    _AWK_SET 과 같이 임시 파일만 만든다. 덮어쓰기는 검증 뒤 cp 로 따로 한다.
_AWK_CNT = (
    "awk -v s='{sec}' -v p='{pfx}' "
    "'/^\\[/{{sec=$0;sub(/\\r$/,\"\",sec)}} "
    "(s==\"\"||sec==\"[\"s\"]\")&&index($0,p)==1{{n++}} "
    "END{{print \"HCNT\" \"[\" n+0 \"]\"}}' {path}"
)
_AWK_ADD = (
    "awk -v s='{sec}' -v p='{pfx}' -v k='{key}' -v v='{val}' "
    "'FNR==1{{sec=\"\"}} /^\\[/{{sec=$0;sub(/\\r$/,\"\",sec)}} "
    "NR==FNR{{if((s==\"\"||sec==\"[\"s\"]\")&&index($0,p)==1)last=FNR;next}} "
    "{{print}} FNR==last{{cr=\"\";if(substr($0,length($0),1)==\"\\r\")cr=\"\\r\";print k\"=\"v cr;n++}} "
    "END{{if(n!=1)exit 3}}' {path} {path} > {tmp}"
)
_HCNT_RE = re.compile(r"HCNT\[(\d+)\]")
_HVAL_RE = re.compile(r"HVAL\[(.*?)\]")
_HEND_RE = re.compile(r"HEND\[(\d+)\]")
_MD5_RE = re.compile(r"\b([0-9a-f]{32})\b")


@dataclass
class DutConfig:
    name: str = "crx1"
    product: str = "CRX"
    serial_port: str = "COM7"
    baudrate: int = 115200

    login_user: str = "root"
    login_password: str = ""          # 환경변수 DUT_PASSWORD 로 주입한다

    # 프롬프트
    login_prompt: str = r"login:|Password:"
    shell_prompt: str = r"^#|\n#"

    # 타이밍 (실측 기반)
    off_settle_s: float = 8.0         # 잔류 전하 방전. 짧으면 콜드부트가 아니다
    boot_done_pattern: str = r"\(LogWriter\) BOOT"
    boot_timeout_s: float = 300.0
    shutdown_pattern: str = r"\(LogWriter\) SHUTDOWN"
    shutdown_timeout_s: float = 150.0  # 2026-10-19 실측 trx3208/vmc8pro 가 90s 넘겨 상향(TC028/TC166)
    default_timeout_s: float = 60.0

    app_process: str = "dvr_app"
    # 콘솔에 앱 로그가 쉬지 않고 쏟아지는 장비(IX3000)는 아래 상태 기계가 프롬프트를 놓쳐 "로그인 거부됨" 이 난다.
    # true 면 CoTerm 소스에서 정해진 순서(빈 엔터로 정리 → 엔터 → 계정 → 비밀번호)로 천천히 로그인한다(2026-12-14 회사 PC).
    slow_login: bool = False
    relay_channel: int = 0

    # ----- ACC_CYCLE (PDU 로 ACC 라인만 차단) -----
    # PDU 의 실제 채널 번호. relay_channel 에 오프셋을 더해 쓰지 말 것.
    pdu_channel: int = 0
    pdu_alias: str = ""               # power_status 별칭 대조용 (부분 일치)
    # COLD_BOOT 용. VCC(B+) 가 릴레이에 따로 물린 장비만 적는다(2026-12-21 IX3000).
    pdu_vcc_channel: int = 0
    pdu_vcc_alias: str = ""
    vcc_off_s: float = 10.0           # VCC 를 끊어 두는 시간. 짧으면 잔류 전하로 콜드부트가 안 된다

    # 2026-09-10 CRX3212 실측 2회. 타임아웃은 실측의 2배 이상으로 잡았다.
    #   ACC 차단 -> ACC Remove          즉시
    #   ACC Remove -> SHUTDOWN          7.57 / 8.85s
    #   SHUTDOWN -> terminated          11.72 / 6.45s   편차 큼
    #   terminated -> Power down        3.61 / 3.68s
    #   ACC 인가 -> Loader Start        즉시
    #   Loader Start -> BOOT            44.2 / 43.5s
    #
    # acc_remove 는 자극이 먹었는지 보는 관문이다. 이게 안 나오면
    # 배선이 빠졌거나 채널이 틀린 것이므로 FW 실패가 아니라 InfraError 다.
    acc_remove_pattern: str = r"\(micom\) ACC Remove"
    acc_remove_timeout_s: float = 15.0
    app_exit_pattern: str = r"dvr_app is terminated"
    app_exit_timeout_s: float = 40.0
    power_down_pattern: str = r"reboot: Power down"
    # 2026-09-15 CRX3212/TRX3208 동시 실행 실측: 연달아 두 번째로 도는
    # ACC_CYCLE 은 'terminated' 이후 'reboot: Power down' 이 20s 를
    # 넘겨도 안 잡힐 때가 있었다 (실제로는 리부팅이 계속 진행됨).
    # 표본 2개(3.61/3.68s)로 잡은 20s 가 너무 타이트했던 것으로 보여
    # 40s 로 올린다.
    power_down_timeout_s: float = 40.0
    loader_pattern: str = r"Loader Start"
    loader_timeout_s: float = 30.0

    # 자극 치환. 릴레이가 없으면 POWER_CYCLE 을 SOFT_CYCLE 로 바꿔 돌린다.
    #   action_overrides: {POWER_CYCLE: SOFT_CYCLE}
    # 단 SOFT_CYCLE 은 MICOM 이 켜주는 소프트 사이클이라
    # 실제 배터리 분리와 다르다. 릴레이가 붙으면 되돌린다.
    action_overrides: dict = field(default_factory=dict)

    # SETTING 행이 고치는 파일. 4대 모두 부팅 때 이 파일을 읽는다
    # ('(dvr_app) NAND Config Detected. /mnt/user0/config/setting.ini', 2026-11-23 확인).
    # 백업은 사람이 만든 백업들(setting.ini.bak_*)이 있는 /mnt/user0 에 둔다.
    setting_path: str = "/mnt/user0/config/setting.ini"
    setting_bak_path: str = "/mnt/user0/setting.ini.harness_bak"
    config_detected_pattern: str = r"Config Detected\.\s*(\S+)"


class Dut(ABC):
    def __init__(self, cfg: DutConfig, source: LogSource):
        self.cfg = cfg
        self.source = source
        self._last_action_t: float = 0.0
        self.no_stimulus: bool = False
        # 자극 실행 중에 지나간 로그를 보관한다.
        # SOFT_CYCLE 은 종료 완료를 확인하려고 SHUTDOWN 을 기다리는데,
        # 그 줄이 큐에서 빠지면 TC003 이 같은 줄을 다시 찾지 못한다.
        self.action_buf: list = []
        self._recording: bool = False
        self.last_wait_line: str = ""      # wait_log 가 마지막으로 잡은 줄
        # 종료 멈춤(ACC OFF 후 SHUTDOWN 로그 없이 강제 차단) 처리.
        #   shutdown_strict=False : 멈춤을 기록만 하고 부팅까지 진행 -> TC 본 검사 실행
        #   shutdown_strict=True  : 멈춤이면 자극 실패 (TAG=shutdown_strict 인 TC 전용)
        # cycle_notes 는 verdict 가 꺼내서 events.jsonl 에 남긴다.
        self.shutdown_strict: bool = False
        self.cycle_notes: list[dict] = []

    @property
    def last_action_t(self) -> float:
        """TIMEOUT_FROM=ACTION 의 기준 시각"""
        return self._last_action_t

    @abstractmethod
    def do_action(self, action: str) -> None: ...

    def mark_action_done(self) -> None:
        self._last_action_t = self.source.now()


class OfflineDut(Dut):
    """
    캡처된 로그로 판정식을 검증할 때 쓴다.
    자극은 실행하지 않고, 로그에서 해당 이벤트가 이미 일어난 지점을 찾는다.
    """

    # 자극별 앵커. 두 조건을 반드시 지켜야 한다.
    #   1. 자극이 "시작"되는 지점이어야 한다. 끝나는 지점을 잡으면
    #      그 사이에 나온 CHECK 대상을 이미 지나쳐버린다.
    #      예) SOFT_CYCLE 을 'dvr_app is terminated' 로 잡으면
    #          그보다 5초 앞선 SHUTDOWN 을 놓친다.
    #   2. 어떤 TC 의 CHECK 대상과도 겹치면 안 된다.
    #      예) POWER_CYCLE 을 'U-Boot 20' 으로 잡으면
    #          TC001 step1 이 검사할 줄을 앵커가 먼저 소비한다.
    #   ACC_CYCLE 은 규칙 2 를 아슬아슬하게 지킨다. 자극의 시작은
    #   '(micom) ACC Remove' 인데, TC005 가 같은 줄을 CHECK 로 쓰면
    #   앵커가 먼저 소비한다. TC005 판정식을 확인하고, 겹치면
    #   'MICOM_ACC_CHANGE' 나 카운트다운으로 옮길 것.
    #   (live 모드는 action_buf 가 보존하므로 영향 없다)
    ANCHORS = {
        # IX3000 은 "U-Boot 20", "(MICOM) ACC Remove" 로 찍힌다(2026-12-14 회사 PC 에서 추가)
        "POWER_CYCLE": r"Loader Start|U-Boot 20",
        "ACC_CYCLE": r"\((?:micom|MICOM)\) ACC Remove",
        "COLD_BOOT": r"\((?:micom|MICOM)\) ACC Remove",
        "SOFT_CYCLE": r"Record\[INT\] Status Change : \[Off\]",
        "HARD_REBOOT": r"Stopping DHCP server",
    }

    def do_action(self, action: str) -> None:
        pat = self.ANCHORS.get(action.split(":")[0])
        if pat is None:
            self.mark_action_done()
            return
        rx = re.compile(pat)
        while True:
            line = self.source.next_line(0)
            if line is None:
                raise DutTimeout(f"로그에서 자극 지점을 못 찾음: {action} ({pat})")
            if rx.search(line.text):
                self._last_action_t = line.t
                return


class UartDut(Dut):
    """COM 포트 단일 채널. adb 없음."""

    def __init__(self, cfg: DutConfig, source: SerialLogSource, relay=None):
        super().__init__(cfg, source)
        self.src: SerialLogSource = source
        self.relay = relay
        self._logged_in = False
        self._seen: list[str] = []

    # ---------- 로그인 ----------

    def ensure_login(self, timeout: float = 60) -> None:
        """
        로그인 상태를 확정한다.

        상태를 먼저 파악하고 그에 맞는 것만 보낸다.
        마커를 아무 때나 던지면 login 프롬프트에서 그게 계정명으로
        먹혀 Login incorrect 가 난다.

          IDLE  : Enter 만 눌러 상태를 떠본다
          LOGIN : 계정명 전송
          PWD   : 비밀번호 전송
          SHELL : 마커 전송 -> 응답이 오면 확정

        프롬프트 정규식으로 셸을 판정하지 않는다. 로그가 쏟아지는
        장비에서는 잘린 조각이 '#' 로 끝나 오인한다. 마커 응답만 믿는다.
        """
        if self.cfg.slow_login and hasattr(self.src, "client"):
            from .coterm_source import CotermUnavailable, coterm_login
            try:
                coterm_login(self.src.client, self.src.port, self.cfg.login_user, self.cfg.login_password)
            except CotermUnavailable as e:
                raise InfraError(str(e)) from e
            return
        login_rx = re.compile(r"\blogin:")
        pw_rx = re.compile(r"[Pp]assword:")
        prompt_rx = re.compile(r"[#$]\s*$")

        self.src.divert(True)
        self._seen = []
        state = "IDLE"
        tag = None
        attempts = 0
        try:
            deadline = time.monotonic() + timeout
            last_act = 0.0
            self.src.write("\r\n")

            while time.monotonic() < deadline:
                now = time.monotonic()
                line = self.src.next_cmd_line(0.3)

                if line is None:
                    if now - last_act > 3.0:
                        last_act = now
                        if state == "SHELL":
                            tag = f"{random.randint(100000, 999999)}"
                            self.src.write(f"echo PRB_{tag}_OK\r\n")
                        else:
                            self.src.write("\r\n")   # 상태를 떠본다
                    continue

                t = line.text
                self._seen.append(t)
                if len(self._seen) > 80:
                    del self._seen[:30]

                # 마커 응답이 오면 확정. 에코된 입력에는 'echo' 가 들어 있다.
                if tag and f"PRB_{tag}_OK" in t and "echo" not in t:
                    self._logged_in = True
                    return

                # 2026-09-17 실측: 카메라 인증정보 같은 앱 로그에
                # "username:admin password:admin" 처럼 'password:' 가
                # 우연히 들어 있어, 이걸 진짜 비밀번호 프롬프트로 오인해
                # 상태가 꼬이고 결국 '로그인 거부됨' 오탐으로 이어졌다
                # (crx3212 TC009). 출처 태그(dvr_app: 등)가 붙은 줄은
                # 콘솔 프롬프트가 아니라 앱이 찍은 로그이므로, 로그인
                # 판정에서는 아예 제외한다.
                if SRC_RE.match(t):
                    continue

                # PWD 상태(방금 비밀번호를 보낸 직후)가 아니면 우리 로그인
                # 시도와 무관한 문구다. 2026-09-29 crx3212 TC009 재발로 확인:
                # 카메라 인증 로그 줄이 인터리빙으로 태그 접두사와 분리돼
                # SRC_RE 필터를 피해가면서 'Login incorrect'만 단독으로
                # 찍히는 경우가 있었다 - 상태로 한 번 더 걸러낸다.
                if state == "PWD" and "Login incorrect" in t:
                    attempts += 1
                    if attempts >= 2:
                        raise InfraError(
                            f"로그인 거부됨 ({attempts}회). 계정 "
                            f"{self.cfg.login_user!r} 과 비밀번호를 확인하세요.\n"
                            "  DUT_PASSWORD 또는 config/secrets.yaml 값을\n"
                            "  실제 장비 비밀번호와 대조해보세요. 마지막 수신:\n"
                            + "\n".join(f"    | {x[:110]}" for x in self._seen[-8:]))
                    state = "IDLE"
                    tag = None
                    last_act = now
                    continue

                if pw_rx.search(t):
                    if not self.cfg.login_password:
                        raise InfraError(
                            "Password 프롬프트가 떴는데 비밀번호가 비어 있습니다.")
                    if state != "PWD" or now - last_act > 2:
                        state, last_act = "PWD", now
                        self.src.write(self.cfg.login_password + "\r\n")
                elif login_rx.search(t):
                    if state != "LOGIN" or now - last_act > 2:
                        state, last_act = "LOGIN", now
                        tag = None
                        self.src.write(self.cfg.login_user + "\r\n")
                elif state in ("IDLE", "PWD") and prompt_rx.search(t):
                    # 셸일 가능성. 로그가 쏟아지는 도중엔 이 한 줄만으로 단정
                    # 하지 않는다 - 2026-10-06 crx3212 TC039 재현: '#'/'$' 로
                    # 끝나는 로그 조각 바로 뒤에 'login:' 프롬프트가 이어지면서,
                    # 여기서 즉시 보낸 echo 마커가 그 로그인 프롬프트의 계정명
                    # 자리로 들어가 'Login incorrect' 를 유발했다 (echo 문자열
                    # 자체가 로그에 'CRX3212 login: echo PRB_xxx_OK' 로 찍힘).
                    # 상태만 SHELL 후보로 두고, 마커는 로그가 잠잠해진 뒤(아래
                    # line is None 분기)에만 보낸다. 그 사이 login:/Password: 가
                    # 오면 해당 분기가 먼저 걸려 LOGIN/PWD 로 바로 정정된다.
                    state, last_act = "SHELL", now
                    tag = None

            raise InfraError(
                f"셸 응답 없음 ({timeout:.0f}s, 상태 {state}).\n"
                "  TX 배선, 계정/비밀번호, 다른 프로그램의 포트 점유를\n"
                "  확인하세요. 마지막 수신:\n"
                + "\n".join(f"    | {x[:110]}" for x in self._seen[-8:]))
        finally:
            self.src.divert(False)
            self._absorb_divert()

    # ---------- 명령 ----------

    def shell(self, cmd: str, timeout: float = 30, check: bool = True,
              retry: bool = False) -> tuple[int, str]:
        """
        마커로 감싼다. 프롬프트 복귀로 완료를 판단하면 로그가 섞였을 때 오탐한다.
        매번 난수를 붙여야 이전 명령의 잔여 출력과 안 섞인다.

        retry=True: 끝 표시가 안 오면 한 번 다시 보낸다. 장비로 가는 글자가
        빠져 끝 표시가 깨진 경우다 (2026-11-28 실측: "ec __E_x__$?",
        "echo _E_x__$?"). 두 번 실행해도 결과가 같은 명령에만 쓴다.
        """
        if not retry:
            return self._shell_once(cmd, timeout, check)
        try:
            return self._shell_once(cmd, timeout, check)
        except InfraError:
            print(f"[{self.cfg.name}] 경고: 명령 응답 없음 - 한 번 다시 보냄: {cmd[:60]}")
            # 따옴표가 깨져 셸이 입력을 더 기다리는 상태일 수 있다. Ctrl-C 로 끊는다.
            try:
                self.src.write("\x03\r\n")
                time.sleep(1.0)
            except Exception:                                # noqa: BLE001
                pass
            return self._shell_once(cmd, timeout, check)

    def _shell_once(self, cmd: str, timeout: float, check: bool) -> tuple[int, str]:
        if not self._logged_in:
            self.ensure_login()

        tag = f"{random.randint(100000, 999999)}"
        start, end = f"__S_{tag}__", f"__E_{tag}__"

        self.src.divert(True)
        try:
            self.src.write(f"echo {start}; {cmd}; echo {end}$?\r\n")
            body: list[str] = []
            rc = -1
            deadline = time.monotonic() + timeout
            started = False
            while time.monotonic() < deadline:
                line = self.src.next_cmd_line(0.5)
                if line is None:
                    continue
                t = line.text
                if not started:
                    # 에코된 명령줄 자체는 건너뛴다. 에코는 "echo __S_x__; 명령" 꼴이라
                    # 마커 바로 뒤에 ';' 가 온다. 실제 출력 줄에는 ';' 가 없다.
                    # "echo" 글자만 보면, 에코 중간에 장비 로그가 끼어 "echo" 가
                    # 깨졌을 때 에코 줄을 출력 시작으로 잘못 본다
                    # (2026-11-26 trx3208 TC155: 에코 안의 HVAL[" x "] 를 값으로 읽음).
                    if start in t and "echo" not in t and (start + ";") not in t:
                        started = True
                    continue
                m = re.search(rf"{end}(\d+)", t)
                if m:
                    rc = int(m.group(1))
                    break
                body.append(t)
            else:
                self._logged_in = False
                tail = "\n".join(f"    | {x[:110]}" for x in body[-5:]) or "    | (없음)"
                raise InfraError(
                    f"명령 응답 없음 ({timeout}s): {cmd}\n마지막 수신:\n{tail}")
        finally:
            self.src.divert(False)
            self._absorb_divert()

        out = "\n".join(body).strip()
        if check and rc != 0:
            raise AssertionError(f"명령 실패 (rc={rc}): {cmd}\n{out}")
        return rc, out

    # ---------- 자극 ----------

    def do_action(self, action: str) -> None:
        # 자극을 주기 직전에 큐를 비운다.
        # 안 비우면 이전 TC 가 남긴 줄을 이번 자극의 결과로 본다.
        drained = self.src.drain() if hasattr(self.src, "drain") else 0
        if drained:
            self.action_buf = []
        name, _, arg = action.partition(":")
        name = name.strip().upper()
        sub = (self.cfg.action_overrides or {}).get(name)
        if sub:
            name, _, arg = str(sub).partition(":")
            name = name.strip().upper()

        # 리부팅을 일으키는 자극만 스태거링한다. SHELL/WAIT 는 burst 를
        # 만들지 않으므로 그냥 바로 진행한다.
        if name in _STAGGERED_ACTIONS:
            _stagger_action_start()

        # 자극이 도는 동안 지나가는 줄을 action_buf 에 보관한다.
        # 자극은 완료 확인용으로 로그를 소비한다. ACC_CYCLE 은 Loader Start
        # 부터 (LogWriter) BOOT 까지 44초 분량을 먹는다. 그 안에 CHECK 대상이
        # 있으면 판정을 시작할 때는 이미 없다.
        #   TC004 System turned on by ACC ON
        #   TC006 ignition NET_IGNITION_INIT -> NET_IGNITION_ON
        #   TC013/014/015 RECORD OFF
        # 이 줄들이 여기 남아야 CHECK 가 다시 볼 수 있다.
        self._recording = True
        try:
            if name == "POWER_CYCLE":
                self.power_cycle()
            elif name == "ACC_CYCLE":
                self.acc_cycle()
            elif name == "COLD_BOOT":
                self.acc_cycle(cold=True)
            elif name == "SOFT_CYCLE":
                self.soft_cycle()
            elif name == "HARD_REBOOT":
                self.hard_reboot()
            elif name == "SHELL":
                self.shell(arg, check=False)
            elif name == "WAIT":
                time.sleep(float(arg))
            else:
                raise InfraError(f"알 수 없는 ACTION: {action}")
        finally:
            self._recording = False
        self.mark_action_done()

    def power_cycle(self) -> None:
        """릴레이 하드 전원 사이클. 진짜 콜드부트."""
        if self.relay is None:
            raise InfraError("릴레이가 구성되지 않음 (POWER_CYCLE 불가)")
        self.relay.set(self.cfg.relay_channel, False)
        if not self._wait_dead(15):
            raise InfraError("릴레이 off 했으나 로그가 계속 나옴 (접점 확인 필요)")
        time.sleep(self.cfg.off_settle_s)
        self.relay.set(self.cfg.relay_channel, True)
        self._logged_in = False

    def acc_cycle(self, cold: bool = False) -> None:
        """
        PDU 로 ACC 라인만 끊었다 다시 넣는다. 이그니션 사이클이다.

        cold=True (ACTION COLD_BOOT, 2026-12-21): ACC 를 끊고 정상 종료를 기다린 뒤
        VCC(B+) 도 vcc_off_s 초 끊었다가 VCC -> ACC 순서로 다시 넣는다. 정상 종료 뒤의
        콜드부트다. 동작 중에 전원을 뽑는 시험(전원 유실)이 아니다.

        B+ 는 살아 있으므로 콜드부트가 아니다. 대신 MICOM 이 전원 관리
        전체를 태우기 때문에 SOFT_CYCLE 과 종료 경로가 다르다.
        Save Odometer / hwclock -w / door unlock 은 이 경로에만 나온다.

        각 단계를 '기다린 뒤' 다음으로 간다. 안 기다리면 종료 중인 장비에
        전원을 다시 넣게 되고, 그 뒤로 하네스 인식과 장비 상태가 계속
        어긋난다. SOFT_CYCLE 이 재기동을 안 기다려서 무너졌던 것과 같다.

        전원을 내린 뒤로는 무슨 일이 있어도 다시 올린다. 중간에 실패한 채
        빠져나가면 DUT 가 꺼진 채로 남아 이후 TC 가 전부 죽는다.
        """
        if self.relay is None:
            raise InfraError("전원 컨트롤러가 구성되지 않음 (ACC_CYCLE 불가)")
        vch = int(self.cfg.pdu_vcc_channel or 0)
        if cold and not vch:
            raise InfraError(f"'{self.cfg.name}' 은 duts.yaml 에 pdu_vcc_channel 이 없음 (COLD_BOOT 불가)")
        vcc = {"off": False}

        ch = self.cfg.pdu_channel
        # 이 사이클에서 나온 줄만 본다 (한 TC 에 ACC_CYCLE 이 둘 이상일 때
        # 앞 사이클의 줄이 버퍼에 남아 있다).
        t0 = self.source.now()

        def wait(pattern: str, timeout: float) -> float:
            return self.wait_log(pattern, timeout, after_t=t0)

        self.relay.set(ch, False)
        restored = False
        success = False
        note = {"action": "COLD_BOOT" if cold else "ACC_CYCLE", "hang": False, "ok": False}
        self.cycle_notes.append(note)
        try:
            # 1. 자극이 먹었는지부터 확인한다.
            #    배선이 빠졌거나 채널이 틀리면 여기서 바로 잡힌다.
            #
            #    2026-09-17 실측: 이 한 줄도 'reboot: Power down' 과 같은
            #    간헐적 캡처 유실을 보인다. crx3212 에서 프로세스가 갓
            #    시작한 첫 사이클(배선 이력 전무)에도 재현되어 배선
            #    문제로 단정할 수 없다. 그렇다고 무조건 무시하면 진짜
            #    배선/채널 오류를 놓친다. 그래서 다음 신호(SHUTDOWN)로
            #    실제로 자극이 먹혔는지 교차 확인한다: SHUTDOWN 까지
            #    나오면 ACC Remove 하나 놓친 건 넘어가고, SHUTDOWN 마저
            #    안 나오면 그때는 진짜 배선 문제로 보고 InfraError 를 낸다.
            acc_remove_seen = True
            try:
                wait(self.cfg.acc_remove_pattern,
                              self.cfg.acc_remove_timeout_s)
            except DutTimeout:
                acc_remove_seen = False

            # 2. 종료 시퀀스. 여기서부터는 FW 동작이므로 DutTimeout 그대로 올린다.
            try:
                wait(self.cfg.shutdown_pattern, self.cfg.shutdown_timeout_s)
            except DutTimeout as e:
                if not acc_remove_seen:
                    raise InfraError(
                        f"ACC 를 끊었으나 '{self.cfg.acc_remove_pattern}' 도 "
                        f"'{self.cfg.shutdown_pattern}' 도 안 나왔습니다 (CH{ch}).\n"
                        "  배선 또는 pdu_channel 을 확인하세요.") from e
                # 2026-11-25: 종료 멈춤. ACC Remove 는 나왔는데 SHUTDOWN 이 없다.
                # xvm508 1.1.0.RC2.A6 은 POWER OFF SYNC 60초 뒤 강제 차단돼서
                # 이 줄이 안 나온다(11/25 08:40 실행 19건). 여기서 TC 를 끝내면
                # 종료와 무관한 TC(DSM/ADAS 초기화 등)의 본 검사가 실행되지 않아
                # 결과를 알 수 없다. 그래서 멈춤은 기록만 하고 전원을 다시 넣어
                # 본 검사를 진행한다. 멈춤 자체의 판정은 TAG=shutdown_strict 인
                # TC(TC227)가 맡는다 - 그 TC 에서는 지금처럼 자극 실패로 올린다.
                # 장비가 실제로 안 꺼졌다면 아래 Loader Start 대기에서 실패한다.
                note["hang"] = True
                if self.shutdown_strict:
                    raise
                print(f"[{self.cfg.name}] 경고: 종료 멈춤 - "
                      f"'{self.cfg.shutdown_pattern}' 미검출 "
                      f"({self.cfg.shutdown_timeout_s}s). 기록하고 부팅으로 진행")
            if not note["hang"] and not acc_remove_seen:
                print(f"[{self.cfg.name}] 경고: "
                      f"'{self.cfg.acc_remove_pattern}' 미검출했지만 "
                      f"'{self.cfg.shutdown_pattern}' 은 확인됨 - 무시하고 계속 진행")
            # 멈춘 경우 앱 종료·전원 차단 로그도 안 나온다. 기다리지 않는다.
            if not note["hang"]:
                wait(self.cfg.app_exit_pattern, self.cfg.app_exit_timeout_s)
            try:
                if not note["hang"]:
                    wait(self.cfg.power_down_pattern, self.cfg.power_down_timeout_s)
            except DutTimeout:
                # 2026-09-16 실측: 이 한 줄만 간헐적으로 캡처가 안 된다.
                # overrun 이 0건인 사이클(트랜잭션 부하 없는 첫 사이클 포함)
                # 에서도 빠지는 걸 여러 DUT 에서 반복 확인했다. 릴레이는
                # 이미 껐고(ACC Remove/SHUTDOWN/terminated 는 이미 확인됨),
                # 그 뒤로도 Loader Start 가 정상적으로 나오는 걸로 봐서
                # 실제 전원 차단은 매번 일어난다. 이 줄 하나가 안 잡혔다고
                # TC 전체를 FW 결함으로 잡지 않는다 (아래 loader_pattern 이
                # 진짜 재부팅 확인이다).
                print(f"[{self.cfg.name}] 경고: "
                      f"'{self.cfg.power_down_pattern}' 미검출 - 무시하고 계속 진행")
            self._logged_in = False

            # 3. 전원이 실제로 내려간 뒤 잠깐 둔다.
            time.sleep(self.cfg.off_settle_s)

            # 3-1. 콜드부트: VCC 도 끊었다가 먼저 넣는다(ACC 는 그 뒤에).
            if cold:
                vcc["off"] = True       # 명령을 보내기 전에 표시한다(보낸 뒤 오류가 나도 아래에서 다시 넣게)
                self.relay.set(vch, False)
                print(f"[{self.cfg.name}] COLD_BOOT: VCC CH{vch} 차단 {self.cfg.vcc_off_s}s")
                time.sleep(self.cfg.vcc_off_s)
                self.relay.set(vch, True)
                vcc["off"] = False
                time.sleep(2.0)

            # 4. 재인가
            self.relay.set(ch, True)
            restored = True
            wait(self.cfg.loader_pattern, self.cfg.loader_timeout_s)
            try:
                wait(self.cfg.boot_done_pattern, self.cfg.boot_timeout_s)
            except DutTimeout:
                # 2026-10-07 vmc8pro 에서 3사이클 연속 재현 확인(cycle5/6/7,
                # TC017/TC010/TC113): boot_timeout_s(300s) 를 넘겨도 재부팅
                # 자체는 매번 정상 속도(Loader Start 로부터 45초 내외)로
                # 끝나고 다음 사이클까지 멀쩡히 진행됐다 - '(LogWriter) BOOT'
                # 로그 한 줄만 캡처가 안 된 것으로 확인됨(타임아웃을 더
                # 늘려도 로그 자체가 없어서 소용없다). ACC Remove/SHUTDOWN
                # 때와 같은 철학으로, 다음 단계 신호(셸 로그인 응답)로 실제
                # 부팅 여부를 교차 확인한다. 로그인에 성공하면 BOOT 로그만
                # 놓친 것으로 보고 넘어가고, 로그인마저 안 되면(ensure_login
                # 이 InfraError 를 던짐) 진짜 부팅 실패로 취급한다.
                self.ensure_login()
                print(f"[{self.cfg.name}] 경고: "
                      f"'{self.cfg.boot_done_pattern}' 미검출했지만 "
                      "로그인 셸 응답은 확인됨 - BOOT 로그 누락으로 보고 무시하고 계속 진행")
            else:
                self.ensure_login()
            success = True
            note["ok"] = True
        finally:
            if vcc["off"]:
                # VCC 를 끊은 채로는 절대 빠져나가지 않는다.
                try:
                    self.relay.set(vch, True)
                    time.sleep(2.0)
                except Exception:                            # noqa: BLE001
                    pass
            if not success:
                if not restored:
                    # 실패로 빠져나가는 길에도 전원은 돌려놓는다.
                    try:
                        self.relay.set(ch, True)
                    except Exception:                        # noqa: BLE001
                        pass
                    self._logged_in = False

                # 2026-09-15 실측: 여기서 리부팅 완료를 안 기다리고 바로
                # 리턴하면, 다음 TC 가 곧바로 또 acc_cycle() 을 호출해
                # 방금 켠 지 1초도 안 된 전원을 다시 끊는다. 릴레이를
                # 그렇게 초 단위로 두 번 토글하면 MICOM 이 정상 엣지를
                # 못 보고 상태가 꼬여 이후 TC 가 연쇄로 InfraError 난다.
                #
                # 2026-09-22 실측: restored=True 이후(재인가 -> Loader
                # Start/BOOT/로그인 대기 중) 실패한 경우는 이 블록이
                # 아예 안 들어와서 위 문제가 그대로 재현됐다 (TC027 실패
                # 직후 TC028 이 곧바로 InfraError 로 연쇄). restored 값과
                # 무관하게 항상 최대한 리부팅이 끝나길 기다린다 - 이미
                # loader_pattern 까지 통과했다면 그 지점부터 재시도되는
                # 셈이라 낭비도 크지 않다.
                # 실패를 감추지 않도록 원래 예외는 그대로 전파한다.
                try:
                    wait(self.cfg.loader_pattern, self.cfg.loader_timeout_s)
                    wait(self.cfg.boot_done_pattern, self.cfg.boot_timeout_s)
                    self.ensure_login()
                except Exception:                            # noqa: BLE001
                    pass

    def soft_cycle(self) -> None:
        """
        dvr_app 을 정상 종료시키고 재기동까지 기다린다.

        /etc/init.d/driverec 이 앱 종료를 감지해 poweroff 를 걸고,
        MICOM 이 ACC 유지 상태를 보고 다시 켠다.

        부팅 완료까지 기다리는 것이 중요하다. 안 기다리면 다음 TC 가
        부팅 중에 killall 을 보내고, 죽일 프로세스가 없으니 busybox
        killall 은 0 을 반환한다. 그 상태로 SHUTDOWN 을 기다리면
        영영 안 나온다.
        """
        # 1. 앱이 실제로 떠 있는지 먼저 확인한다
        if not self._app_running(retry=3):
            raise InfraError(
                f"{self.cfg.app_process} 가 동작 중이 아닙니다.\n"
                "  앞선 TC 의 재기동이 아직 안 끝났을 수 있습니다.")

        # 2. 종료 요청
        self.shell(f"killall -TERM {self.cfg.app_process}", check=False)
        terminated = False
        try:
            self.wait_log(self.cfg.shutdown_pattern, self.cfg.shutdown_timeout_s)
            terminated = True
        except DutTimeout:
            # SHUTDOWN 로그 한 줄이 캡처에서 간헐적으로 누락되는 현상(CP2108 공유 이슈)이
            # 있어, 다음 로그(dvr_app is terminated)로 실제 종료 여부를 교차 확인한다.
            print(f"[WARN] {self.cfg.shutdown_pattern} 미검출 - "
                  "'dvr_app is terminated' 로 교차 확인 시도")
        if not terminated:
            try:
                self.wait_log(self.cfg.app_exit_pattern, 30)   # IX3000 은 dr_app (2026-12-14)
                terminated = True
            except DutTimeout:
                # 두 로그가 다 안 나왔다 - 로그 손실이 겹쳤을 수도, 진짜 응답 없음일
                # 수도 있다. 최종적으로 재부팅 완료(BOOT+로그인) 여부로 판정한다.
                print("[WARN] 'dvr_app is terminated' 도 미검출 - "
                      "재부팅 완료 여부로 최종 확인 시도")
        self._logged_in = False

        # 3. 재기동 완료까지 기다린다. 여기까지 해야 다음 TC 가 정상 상태에서 시작한다.
        #    terminated 가 False 라도(로그 두 줄 다 누락) 실제로 재부팅+로그인까지
        #    되면 정상으로 본다 - 로그 손실 vs 진짜 미종료를 여기서 최종적으로 가른다.
        try:
            try:
                self.wait_log(self.cfg.boot_done_pattern, self.cfg.boot_timeout_s)
            except DutTimeout:
                # 2026-10-13 xvm508/vmc8pro 실측: acc_cycle() 에서 먼저
                # 확인된 것과 동일하게, BOOT 로그 한 줄만 간헐적으로
                # 캡처가 안 되는 경우가 있다. ensure_login() 으로 실제
                # 셸 응답이 오는지 교차 확인해서, 되면 BOOT 로그 누락으로
                # 보고 넘어간다. 여기서도 로그인이 안 되면(즉 예외가
                # 나면) 아래 except 로 그대로 전파되어 진짜 실패로 처리된다.
                self.ensure_login()
                print(f"[{self.cfg.name}] 경고: "
                      f"'{self.cfg.boot_done_pattern}' 미검출했지만 "
                      "로그인 셸 응답은 확인됨 - BOOT 로그 누락으로 보고 무시하고 계속 진행")
                return
            self.ensure_login()
        except Exception as e:
            if not terminated:
                raise InfraError(
                    f"패턴 미검출 ({self.cfg.shutdown_timeout_s}s): {self.cfg.shutdown_pattern}\n"
                    "  killall 은 보냈으나 종료/재부팅 로그를 모두 못 받았습니다.") from e
            raise

    # ---------- 설정 변경 / 원복 (spec TYPE=SETTING) ----------
    #
    # 흐름: 백업 -> 키 변경 -> 파일 검증 -> 셸 reboot -> BOOT 대기 -> 다시 검증
    #       ... TC 실행 ...
    #       백업 복사 -> md5 대조 -> 백업 삭제 -> 셸 reboot -> BOOT 대기
    #
    # 재부팅을 셸 reboot 로 하는 이유: 앱이 SIGKILL 로 바로 죽어서, 정상 종료
    # 중에 메모리 설정을 파일에 다시 쓸 틈이 없다. ACC_CYCLE 은 xvm508 RC2.A6
    # 종료 멈춤(60초 강제 차단)에도 걸린다.
    #
    # 백업 파일이 남아 있으면 "원복 안 끝남" 이라는 뜻이다. 세션 시작 때
    # recover_leftover_settings() 가 먼저 되돌린다.

    @property
    def _setting_bak(self) -> str:
        return self.cfg.setting_bak_path

    def _setting_get(self, sec: str | None, key: str) -> list[str]:
        """
        키 값을 읽는다. 빈 목록 = 파일은 읽었는데 키가 없음.
        명령이 깨져서 못 읽은 경우는 한 번 다시 보내고, 그래도 안 되면 SettingError.
        """
        return self._setting_read(sec, key, self.cfg.setting_path)[0]

    def _setting_read(self, sec: str | None, key: str, path: str) -> tuple[list[str], int]:
        """path 에서 키 값과 파일 줄 수를 읽는다. (값 목록, 줄 수)"""
        cmd = _AWK_GET.format(sec=sec or "", key=key, path=path)
        rc, out = -1, ""
        for attempt in (1, 2):
            rc, out = self.shell(cmd, timeout=20, check=False, retry=True)
            m = _HEND_RE.search(out)
            if rc == 0 and m and int(m.group(1)) > 0:
                return _HVAL_RE.findall(out), int(m.group(1))
            if attempt == 1:
                print(f"[{self.cfg.name}] 경고: {key} 읽기 실패 (rc={rc}) - 한 번 다시 보냄")
        raise SettingError(f"{key} 읽기 실패 (rc={rc}) {out[:200]}")

    def _setting_set(self, sec: str | None, key: str, val: str) -> None:
        """
        키 값을 쓴다. 세 단계로 나눠 보낸다.
          1. awk 로 임시 파일을 만든다 (설정 파일은 읽기만 한다).
          2. 임시 파일을 다시 읽어 줄 수가 원본과 같고 키 값이 맞는지 본다.
          3. 맞을 때만 cp 로 설정 파일에 덮는다.
        어느 단계든 실패하면 처음부터 한 번 다시 한다. 명령이 깨져 도착해도
        2 에서 걸러지므로 설정 파일은 온전한 내용으로만 바뀐다.
        """
        path, tmp = self.cfg.setting_path, _SET_TMP
        _, lines0 = self._setting_read(sec, key, path)
        make = _AWK_SET.format(sec=sec or "", key=key, val=val, path=path, tmp=tmp)
        why, out = "", ""
        try:
            for attempt in (1, 2):
                rc, out = self.shell(make, timeout=30, check=False, retry=True)
                if rc != 0:
                    why = f"임시 파일 생성 실패 (rc={rc})"
                else:
                    try:
                        vals, lines = self._setting_read(sec, key, tmp)
                    except SettingError as e:
                        vals, lines, out = [], -1, str(e)
                    if vals != [val] or lines != lines0:
                        why = f"임시 파일 검증 실패 (값 {vals}, 줄 수 {lines}/{lines0})"
                    else:
                        rc, out = self.shell(f"cp {tmp} {path} && sync",
                                             timeout=30, check=False, retry=True)
                        if rc != 0:
                            why = f"설정 파일 덮어쓰기 실패 (rc={rc})"
                        else:
                            why = self._check_written(sec, key, val, path, lines0)
                            if not why:
                                return
                if attempt == 1:
                    print(f"[{self.cfg.name}] 경고: {key}={val} 쓰기 - {why} - 한 번 다시 함")
        finally:
            self.shell(f"rm -f {tmp}", timeout=20, check=False, retry=True)
        raise SettingError(f"{key}={val} 쓰기 실패: {why} {out[:200]}")

    def _check_written(self, sec: str | None, key: str, val: str,
                       path: str, want_lines: int) -> str:
        """
        cp 뒤에 설정 파일을 다시 읽어 확인한다. 맞으면 "", 아니면 이유.

        2026-12-10: 장비 UART 수신이 넘치면(ttyS0 input overrun) 보낸 명령에서
        글자가 빠진다. 'cp tmp .../setting.ini' 가 '.../seting.ini' 로 도착하면
        cp 는 엉뚱한 새 파일을 만들고 rc=0 을 돌려준다. 그래서 rc 만 보면 성공으로
        보이고, 뒤의 "적용 직후" 확인에서야 실패했다 (trx3208 TC013 12/10 06:35,
        crx3212 TC230 12/9 12:59). 여기서 잡으면 처음부터 한 번 다시 한다.
        """
        try:
            vals, lines = self._setting_read(sec, key, path)
        except SettingError as e:
            return f"덮어쓴 뒤 다시 읽기 실패 ({e})"
        if vals != [val] or lines != want_lines:
            return (f"덮어쓴 뒤 확인 실패 (값 {vals}, 줄 수 {lines}/{want_lines})"
                    f" - cp 명령 글자가 빠졌을 수 있음")
        return ""

    def _add_anchor(self, sec: str | None, key: str) -> str:
        """
        새 키를 넣을 자리(그 뒤에 넣을 줄의 접두어)를 고른다.
        같은 계열 키 옆에 두려고 키 이름을 뒤에서부터 '_' 단위로 줄여 가며 찾는다.
          BSD_CAM3_PT0_NUM -> "BSD_CAM3_PT0_" -> "BSD_CAM3_" -> "BSD_"
        하나도 없고 섹션이 주어졌으면 섹션 머리줄("[BSD]") 바로 뒤에 넣는다.
        """
        parts = key.split("_")
        cands = ["_".join(parts[:n]) + "_" for n in range(len(parts) - 1, 0, -1)]
        if sec:
            cands.append(f"[{sec}]")
        for pfx in cands:
            cmd = _AWK_CNT.format(sec=sec or "", pfx=pfx, path=self.cfg.setting_path)
            m = None
            for _ in (1, 2):
                rc, out = self.shell(cmd, timeout=20, check=False, retry=True)
                m = _HCNT_RE.search(out)
                if rc == 0 and m:
                    break
            if not m:
                raise SettingError(f"{key} 넣을 자리 찾기 실패 (접두어 {pfx}) {out[:200]}")
            if int(m.group(1)) > 0:
                return pfx
        raise SettingError(f"{key} 를 넣을 자리가 없음 (같은 계열 키 없음, 섹션 미지정)")

    def _setting_add(self, sec: str | None, key: str, val: str) -> None:
        """
        파일에 없는 키를 한 줄 추가한다. _setting_set 과 같은 세 단계다.
          1. awk 로 임시 파일을 만든다 (설정 파일은 읽기만 한다).
          2. 임시 파일의 줄 수가 원본 + 1 이고 키 값이 맞는지 본다.
          3. 맞을 때만 cp 로 설정 파일에 덮는다.
        """
        path, tmp = self.cfg.setting_path, _SET_TMP
        _, lines0 = self._setting_read(sec, key, path)
        pfx = self._add_anchor(sec, key)
        make = _AWK_ADD.format(sec=sec or "", pfx=pfx, key=key, val=val, path=path, tmp=tmp)
        why, out = "", ""
        try:
            for attempt in (1, 2):
                rc, out = self.shell(make, timeout=30, check=False, retry=True)
                if rc != 0:
                    why = f"임시 파일 생성 실패 (rc={rc})"
                else:
                    try:
                        vals, lines = self._setting_read(sec, key, tmp)
                    except SettingError as e:
                        vals, lines, out = [], -1, str(e)
                    if vals != [val] or lines != lines0 + 1:
                        why = f"임시 파일 검증 실패 (값 {vals}, 줄 수 {lines}/{lines0}+1)"
                    else:
                        rc, out = self.shell(f"cp {tmp} {path} && sync",
                                             timeout=30, check=False, retry=True)
                        if rc != 0:
                            why = f"설정 파일 덮어쓰기 실패 (rc={rc})"
                        else:
                            why = self._check_written(sec, key, val, path, lines0 + 1)
                            if not why:
                                print(f"[{self.cfg.name}] 설정 키 추가: {key}={val} ('{pfx}' 계열 마지막 줄 뒤)")
                                return
                if attempt == 1:
                    print(f"[{self.cfg.name}] 경고: {key}={val} 추가 - {why} - 한 번 다시 함")
        finally:
            self.shell(f"rm -f {tmp}", timeout=20, check=False, retry=True)
        raise SettingError(f"{key}={val} 추가 실패: {why} {out[:200]}")

    def _md5(self, path: str) -> str | None:
        _, out = self.shell(f"md5sum {path}", timeout=30, check=False, retry=True)
        m = _MD5_RE.search(out)
        return m.group(1) if m else None

    def _line_count(self, path: str) -> int | None:
        """파일 줄 수. 못 읽으면 None."""
        rc, out = self.shell(f"awk 'END{{print \"HEND\" \"[\" NR \"]\"}}' {path}",
                             timeout=20, check=False, retry=True)
        m = _HEND_RE.search(out)
        return int(m.group(1)) if rc == 0 and m else None

    def _setting_reboot(self, why: str, check_config: bool = True) -> None:
        """셸 reboot 후 BOOT 와 로그인까지 기다린다."""
        _stagger_action_start()
        if hasattr(self.src, "drain"):
            self.src.drain()
        # wait_log 는 action_buf 부터 훑는다. 앞 TC 의 BOOT 가 남아 있으면
        # 재부팅을 안 기다리고 바로 넘어가 버린다.
        self.action_buf = []
        self.hard_reboot()
        # 앱이 어느 설정 파일을 읽었는지 본다. SD 쪽 설정이 우선하면
        # NAND 파일을 고쳐도 소용없다. 로그 한 줄 유실은 경고만 한다.
        try:
            self.wait_log(self.cfg.config_detected_pattern, self.cfg.boot_timeout_s)
            m = re.search(self.cfg.config_detected_pattern, self.last_wait_line)
            used = m.group(1) if m else "?"
            if check_config and used != self.cfg.setting_path:
                raise SettingError(
                    f"앱이 다른 설정 파일을 읽음: {used} (고친 파일 {self.cfg.setting_path})")
        except DutTimeout:
            print(f"[{self.cfg.name}] 경고: {why} 재부팅 후 'Config Detected' 미검출")
        try:
            self.wait_log(self.cfg.boot_done_pattern, self.cfg.boot_timeout_s)
        except DutTimeout:
            print(f"[{self.cfg.name}] 경고: {why} 재부팅 후 BOOT 미검출 - 로그인으로 확인")
        self.ensure_login(timeout=120)

    def apply_settings(self, items: list[tuple[str | None, str, str]],
                       optional=(), addable=()) -> list[dict]:
        """
        SETTING 을 적용하고 재부팅까지 끝낸다. 실패하면 원복하고 SettingError.
        반환값은 이벤트 기록용 (키, 이전 값, 새 값).
        optional 에 든 (섹션, 키) 는 장비에 그 키가 없으면 건너뛴다.
        건너뛴 키는 self.setting_skipped 에 남긴다.
        addable 에 든 (섹션, 키) 는 장비에 그 키가 없으면 줄을 추가한다 ("+" 표시).
        """
        path, bak = self.cfg.setting_path, self._setting_bak
        self.setting_skipped = []
        rc, out = self.shell(f"ls {bak}", timeout=20, check=False, retry=True)
        if rc == 0:
            # 앞 TC 에서 원복이 안 끝났다. 그대로 새 백업을 뜨면 원본을 잃으므로
            # 먼저 되돌린다. 예전에는 여기서 InfraError 로 끝내서, 한 번 실패하면
            # 같은 실행의 뒤 SETTING TC 가 전부 막혔다 (2026-11-28 trx3208 5건).
            # 되돌리기가 실패하면 restore_settings 가 InfraError 를 낸다 (백업 보존).
            print(f"[{self.cfg.name}] 원복 안 된 설정 백업 발견 -> 되돌리고 진행합니다")
            self._setting_md5 = None
            self.restore_settings()
        current = {(sec, key): self._setting_get(sec, key) for sec, key, _ in items}
        self.setting_skipped = [key for sec, key, _ in items
                                if (sec, key) in optional and not current[(sec, key)]]
        items = [it for it in items if it[1] not in self.setting_skipped]
        # 이미 전부 원하는 값이면 백업도 재부팅도 안 한다. 같은 SETTING 행을
        # 여러 제품이 공유할 때, 원래 그 값인 장비에서 시간을 안 쓰게 한다.
        # (백업이 없으니 restore_settings 도 할 일이 없다)
        if all(current[(sec, key)] == [val] for sec, key, val in items):
            return []
        # 키가 없거나 여러 개면 아무것도 쓰기 전에 끝낸다 (백업·재부팅 없음).
        # "+" 표시 키는 0개여도 된다 (그때는 줄을 추가한다).
        for sec, key, _ in items:
            n = len(current[(sec, key)])
            if n != 1 and not (n == 0 and (sec, key) in addable):
                where = f"[{sec}]" if sec else "파일 전체"
                raise SettingError(
                    f"{where} 에서 {key} 가 {n}개 (1개여야 함)")
        self.shell(f"cp -p {path} {bak} && sync", timeout=30, retry=True)
        self._setting_md5 = self._md5(bak)
        if not self._setting_md5:
            self._remove_bak()
            raise InfraError(f"백업 md5 확인 실패: {bak}")
        # 백업의 md5 를 장비에도 남긴다. 키를 추가하면 설정 파일 줄 수가 백업과
        # 달라져서, 원복이 끊겼을 때 "줄 수가 같은가" 로는 백업이 온전한지 못 가린다.
        # 새 파일로만 쓰는 리다이렉트라 명령이 깨져도 설정 파일·백업은 안 건드린다.
        self.shell(f"md5sum {bak} > {bak}.md5 && sync", timeout=30, check=False, retry=True)

        changed: list[dict] = []
        try:
            for sec, key, val in items:
                before = self._setting_get(sec, key)
                if not before and (sec, key) in addable:
                    self._setting_add(sec, key, val)
                    changed.append({"section": sec, "key": key,
                                    "before": "(키 없음)", "after": val, "added": True})
                    continue
                if len(before) != 1:
                    where = f"[{sec}]" if sec else "파일 전체"
                    raise SettingError(
                        f"{where} 에서 {key} 가 {len(before)}개 (1개여야 함)")
                self._setting_set(sec, key, val)
                changed.append({"section": sec, "key": key,
                                "before": before[0], "after": val})
            self._verify_settings(items, "적용 직후")
            self._setting_reboot("설정 적용")
            self._verify_settings(items, "재부팅 후")
        except BaseException:
            # 반쯤 바뀐 채로 남기지 않는다. 원복 실패는 원래 예외를 가리지 않게 로그만.
            # 한 키도 안 바뀌었으면 파일은 그대로라 재부팅까지 할 필요 없다.
            try:
                self.restore_settings(reboot=bool(changed))
            except Exception as e:                           # noqa: BLE001
                print(f"[{self.cfg.name}] 원복 실패: {e}")
            raise
        return changed

    def _verify_settings(self, items, when: str) -> None:
        for sec, key, val in items:
            got = self._setting_get(sec, key)
            if got != [val]:
                raise SettingError(f"{when} {key} 값이 {got} (기대 {val!r})")

    def _remove_bak(self) -> None:
        # 백업을 먼저 지운다. 뒤의 .md5 지우기가 깨져도 "백업 남음" 으로 오인하지 않는다.
        self.shell(f"rm -f {self._setting_bak} && sync", timeout=20, check=False, retry=True)
        self.shell(f"rm -f {self._setting_bak}.md5", timeout=20, check=False, retry=True)

    def restore_settings(self, reboot: bool = True) -> None:
        """백업으로 되돌린다. 백업이 없으면 할 일 없음."""
        path, bak = self.cfg.setting_path, self._setting_bak
        rc, _ = self.shell(f"ls {bak}", timeout=20, check=False, retry=True)
        if rc != 0:
            return
        want = getattr(self, "_setting_md5", None)
        if not want:
            # 백업을 뜬 직후의 md5 를 모른다 (앞 TC 가 중간에 끊김, 또는 지난 실행).
            # 백업이 만들어지다 만 것일 수 있으니 온전한지 먼저 본다.
            #  1) 백업 때 장비에 남긴 md5(bak.md5)가 있으면 그것과 대조한다.
            #     키를 추가한 TC 는 설정 파일 줄 수가 백업보다 많아서 2) 로는 못 가린다.
            #  2) 없으면(예전 방식 백업, md5 기록이 깨짐) 줄 수가 설정 파일과 같은지 본다.
            # 어느 쪽이든 안 맞으면 덮지 않는다.
            want = self._md5(bak)
            _, rec = self.shell(f"cat {bak}.md5", timeout=20, check=False, retry=True)
            m = _MD5_RE.search(rec or "")
            if m:
                if not want or m.group(1) != want:
                    raise InfraError(
                        f"백업 md5 가 기록과 다름: {want} != {m.group(1)} "
                        f"(백업 {bak} 보존, 사람이 확인 필요)")
            else:
                n_bak, n_cur = self._line_count(bak), self._line_count(path)
                if n_bak is not None and n_cur is not None and n_bak != n_cur:
                    raise InfraError(
                        f"백업 줄 수가 설정 파일과 다름: {n_bak} != {n_cur} "
                        f"(백업 {bak} 보존, 사람이 확인 필요)")
        # cat bak > path 는 명령이 깨져 도착하면 설정 파일을 비울 수 있다.
        # cp 는 인자가 깨져도 대상을 비우지 않는다. md5 가 안 맞으면 한 번 더 한다.
        got = None
        for _ in (1, 2):
            self.shell(f"cp {bak} {path} && sync", timeout=30, check=False, retry=True)
            got = self._md5(path)
            if want and got == want:
                break
        if not want or got != want:
            # 백업은 지우지 않는다. 다음 세션 시작 때 다시 시도한다.
            raise InfraError(f"설정 원복 md5 불일치: {got} != {want} (백업 {bak} 보존)")
        self._remove_bak()
        self._setting_md5 = None
        if reboot:
            self._setting_reboot("설정 원복", check_config=False)

    def recover_leftover_settings(self) -> bool:
        """세션 시작 때 호출. 지난 실행이 원복 못 한 백업이 있으면 되돌린다."""
        self.ensure_login(timeout=180)
        rc, _ = self.shell(f"ls {self._setting_bak}", timeout=20, check=False, retry=True)
        if rc != 0:
            return False
        print(f"[{self.cfg.name}] 원복 안 된 설정 백업 발견 -> 되돌리고 재부팅합니다")
        self.restore_settings()
        return True

    def _absorb_divert(self) -> None:
        """
        divert 구간에 지나간 장비 로그를 자극 버퍼로 옮긴다.
        마커와 에코는 제외한다. 그것까지 넣으면 내가 친 명령이
        CHECK 에 매칭되는 오탐이 난다.
        """
        if not self._recording:
            return
        for line in getattr(self.src, "divert_log", []):
            t = line.text
            if "__S_" in t or "__E_" in t or "PRB_" in t or "echo " in t:
                continue
            self.action_buf.append(line)
        if len(self.action_buf) > ACTION_BUF_MAX:
            del self.action_buf[:ACTION_BUF_DROP]

    def _app_running(self, retry: int = 3) -> bool:
        """
        앱이 떠 있는지 확인한다. 재기동 중이면 잠시 뒤 다시 본다.
        ps 출력에 './dvr_app' 처럼 경로가 붙을 수 있으므로 부분 일치로 본다.
        """
        for i in range(max(1, retry)):
            try:
                _, out = self.shell("ps", timeout=20, check=False)
            except Exception:                                # noqa: BLE001
                out = ""
            if self.cfg.app_process in out:
                return True
            if i < retry - 1:
                time.sleep(10)
                self._logged_in = False
        return False

    def hard_reboot(self) -> None:
        """
        shell reboot. 앱 종료가 0.35초 만에 SIGKILL 로 잘린다.
        RECORD OFF 까지는 나오지만 UNMOUNT / SHUTDOWN 은 도달하지 않는다.
        """
        self.shell("sync", check=False)
        self.src.divert(True)
        try:
            self.src.write("reboot\r\n")
        finally:
            self.src.divert(False)
            self._absorb_divert()
        self._logged_in = False

    # ---------- 대기 ----------

    def wait_log(self, pattern: str, timeout: float,
                 after_t: float | None = None) -> float:
        """
        after_t 를 주면 버퍼에서 그 시각 이전 줄은 건너뛴다. 한 TC 안에서
        ACC_CYCLE 을 두 번 하면 첫 사이클의 ACC Remove/SHUTDOWN/BOOT 가
        버퍼에 남아 둘째 사이클이 기다리지도 않고 통과해 버리기 때문이다.
        """
        rx = re.compile(pattern)
        # 먼저 이미 쌓인 버퍼(바로 전 단계를 기다리는 동안 지나간 줄들)
        # 부터 훑는다. 2026-10-13 xvm508 실측으로 확인된 구조적 버그:
        # acc_cycle/soft_cycle 이 SHUTDOWN -> terminated -> BOOT 순서로
        # 이 메서드를 연달아 호출하는데, 예를 들어 'terminated' 를 기다리는
        # 30초 창 안에 BOOT 로그가 먼저 지나가버리면, 그 줄은 action_buf
        # 에 쌓이기만 하고 아래 while 루프(next_line) 는 그걸 다시 보지
        # 않는다 - 그러면 바로 다음에 오는 BOOT 대기가 "새로 들어오는
        # 줄"만 보다가 이미 지나간 BOOT 을 영영 못 찾고 타임아웃(300초)을
        # 전부 소진한다 (TC013 에서 그대로 재현: terminated 30초 창 안에
        # BOOT 이 찍혔는데 그 직후 BOOT 300초 대기가 실패함). verdict.py
        # 의 TC 판정 쪽(_await_one)은 action_buf 를 먼저 훑어서 이 문제가
        # 없는데, acc_cycle/soft_cycle 내부 전용인 이 메서드만 빠져 있었다.
        for line in list(getattr(self, "action_buf", [])):
            if after_t is not None and line.t < after_t:
                continue
            if rx.search(line.text):
                self.last_wait_line = line.text
                return line.t
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.source.next_line(0.5)
            if not line:
                continue
            if self._recording:
                self.action_buf.append(line)
                if len(self.action_buf) > ACTION_BUF_MAX:
                    del self.action_buf[:ACTION_BUF_DROP]
            if rx.search(line.text):
                self.last_wait_line = line.text
                return line.t
        raise DutTimeout(f"패턴 미검출 ({timeout}s): {pattern}")

    def wait_boot(self) -> float:
        return self.wait_log(self.cfg.boot_done_pattern, self.cfg.boot_timeout_s)

    def _wait_dead(self, timeout: float) -> bool:
        """로그가 조용해지면 죽은 것으로 본다."""
        deadline = time.monotonic() + timeout
        last = time.monotonic()
        while time.monotonic() < deadline:
            line = self.source.next_line(0.5)
            if line is not None:
                if self._recording:
                    self.action_buf.append(line)
                last = time.monotonic()
            elif time.monotonic() - last > 3:
                return True
        return False


class RelayController:
    """릴레이 컨트롤러 어댑터. 실제 장비 API 로 교체한다."""

    def __init__(self, port: str):
        self.port = port

    def set(self, channel: int, on: bool) -> None:
        raise NotImplementedError(
            "relay_controller 연동 필요. 채널 on/off 만 구현하면 된다.")