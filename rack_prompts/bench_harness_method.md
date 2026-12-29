# 회사 PC 하네스로 검증1 TC 를 돌리는 방법

- 작성: 회사 PC 세션, 2026-12-11. 랙 하네스(rack_export)를 가져와 CoTerm 을 거치게 바꾼 것이다.
- 대상 장비: crx3212, trx3208, vmc8pro, ix3000(2026-12-14 추가, 끝의 "IX3000 에서 다른 점" 을 먼저 읽는다). xvd302_xt·xvd302_vz 는 하네스가 아니라 끝의 "XVD-302 실행기" 로 돌린다(2~5장은 해당 없음). (xvm508 은 FW 교체 방법이 없어 아직 대상이 아니다.)
- 펌웨어 올리기·내리기는 `bench_fw_method.md` 에 있다.

## 1. 쓰는 폴더

| 무엇 | 위치 |
|---|---|
| 작업 폴더 | `C:\qa-bench` |
| 하네스 | `C:\qa-bench\bench` (실행은 이 폴더에서) |
| 파이썬 | `C:\qa-bench\.venv\Scripts\python` |
| 장비 정의 | `C:\qa-bench\bench\config\duts.yaml` (비밀번호 파일 `secrets.yaml` 은 열거나 출력하지 않는다) |
| 임시 spec 만드는 스크립트 | `C:\qa-bench\tools\mkspec.py` |
| 근거 추출 | `C:\qa-bench\tools\evid.py`, 줄 기준 읽기 `C:\qa-bench\tools\loglines.py` |
| 실행 폴더(로그) | `C:\qa-bench\log\<CRX3212, TRX3208, VMC8PRO, IX3000>\<실행 시각>\` (uart.log, events.jsonl, summary.txt) |
| spec 파일을 둘 곳 | `C:\qa-bench\spec\` |

## 2. 장비 콘솔과 전원

- 장비 콘솔과 PDU 릴레이는 CoTerm 이 쥐고 있다. 하네스는 `--source coterm` 으로 CoTerm 의 로컬 HTTP(8768) 를 거친다. 포트를 직접 열지 않는다.
- CoTerm(CRX 쪽, `C:\Users\psj\Desktop\CoTerm_crx`) 이 떠 있고 콘솔 COM3(trx3208)·COM36(vmc8pro)·COM6(crx3212) 과 전원 탭(COM40)이 열려 있어야 한다. 아니면 하네스가 그 장비를 건너뛴다(skip). skip 이 나오면 멈춘다.
- 사람도 같은 CoTerm 창을 쓴다. 하네스가 보낸 명령은 창에 `[TX:mcp]` 로 표시된다.
- ACC 채널: crx3212 = CH2, trx3208 = CH4, vmc8pro = CH4(둘이 같이 씀. 한쪽 ACC 사이클이 다른 쪽도 재부팅시킨다). VCC 채널: crx3212 = CH1, vmc8pro = CH3, trx3208 = CH5, xvm508 = CH7(ACC 는 CH8). CH6 은 고장이라 안 쓴다. 하네스는 그 장비의 ACC 채널과, `A("COLD_BOOT")` 때의 자기 VCC 채널만 건드릴 수 있게 막혀 있다. 콜드부트가 조건인 TC 는 `COLD_BOOT` 로 하고, 재부팅만 필요하면 `HARD_REBOOT` 나 `ACC_CYCLE` 을 쓴다. trx3208 과 vmc8pro 는 ACC 를 같이 써서 한쪽 `COLD_BOOT` 가 다른 쪽을 ACC 사이클로 재부팅시킨다.
- 장비 로그인은 엔터 → 1초 → 계정 → 1초 → 비밀번호 순서다. 하네스와 도구가 알아서 한다.

## 3. 임시 spec 만들기

랙과 같다. `C:\qa-bench\tools\mkspec.py` 의 함수로 TC 를 만들고 파일로 저장한다. 새 TC 는 mkspec.py 를 고치지 말고 별도 스크립트에서 import 해서 만든다.

```python
# C:\qa-bench\spec\make_<일감>.py
import sys; sys.path.insert(0, r"C:\qa-bench\tools")
import mkspec as m
m.CASES["V01"] = m.rows_for("V01", "<TC 설명>", [m.A("HARD_REBOOT"), m.C(1, "RecorderFWVersion", 300), m.SC(2, "cat /version", "VERSION=")],
                            ordered="Y", tag="bench", product="CRX,TRX")
m.build(r"C:\qa-bench\spec\<일감>.xlsx", ["V01"])
```

- 스텝 함수: `S("KEY=VAL")` 설정(없으면 추가), `A("HARD_REBOOT")` 셸 재부팅, `A("ACC_CYCLE")` ACC 끊었다 넣기, `A("COLD_BOOT")` 콜드부트(ACC 를 끊고 종료를 기다린 뒤 VCC 도 10초 끊었다 넣는다), `C(번호, "문자열", 초)` 로그 기다리기, `N(번호, "문자열")` 나오면 안 되는 문자열, `SC(번호, "셸 명령", "기대 정규식")` 셸 명령 출력 남기기(ordered="Y" 에서만).
- 설정을 바꾸는 TC 는 `m.setting_case(...)` 를 쓴다(설정 → 재부팅 → 준비 줄 → 덤프). BSD 가 아닌 TC 는 준비 줄을 그 기능의 줄로 바꿔서 직접 rows_for 로 만든다.
- **한 TC 에 설정은 30개 이하.** 소리 관련 키(SOUND, SPEAKER, VOLUME, BEEP, BUZZ)는 0 말고 넣지 않는다.
- 키는 영문·숫자·`_` 만, 값에 작은따옴표·줄바꿈은 안 된다.

## 4. 실행

```
cd C:\qa-bench\bench
$env:PYTHONIOENCODING='utf-8'
..\.venv\Scripts\python run_all.py --mode live --source coterm --only <장비> --spec C:\qa-bench\spec\<일감>.xlsx
```

- `--only` 에는 검증1 대상 장비 하나만 적는다.
- **종료 코드는 거의 항상 1 이다.** 셸 reboot 때 `Reboot failed -- System halted` 가 찍혀 금지 패턴에 걸린다(랙과 같음, 부팅은 정상). 종료 코드가 아니라 summary.txt 의 TC 별 결과와 uart.log 로 판단한다.
- 설정을 바꾸는 TC 는 하네스가 백업 → 변경·되읽기 → 재부팅 → 스텝 → 원복(md5 대조) → 재부팅을 한다. 원복은 하네스가 한다.
- 적용에 실패한 TC(summary 에 `추가 실패`, `적용 직후 <키> 값이 []`)는:
  1. `..\.venv\Scripts\python -u C:\qa-bench\tools\bench_fwswap.py check <장비>` 를 돌린다.
  2. `RESULT OK` 면 그 TC 의 설정을 절반 이하로 나눠 한 번만 다시 돌린다. 또 실패하면 미실행으로 적는다. note 에 "1차 적용 실패, 나눠서 재시도".
  3. `RESULT DIFF` 면 다시 시도하지 않고 멈춘다(원복부터). 새로 생긴 파일은 지우지 않고 summary 에 적는다. 회사 PC 에는 엉뚱한 이름의 파일을 판정해서 지우는 도구가 아직 없다.

## 5. 근거 뽑기

랙과 같다. 실행 폴더의 uart.log 는 랙과 같은 형식(`시각 | 경과 | 출처 | 본문`)이다.

```
cd C:\qa-bench\tools
$env:PYTHONIOENCODING='utf-8'
..\.venv\Scripts\python evid.py <실행 폴더> <TC_ID> --show "<정규식>" --absent "<없어야 할 정규식>" --dump "<덤프 줄 정규식>" --ready "<준비 끝 줄 정규식>"
```

- 출력의 `uart:`, `판정 부팅 L..~L..`, `버전 L..`, `설정 기록 events.jsonl L..`, `덤프 L..`, `[정규식] n줄` 을 evidence 에 그대로 쓴다.
- 줄 번호는 `\n` 과 단독 `\r` 을 모두 줄바꿈으로 센 값이다. `loglines.py` 도 같은 기준이다.

## 6. 끝난 뒤

- 원복(bench_fw_method.md 7~8번)까지 끝낸다.
- spec 파일과 실행 폴더는 지우지 않는다(검증2 가 읽는다).

## IX3000 에서 다른 점 (2026-12-14, 회사 PC 에서 확인)

IX3000 은 랙에 없는 장비라 이 부분은 회사 PC 에서 만들었다. 점검용 TC 3개(셸 재부팅, ACC 사이클, 설정 한 개 변경·원복)가 통과했다. 그 밖의 동작은 해 본 적이 없다.

- 콘솔과 릴레이는 첫 번째 CoTerm(`C:\Users\psj\Desktop\CoTerm_test_psj`, HTTP 8767)이 쥐고 있다. 콘솔 COM10, 전원 탭 COM11, ACC 는 CH4("IX3000 ACC"), VCC 는 CH5("IX3000 VCC"). CH5 는 `A("COLD_BOOT")` 만 건드린다(2026-12-21 사용자 지시로 추가). 그 밖의 채널은 건드리지 않는다. `pdu_set` 을 직접 부르지 않는다. 콜드부트가 조건인 IX3000 TC(전원을 완전히 뺐다 넣은 뒤의 동작, RTC·설정 유지 등)는 직접 시험으로 넘기지 말고 `COLD_BOOT` 로 한다. 재부팅만 필요하면 `HARD_REBOOT` 나 `ACC_CYCLE` 을 쓴다.
- 실행 명령은 같다. `--only ix3000`, spec 의 product 는 `"IX"`.
- 로그 문구가 다르다. spec 에 CRX 문구를 쓰면 안 나온다.

  | 무엇 | CRX 계열 | IX3000 |
  |---|---|---|
  | 부팅 시작 | `Loader Start` | `U-Boot 20` |
  | 부팅 완료 | `(LogWriter) BOOT` | 같음 |
  | 버전 줄 | `RecorderFWVersion` | `(LogWriter) FW_VERSION IX3000_<버전>` (`RecorderFWVersion` 도 net_dms4 가 찍지만 부팅 완료보다 늦다) |
  | 앱 이름 | `dvr_app` | `dr_app` (로그 출처 태그는 `dr`) |
  | ACC 끊김 | `(micom) ACC Remove` | `(MICOM) ACC Remove` |
  | 종료 | `(LogWriter) SHUTDOWN` | 같음. ACC 를 끊고 약 84초 뒤에 나온다 |

- 준비 줄은 `m.C(1, "(LogWriter) BOOT", 300)` 을 쓴다. `evid.py --ready` 에도 `"\(LogWriter\) BOOT"` 또는 `"FW_VERSION"` 을 준다(기본값 RecorderFWVersion 은 맞지 않는다).
- **설정은 SD 의 `/mnt/mmc0/config/setting.ini` 를 고친다.** IX3000 은 부팅할 때 SD 의 setting.ini 가 NAND(`/mnt/user0/config/setting.ini`)와 다르면 SD 것을 NAND 에 덮어쓴다(`Copied the setting.ini to NAND`). 하네스 SETTING 은 duts.yaml 에 이 경로로 맞춰 두었다. 셸로 값을 볼 때는 두 파일 어느 쪽이든 된다(재부팅 뒤에는 같다).
- 실행 중 적용된 값은 로그의 `(NETWORK) group(<그룹>), name(<키>), value(<값>)` 줄로 볼 수 있다(NET_ 계열 키에서 확인). `/tmp/system/actual_setting.ini` 가 있는지는 확인하지 않았다.
- 시간: 셸 재부팅 TC 약 40초, ACC 사이클 TC 약 2분, 설정 TC 약 3분(적용·원복 재부팅 포함).
- 콘솔에 앱 로그가 쉬지 않고 나온다. SHELL_CHECK 출력에 로그 줄이 섞여 들어오므로 기대 정규식은 그 명령 출력에만 있는 문자열로 잡는다.
- 재부팅 직후 로그인에서 `Login incorrect` 가 한 번 찍힐 수 있다. 하네스가 자리를 정리하고 다시 넣는 과정이다. 결함으로 적지 않는다.
- LTE 와 WiFi 가 살아 있는 장비다. 서버(DMS)와 통신한다. 서버로 뭔가 보내게 만드는 TC(이벤트 업로드 유발 등)는 검증1 에서 하지 않는다.

## XVD-302 실행기 (xvd302_xt, xvd302_vz. 2026-12-14 회사 PC 에서 새로 만듦)

랙의 xvd302-harness 와는 다른, 회사 PC 에서 만든 작은 실행기다. adb 로만 동작한다. 점검용 TC(셸·로그, 셸 재부팅, 설정 한 개 변경·원복, 전원 차단·재인가)가 두 장비에서 통과했다. 그 밖의 동작은 해 본 적이 없다.

- 위치: `C:\qa-bench\xvd\xvd_run.py`. 예시 spec: `C:\qa-bench\xvd\trial_basic.json`, `trial_acc.json`, `trial_shellfs.json`(임시 파일·대화형 셸·push/pull).
- 장비: xvd302_xt = adb 0013605, xvd302_vz = adb 0014441. 콘솔(UART)은 쓰지 않는다.
- 실행:

  ```
  cd C:\qa-bench\xvd
  $env:PYTHONIOENCODING='utf-8'
  ..\.venv\Scripts\python xvd_run.py state <장비>
  ..\.venv\Scripts\python xvd_run.py run   <장비> C:\qa-bench\spec\<일감>_xvd.json
  ```

- spec 은 JSON 이다. `C:\qa-bench\spec\` 에 만든다.

  ```json
  {"cases": [{"id": "V01", "name": "TC-01 ...", "steps": [
      {"do": "setting", "set": {"KEY": "VAL"}},
      {"do": "reboot"},
      {"do": "wait", "pattern": "정규식", "timeout": 120},
      {"do": "absent", "pattern": "정규식"},
      {"do": "shell", "cmd": "셸 명령", "expect": "정규식"},
      {"do": "sleep", "seconds": 30},
      {"do": "tmpfile", "cmd": "mktemp", "expect": "^/tmp/", "reject": "^/data/local/tmp"},
      {"do": "ishell", "send": ["env", "umask"], "prompt_expect": "정규식", "prompt_reject": "정규식", "expect": "정규식"},
      {"do": "push_pull", "size_mib": 32, "remote_dir": "/tmp", "max_push_s": 60, "max_pull_s": 60}
      {"do": "psu", "volts": 11.5, "wait_s": 300}
      {"do": "psu", "restore": true}
  ]}]}
  ```

  | 스텝 | 하는 일 |
  |---|---|
  | `setting` | NAND `/mnt/user0/config/setting.ini`(SD 에도 있으면 같이)의 **있는 키** 값을 바꾼다. 처음 바꿀 때 백업한다. 적용하려면 뒤에 `reboot` 를 둔다. TC 가 끝나면 실행기가 백업으로 되돌리고 md5 를 대조한 뒤 재부팅한다 |
  | `reboot` | adb 셸에서 sync 후 reboot. 새 부팅의 `(LogWriter:<pid>) BOOT` 까지 기다린다(약 40초) |
  | `setting` 의 `add` | `{"do": "setting", "set": {"새키": "값"}, "add": {"새키": "기존 키"}}`: 파일에 없는 키를 기존 키의 다음 줄에 넣는다(있으면 값만 바꾼다). 이번 일감의 diff 가 새로 읽는 키에만 쓴다. 기준이 되는 기존 키는 diff 에서 새 키 바로 앞 줄의 키로 하고, 그 키가 setting.ini 에 정확히 1개 있어야 한다. `add` 가 없으면 지금처럼 있는 키만 바꾼다 |
  | `acc_cycle` | 릴레이 COM11 CH1 을 `off_s` 초 끊었다 넣는다. spec 맨 위에 `"allow_acc": true` 가 있어야 한다 |
  | `acc_off` / `acc_on` | 랙 장비(rack_xvd302_xt, rack_xvd302_vz) 전용(2026-12-29). ACC 만 끊고 기다리지 않는다 / 다시 넣는다. 회사 PC 장비에서는 실행기가 거부한다. 쓰는 법은 rack_harness_method.md 의 "XVD-302 랙 장비" 절 |
  | `wait` | 마지막 재부팅(없으면 TC 시작) 뒤의 로그에 정규식이 나올 때까지 기다린다 |
  | `absent` | 마지막 재부팅(없으면 TC 시작) 뒤 지금까지의 로그에 정규식이 없어야 한다. 관찰 시간이 필요하면 앞에 `sleep` 을 둔다 |
  | `shell` | adb 셸 명령. 출력을 남기고, `expect` 가 있으면 출력에 있어야 한다 |
  | `tmpfile` | `mktemp`(또는 `mktemp -d`, `-p 경로`, 틀 지정)로 임시 파일을 만든다. 나온 경로가 `expect` 에 맞고 `reject` 에 안 맞아야 한다. 방금 만든 빈 파일·빈 폴더만 지우고, 지워졌는지 확인한다. 다른 명령을 붙이면 실행하지 않는다 |
  | `ishell` | 명령 없이 `adb shell` 을 연다. 처음 뜬 프롬프트를 `prompt` 로 적고, `send` 의 명령을 한 줄씩 보낸 뒤 `exit` 한다. `prompt_expect` 는 프롬프트에, `prompt_reject` 와 `expect` 는 주고받은 전체 글에 건다. 전체 글은 events.jsonl 의 `transcript` 와 syslog.log 의 표시 줄에 남는다. top·vi 처럼 화면을 다시 그리는 명령은 쓰지 않는다 |
  | `push_pull` | PC 에서 만든 `size_mib`(1~64) MiB 파일을 `remote_dir`(`/tmp`, `/data/local/tmp`, `/mnt/mmc0` 중 하나)로 올렸다 받아 해시를 대조한다. 걸린 시간을 `push_s`, `pull_s` 로 적는다. `max_push_s`, `max_pull_s` 를 주면 넘을 때 실패다. 올린 파일은 끝나면 지운다. 이전 버전과의 속도 비교처럼 기준값이 자료에 없는 판정은 하지 않고 측정값만 적는다 |
  | `psu` | 전원공급기 전압을 `volts`(9.0~16.0)로 바꾸고 설정값·측정값을 되읽는다. spec 맨 위에 `"allow_psu": true` 가 있어야 한다. 출력 ON/OFF 와 전류 제한은 못 바꾼다. `{"do": "psu", "restore": true}` 는 TC 중간에 처음 전압으로 되돌린다. TC 가 끝나면(실패해도) 실행기가 처음 전압으로 되돌리고, 꺼졌던 장비의 adb 가 다시 붙을 때까지 240초 기다린다. events.jsonl 에 `before`/`after`(설정 V, 측정 V, 전류 A)가 남는다 |

- 스텝이 실패하면 그 TC 는 거기서 멈춘다. `setting`·`reboot`·`acc_cycle`·`acc_off`·`acc_on`·`psu` 가 안 되면 "미실행", `wait`·`absent`·`shell`·`tmpfile`·`ishell`·`push_pull` 이 안 맞으면 "실패" 로 summary 에 나온다. 최종 판정은 summary 가 아니라 syslog.log 를 직접 읽어서 한다.
- 실행 폴더: `C:\qa-bench\log\<XVD302_XT|XVD302_VZ>\<시각>\`
  - `syslog.log`: 수집한 기기 syslog. **근거의 줄 번호는 이 파일의 줄 번호**다. `#### ` 로 시작하는 줄은 실행기가 넣은 표시(TC 시작·끝, reboot 보냄, 로그 파일 바뀜, 셸 명령과 출력)다.
  - `events.jsonl`: 스텝마다 한 줄(결과, 맞은 줄 번호, 셸 출력, 설정 백업·원복 md5).
  - `summary.txt`: TC 별 결과와 시작·끝의 버전, setting.ini md5.
  - `evid.py` 는 이 로그 형식에 맞지 않는다. 줄 번호는 `loglines.py` 나 직접 읽어서 확인한다.
- 로그 문구: 부팅 완료 `(LogWriter:<pid>) BOOT`, 버전 `(LogWriter:<pid>) FW_VERSION XVD-302_<버전>`, 그 뒤 약 10초에 `RecorderFWVersion`. 모든 태그에 `:<pid>` 가 붙는다(예: `(NETWORK:1622)`). 정규식에서 `\(NETWORK:\d+\)` 처럼 쓴다.
- 적용된 설정 값은 로그의 `name(<키>), value(<값>)` 줄로 볼 수 있다(NET_ 계열 키에서 확인).
- 종료 직전 줄은 재부팅 뒤 기기의 보관본(`/mnt/user0/syslog/*.gz`)에서 이어 읽는다. 못 읽으면 `#### 로그 파일 바뀜 ... (앞 파일의 나머지를 보관본에서 읽지 못함)` 이 찍힌다. 그 표시가 있으면 종료 구간의 "없음" 판정을 하지 않는다(확인 필요).
- **CH1 은 두 장비가 같이 물려 있다.** `acc_cycle` 을 하면 대상이 아닌 장비도 같이 꺼졌다 켜진다. 꼭 필요한 TC 에만 쓴다. 2026-12-14 실측에서 xt 는 `SHUTDOWN(POWER LOSS)`, vz 는 `SHUTDOWN(ACC OFF, KEY UNLOCK)` 로 찍혔다(같은 채널인데 다르게 찍힌 이유는 확인하지 않았다). 릴레이로는 ACC 만 끊고 전원을 유지하는 동작(Guard)을 못 한다. 그건 아래 `psu` 로 한다.
- **전원공급기는 xvd302_xt, xvd302_vz, IX3000, KP2 가 같이 쓴다.** `psu` 로 전압을 내리면 네 장비가 다 같이 내려간다. 전압, ACC OFF, Guard 진입·복귀가 조건인 XVD-302 TC 는 직접 시험으로 넘기지 말고 `psu` 로 한다(2026-12-21 사용자 지시). 조건과 상관없는 TC 에는 쓰지 않는다. 한 TC 안에서 내렸다가 끝낸다(TC 를 넘겨 낮은 전압으로 두지 않는다). ACC OFF 는 이렇게 만든다: `{"do": "psu", "volts": 11.5}` → `{"do": "wait", "pattern": "ACC Remove", "timeout": 90}` → `{"do": "wait", "pattern": "Active mode -> Guard mode", "timeout": 30}` → (TC 의 확인 스텝) → `{"do": "psu", "restore": true}` → `{"do": "wait", "pattern": "ACC Detect!!", "timeout": 30}`. `wait` 는 TC 시작(또는 마지막 재부팅) 뒤 전체를 보므로, 한 TC 에서 ACC OFF 를 두 번 하면 두 번째 `wait` 가 첫 번째 줄에 맞아 버린다. ACC OFF 는 TC 하나에 한 번만 넣고, 반복이 필요하면 TC 를 나눈다. ACC OFF 는 11.5V 로 한다(2026-12-21 사용자 지시. 사용자가 손으로 시험할 때 쓰는 값이고, 12.5V 근처의 경계에서 멀어 ACC Remove 가 확실하다). 11.0V(`BAT_PROTECT_OFF_VOLT`) 아래로는 내리지 않는다. 11.5V 에서 `ACC Remove` 가 아니라 종료·배터리 보호 관련 줄이 찍히면 그 줄을 그대로 적고 그 TC 는 "확인 필요" 로 둔다. 실행기가 스스로 기다린다: 부팅 뒤 120초가 지나야 전압을 내리고, 내린 뒤 60초가 지나야 되돌린다(2026-12-21: 부팅 직후 Guard 에 들어갔다 13초 만에 복귀하자 장비는 정상인데 adb 용 USB 만 죽은 일이 있었다. 커널에 `UsbFfs-worker: page allocation failure` 뒤 `read descriptors` 반복). 이 대기를 줄이려고 spec 을 바꾸지 않는다. `psu` 를 쓰는 spec 에는 맨 위에 `"allow_acc": true` 도 같이 넣는다. 전압을 되돌린 뒤 90초 동안 adb 가 안 붙으면 실행기가 ACC 사이클(CH1, 다른 XVD 장비도 같이 재부팅)로 장비를 다시 올리고 설정을 원복한다. 이 경우 그 TC 는 "확인 필요" 로 찍힌다: note 에 "전압 복귀 뒤 adb 끊김" 과, 끊기기 전까지 나온 판정 줄을 적는다. 장비가 멈춘 것인지 adb 만 죽은 것인지는 수집 로그로 알 수 없다고 적는다(실패로 단정하지 않는다). `allow_acc` 는 이 복구용이다. `acc_cycle` 스텝을 TC 에 넣는 것은 TC 가 전원 차단 재부팅을 요구할 때만 한다. Guard 에 10분 넘게 두지 않는다(Low Power 로 넘어가는 구간은 해 본 적 없다). IX3000 검증1 이 돌고 있으면 `wait_s`(기본 300초)까지 기다렸다가 "미실행" 이 된다. 이때는 TC 를 "미실행" 으로 적고 이유를 남긴다(다시 시도하려고 IX3000 쪽 프로세스나 잠금을 건드리지 않는다). 전압을 내린 동안 장비가 꺼지거나 adb 가 끊길 수 있다. 그 구간의 판정은 `wait`·`absent` 로 syslog 줄을 보고 한다(`shell` 은 adb 가 끊기면 실행 오류가 된다). 실측은 rack_capabilities.md 의 XVD-302 표에 있다(13.0V 변화 없음, 12.5V 에서 ACC Remove). 경계 전압 자체가 판정 기준인 TC 는 몇 V 에서 어떤 줄이 찍혔는지를 그대로 적고 "확인 필요" 로 둔다. `psu_set` 을 직접 부르거나 CoTerm 의 PSU 주소를 실행기 밖에서 호출하지 않는다.
- 넣지 않는 설정: 소리 관련 키(0 만), 네트워크·서버·계정 키(WIFI, APN, PASS, SERVER, URL, SSID, IP, PORT, DRID, VEHICLE 이 들어간 키). 실행기가 거부한다.
- 설정 원복이 실패하면 실행기가 백업(`/mnt/user0/setting.ini.bench_bak`)을 남기고 남은 TC 를 돌리지 않는다. 그때는 멈추고 summary 에 그대로 적는다. 백업이 남아 있으면 다음 실행도 시작하지 않는다.
- 끝난 뒤 `bench_fwswap.py check <장비>` 로 설정 폴더가 백업 때와 같은지 본다(CRX 계열과 같다).
- 두 장비 모두 LTE·WiFi 로 서버와 통신한다. 서버로 뭔가 보내게 만드는 TC 는 검증1 에서 하지 않는다.

### 가짜 WebSocket 서버 (2026-12-15 추가, xvd302_xt 에서 확인)

DMS 서버 대신 PC 의 시험용 서버(`C:\qa-bench\tools\fake_dms_ws.py`)에 장비를 붙여서, 핸드셰이크와 프레임을 서버 쪽에서 본다. 장비는 USB(adb reverse)로 붙으므로 네트워크는 필요 없다.

- 스텝 세 가지가 더 있다.

  ```json
  {"do": "fake_ws", "opts": {"ver": "7.1", "ping_every": 10}},
  {"do": "reboot"},
  {"do": "ws_wait", "ev": "frame_rx", "match": {"op": "^pong$"}, "count": 2, "timeout": 60},
  {"do": "ws_absent", "ev": "frame_rx", "match": {"op": "^close$"}}
  ```

  - `fake_ws`: 가짜 서버를 띄우고 NET_URL 을 `ws://127.0.0.1:18080/dms7ws` 로 바꾼다. **바로 다음 스텝은 `reboot`** 여야 적용된다. 한 TC 에 한 번만 쓴다. NET_URL 은 이 스텝으로만, 이 주소로만 바뀐다(`setting` 스텝으로는 여전히 못 넣는다).
  - `ws_wait`: 가짜 서버 기록에 `ev` 가 같고 `match`(필드: 정규식)에 맞는 사건이 `count` 건 이상 나올 때까지 기다린다.
  - `ws_absent`: 그런 사건이 없어야 통과다. `after`(초, 기본 3)만큼 기다린 뒤 본다.
  - TC 가 끝나면 실행기가 가짜 서버를 내리고, 설정을 되돌리고(md5 대조), 재부팅한다. 따로 할 일은 없다.
- `opts`: `ver`("7.1", "7.0", "none"=X-Dms 헤더 없음), `ping_every`(초), `ping_payload`(바이트), `redirect`("/경로" 만), `redirect_count`, `status`(101 대신 보낼 상태), `bad_accept`, `close_after`(초), `close_code`, `no_pong`.
- 가짜 서버 기록: 실행 폴더의 `ws_<TC id>.jsonl`. 한 줄에 사건 하나다.
  - `ev`: `listen`, `accept`, `handshake`(request, host, x_dms, headers…), `response`(status, x_dms, location), `frame_rx`(장비→서버: op, fin, len, payload), `frame_tx`(서버→장비: op, len, seq), `closed`, `conn_end`, `stop`
  - `close_after` 로 서버가 Close 를 보내면, 장비의 Close 응답을 5초까지 받아 `frame_rx`(op=close, `after_close`=true, code)로 적고 끊는다. 응답이 없으면 `close_reply_timeout` 이 찍힌다. 장비가 Close 로 응답했는지는 `{"do": "ws_wait", "ev": "frame_rx", "match": {"op": "^close$"}}` 로 본다.
  - `reboot` 뒤의 `wait`·`absent` 는 새 부팅의 줄만 본다(`#### 로그 파일 바뀜` 표시 뒤). 재부팅 직전에 찍힌 앞 부팅의 줄은 보지 않는다. `acc_cycle` 뒤는 종료 줄도 봐야 해서 ACC 를 끊은 시점부터 본다.
  - `op`: `binary`, `cont`(조각의 뒤쪽), `ping`, `pong`, `close`
  - 시각 `t` 는 PC 시계(한국 시간)다. 장비 syslog 의 시각은 UTC 라서 9시간 차이가 난다.
- 근거 적는 법: 장비 로그는 지금처럼 `syslog.log L<줄>`, 가짜 서버 기록은 `ws_<TC id>.jsonl L<줄>` 과 그 줄의 내용을 적는다. 같은 사건이 양쪽에 다 찍히는 TC(Ping/Pong, 버전)는 양쪽을 다 인용한다. summary.txt 에 `ws_wait` 가 찾은 줄 번호가 나온다.
- 볼 수 없는 것: 서버가 API 메시지를 보내야 하는 TC(서버 명령, FOTA), wss:// 암호화 접속, 장비가 큰 메시지를 보내야 하는 TC. 이런 TC 는 미실행으로 적는다.
- 가짜 서버에 붙어 있는 동안 장비는 실제 서버에서 떨어진다(TC 하나에 3~4분). xvd302_vz 는 아직 해 본 적이 없다.
- 예시 spec: `C:\qa-bench\xvd\trial_fakews.json`.
