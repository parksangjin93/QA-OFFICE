# 회귀 시트 (완료된 일감 → 랙 하네스)

회사 PC 가 만든다. 랙 PC 세션이 받아서 돌리고, 안정된 TC 만 정기 시트(`spec_v2.xlsx`)로 옮긴다.
회사 PC 는 랙의 원본 시트를 건드리지 않는다.

## 들어 있는 것

| 파일 | 내용 |
|---|---|
| `CRX_regress.xlsx` | CRX 계열(CRX3212, TRX3208, VMC8PRO, XVM508) 회귀 TC. 시트 이름 `SPEC`, 열 19개는 `spec_v2.xlsx` 와 같다 |
| `CRX_regress.manifest.json` | 만든 시각, sha256, 들어 있는 TC 번호와 일감 |
| `README.md` | 이 파일 |

## 넣는 기준

- 검증1 통과 + 검증2 동의인 TC 만. 직접 시험·미실행·확인 필요·반박은 넣지 않는다.
- TC 번호는 `J<일감 숫자>_<원래 TC 번호 두 자리>` (예: CRX3212-705 의 TC-04 → `J705_04`).
- `출처` = `Jira`, `TAG` = `regression,jira,<일감 번호>`. 정기 기록(runs.db)에 섞여도 TAG 로 가려낼 수 있다.
- `비고` 첫 행에 커밋, 검증한 날짜·장비·펌웨어, 원래 TC 번호, 검증1 스펙에서 바꾼 점을 적는다.

## 검증1 스펙과 다른 점 (중요)

검증1 스펙의 SHELL_CHECK 기대값은 `T06_FIND_DONE` 같은 완료 표시였다. 하네스 PASS 는 "명령이 돌았다"는 뜻이었고,
통과·실패는 사람(Claude)이 uart.log 를 읽고 정했다. 그대로 옮기면 회귀 시험이 항상 통과한다.
그래서 이 시트는 기대값을 하네스가 스스로 판정하는 문자열로 다시 적었다.

- 명령이 그대로이고 기대값만 바꾼 스텝: 통과 당시 uart.log 의 실제 출력과 맞는지 회사 PC 에서 대조했다.
- 명령까지 바꾼 스텝: **장비에서 아직 돌려 보지 않았다.** `비고` 에 "아직 안 돌림" 으로 적혀 있다.
  (지금은 J705_01 스텝 2, J705_09 스텝 1)

## 랙에서 돌리기

fs2 의 파일을 직접 읽지 말고 랙으로 복사한 사본으로 돌린다. 복사한 파일의 sha256 을 manifest 와 대조한다.

```
cd "C:\Users\HW-RACK\Desktop\새 폴더\crx-harness"
python run_all.py --mode live --source daemon --only crx3212,trx3208 --spec <복사한 CRX_regress.xlsx> -k J705
```

- 한 일감만: `-k J705`. 전부: `-k` 를 뺀다.
- `--only` 는 그 TC 의 PRODUCT 열에 맞춘다. J705 는 `CRX,TRX` 다(원래 TC 의 조건이 "CRX3212 또는 TRX3208").

## 첫 실행에서 볼 것

- 회사 PC 검증은 **trx3208 한 대**로 했다. crx3212 에서는 한 번도 안 돌았다.
- J705 는 커밋 a5609610 이후 펌웨어에만 맞다. 그 전 펌웨어에는 `/opt/usb-adb` 가 없어 실패하는 것이 맞다.
- J705_01 스텝 2 는 전제 확인이다. 랙 장비 bootargs 에 `crx3212.usb_mode` 가 있으면 실패하고, 그건 FW 결함이 아니다.
- J705_09 스텝 2 는 `/mnt/user0/usb-adb` 가 없어야 통과다. USB ADB 를 수동으로 깔았던 장비는 실패할 수 있다.
- 설정을 바꾸는 TC 는 지금 없다(J705 는 전부 읽기 전용 명령과 재부팅 1회).

## 회사 PC 에서 다시 만들기

```
cd C:\qa-bench\regress
..\.venv\Scripts\python make_regress.py --publish
```

검사(열 구성, 번호 형식·중복, TAG, 소리 관련 키, 판정이 안 되는 기대값)를 통과해야 파일이 만들어진다.

## 자동 반영 (2026-12-19 추가)

- 검증2 가 끝나면 회사 PC 가 통과·동의한 TC 의 기대값을 판정형으로 바꾸고, 검증1 때의 실제 출력으로 검산해 "회귀 후보"를 만든다.
- 사용자가 현황판에서 후보를 골라 "회귀에 넣기"를 누르면 `store\<작업>.json` 에 적히고, `make_regress.py --publish` 가 돌아 이 시트에 들어온다.
- 자동으로 들어온 행은 비고가 "자동 반영:" 으로 시작한다. 명령은 검증1 그대로이고 기대값만 바뀐 것이다.
- 손으로 적은 같은 번호(J705_xx)가 있으면 자동 후보는 넣지 않는다. 설정을 바꾸는 TC(SETTING)는 아직 자동으로 넣지 않는다.
- 내용이 그대로면 파일을 다시 쓰지 않는다. manifest 의 sha256 이 바뀌었을 때만 새로 받아 가면 된다.
- XVD-302 후보도 랙으로 올린다(2026-12-21 부터). 아래 "XVD-302" 절을 본다.

## 어느 펌웨어에서 돌려야 하나 (2026-12-19 추가)

- 회귀 TC 는 그 일감의 수정이 들어간 펌웨어에서만 통과한다. 수정 전 펌웨어에서 실패하는 것은 정상이고, 결함이 아니다.
- `CRX_regress.manifest.json` 의 `needs` 에 일감마다 필요한 수정 커밋(`commit`), 회사 PC 에서 통과를 확인한 장비(`verifiedOn`)와 펌웨어(`verifiedFw`)가 있다.
  예: `"CRX3212-705": {"commit": "a5609610", "verifiedOn": "trx3208", "verifiedFw": "X705.1"}`
- 랙 장비의 펌웨어에 그 커밋이 들어 있는지 모르면 돌리지 않는다. 그 커밋이 들어간 정식 RC 가 랙에 올라온 뒤에 돌리면 된다.
- 정기 실행(run_until)이 도는 동안에는 돌리지 않는다. 장비 입력을 정기 실행이 쥐고 있다.

## 결과를 회사 PC 로 넘기는 형식 (랙 세션 mkresult.py, 2026-12-19)

- 위치: `rack_export\regress\results\<장비>_<yyyymmdd_HHMMSS>.json`
- 내용: `{"at", "endedAt", "dut", "product", "fw", "spec", "specSha256", "harness", "runDir", "cases": [{"id", "outcome", "reason"}]}`
  outcome 은 passed / failed / skipped / infra. reason 은 통과가 아닐 때만.
- TC 가 전부 건너뛰어진 실행은 올리지 않는다.
- 정기 시트로 옮긴 번호는 `results\moved.json` 에 `{"J705_04": "TC258"}` 꼴로 남긴다. 2026-12-19 기준 다음 번호는 TC258 이다.

## XVD-302 (2026-12-21 추가)

사용자 지시로 XVD-302 도 CRX 계열과 같은 길로 보낸다. 승인된 XVD-302 TC 가 생기면 이 폴더에 세 파일이 올라온다.

| 파일 | 내용 |
|---|---|
| `XVD_regress.xlsx` | CRX_regress.xlsx 와 같은 열 구성의 시트. PRODUCT 는 `XVD`, TC_ID 는 `JX<일감 숫자>_<두 자리>` (예: JX759_04) |
| `XVD_regress.manifest.json` | sha256, TC 목록, 일감, `needs`(수정 커밋·회사 PC 에서 통과한 장비와 펌웨어) |
| `XVD_regress.json` | 같은 TC 의 회사 PC 실행기(xvd_run.py)용 원본 스텝. 시트와 순서가 다른 곳(ACC 구간)을 대조할 때 참고용 |

- 판정 스텝(CHECK, ABSENT, SHELL_CHECK)은 검증1 때의 명령·문자열 그대로다. MATCH 는 모두 `REGEX` 다.
- ACTION 은 랙 xvd302-harness 가 받는 이름으로 낸다(2026-12-21 랙 세션이 알려 준 7개 중 SHELL, WAIT, REBOOT, ACC_BLINK 만 쓴다).

| 회사 PC 실행기 스텝 | 시트에 나가는 ACTION | 비고 |
|---|---|---|
| reboot | `REBOOT` | |
| sleep | `WAIT:<초>` | |
| setting (있는 키) | `SHELL:sed -i 's/^<키>=.*/<키>=<값>/' /mnt/user0/config/setting.ini` | TAG 맨 앞에 `setting_change` 를 붙인다. 원복 행은 넣지 않는다(하네스가 한다). NAND 경로만 쓴다 |
| setting + add (없는 키) | `SHELL:grep -q '^<키>=' <파일> && sed -i 's/^<키>=.*/<키>=<값>/' <파일> \|\| sed -i '/^<기준 키>=/a <키>=<값>' <파일>` | 있으면 값만 바꾸고 없으면 기준 키 다음 줄에 넣는다. **랙 장비에서 아직 안 돌려 봤다**(비고에도 적힌다). 회사 PC 에서는 같은 sed 삽입으로 됐다 |
| psu 로 전압을 내림 … psu restore | `WAIT:120` 다음 `ACC_BLINK:<초>` 한 스텝 | 끊어 두는 시간은 60초 + 그 구간에 있던 sleep. 그 구간과 그 뒤의 CHECK 는 ACC_BLINK 뒤로 모으고, 첫 CHECK 는 TIMEOUT_FROM=ACTION, 나머지는 PREV_STEP 로 적는다 |

- **랙 하네스의 실행 순서에 맞춘 것(2026-12-21 랙 세션이 알려 줌).** 랙은 한 TC 의 ACTION 을 전부 먼저 실행하고, 마지막 ACTION 이 도는 동안과 그 뒤의 로그만 본다. 그래서:
  - 시트의 행 순서를 ACTION → 로그 CHECK·ABSENT → SHELL_CHECK 로 낸다. 첫 CHECK 만 TIMEOUT_FROM=ACTION, 나머지 CHECK 는 PREV_STEP 이다.
  - REBOOT 와 ACC_BLINK 가 같이 있는 TC 에서, 재부팅 뒤 부팅 완료를 기다리던 CHECK(`FW_VERSION`, `RecorderFWVersion`, `BOOT`)는 뺀다. 뺀 문자열은 그 TC 의 비고에 적힌다.
  - 마지막 ACTION 앞에 부팅 줄이 아닌 로그 판정이 있는 TC 는 랙으로 옮기지 않는다(만들 때 "건너뜀" 으로 나온다. TC 를 나눠야 한다).
  - 판정 사이의 기다림은 `SHELL_CHECK sleep N; echo WAITED::WAITED` 로 낸다(한 번에 30초까지). 이 경우에는 행 순서를 바꾸지 않는다.
  - 같은 SHELL_CHECK 가 두 번 있으면 하나만 남긴다(적용 직후 되읽기와 재부팅 뒤 되읽기가 랙에서는 둘 다 재부팅 뒤에 돈다).
- **랙 하네스가 보는 줄에 맞춘 것(2026-12-21 랙 세션이 알려 줌).**
  - 패턴의 `\(이름:\d+\)` 는 `\(이름(:\d+)?\)` 로 낸다(랙은 판정 전에 `(이름:숫자)` 를 `(이름)` 으로 바꾼다).
  - `ACC Detect!!` 는 `ACC Detect` 로 낸다.
  - 줄 맨 앞(날짜·호스트명·facility)에 기대는 `^...` 패턴은 CHECK·ABSENT 로 내지 않는다(랙은 본문만 판정한다). 지금 부팅의 로그 파일에서 줄 수를 세는 SHELL_CHECK(아래 '로그 파일을 세는 SHELL_CHECK' 의 명령)로 바꾼다. 없어야 하면 기대 `^0$`, 있어야 하면 `^[1-9][0-9]*$`. `\d`·`\S` 는 `[0-9]`·`[^ ]` 로 바꿔 넣는다. 바꾼 패턴은 그 TC 의 비고에 적힌다. 이 명령은 회사 PC 장비(xvd302_xt)에서 확인했다(없어야 하는 이름 0, 지금 이름 2477).
- **순서가 바뀔 수 있는 줄(2026-12-21 랙 세션이 알려 줌).** 검증1 때 같은 초에 찍힌 연속 CHECK(예: `RECORD ON(SD)` 와 `RECORD ON(EMMC)`)는 장비·부팅마다 순서가 바뀔 수 있다. 랙은 실시간으로 읽는 줄을 CHECK 순서대로 소비해서 뒤의 줄이 먼저 나오면 지나쳐 버린다.
  - 묶는 것은 **마지막 ACTION 이 끝난 뒤에 나오는 줄끼리만**이다. REBOOT 는 BOOT 줄에서, ACC_BLINK 는 ACC Detect 줄에서 끝난다. ACTION 도중에 찍힌 줄(ACC_BLINK 의 `ACC Remove`, `Active mode -> Guard mode`, 커널 threshold 줄)은 버퍼에 있고 CHECK 마다 처음부터 훑으므로 묶지 않고 줄마다 CHECK 하나로 낸다.
  - 묶음의 CHECK 는 전부 `(?:A|B)` 로 낸다(묶음의 줄 수만큼 반복). 순서와 상관없이 다 나올 때까지 기다린다.
  - 각 줄이 실제로 나왔는지는 맨 뒤의 SHELL_CHECK 로 따로 본다(아래 명령, 기대 `^[1-9][0-9]*$`).
  - 묶인 패턴은 그 TC 의 비고에 적힌다. 지금은 JX740_06 의 RECORD ON 두 줄만 이렇게 나간다.
- **로그 파일을 세는 SHELL_CHECK.** `f=$(ls -t /mnt/user0/syslog_2* | grep -v '[.][0-9]*$' | head -1); cat $f.0 $f 2>/dev/null | grep -cE '<패턴>'`. 장비는 syslog 가 5MB 를 넘으면 `<이름>.0` 으로 넘기고 새로 쓰므로 지금 부팅의 파일과 그 `.0` 을 같이 읽는다.
- **옮기며 달라지는 점.** 회사 PC 실행기는 ACC 를 끊은 뒤 로그를 보고 나서 다시 넣지만, 랙은 ACC_BLINK 가 끝난 뒤에 로그를 본다. 그래서:
  - ACC 를 끊은 상태에서 하는 SHELL_CHECK 가 있는 TC 는 랙으로 옮기지 않는다(만들 때 "건너뜀" 으로 나오고 시트에 없다).
  - ABSENT 는 SCOPE=TC 로 나간다. 회사 PC 에서는 ACC 를 다시 넣기 전까지만 봤는데, 랙에서는 TC 전체를 보게 된다. 복귀 뒤에 그 문자열이 찍히는 FW 라면 랙에서만 실패할 수 있다.
  - ABSENT 바로 뒤의 CHECK 도 PREV_STEP 로 나간다. 하네스가 ABSENT 를 기준 스텝으로 못 쓰면 ACTION 으로 바꿔 넣는다.
- ACC_BLINK 는 ACC 를 끊으면 Guard 로 가는 설정에서만 맞다. **ACC 를 끊었을 때 Guard 로 가는지 꺼지는지는 장비 설정(DELAYED_GUARD_MODE, GUARD_MODE_TIMEOUT 등)에 따른다.** 회사 PC 장비는 DELAYED_GUARD_MODE=0, GUARD_MODE_TIMEOUT=600 이었다. 랙 장비 설정이 다르면 `Active mode -> Guard mode` 줄에서 실패한다(FW 결함이 아니라 전제 차이).
- 회사 PC 에서는 부팅 직후 Guard 에 들어갔다 13초 만에 나오면 adb 용 USB 가 죽은 일이 한 번 있었다(커널 `UsbFfs-worker: page allocation failure`). 그래서 WAIT:120 과 60초 이상의 ACC_BLINK 를 쓴다.
- 한 묶음(3대)이 ACC 채널을 같이 쓰므로 `ACC_BLINK` 가 들어간 TC 는 묶음 단위로 돈다.
- `needs` 의 커밋이 없는 펌웨어에서는 실패하는 것이 맞다. 회사 PC 에서 통과한 펌웨어는 커밋 빌드 이름(예: ac4eed_261218)이라 랙의 RC 이름과 다르다. 그 커밋이 들어간 RC 가 올라온 뒤에 돌린다.
- 가짜 서버가 필요한 TC(fake_ws)는 회사 PC 전용이라 이 시트에 넣지 않는다.
- 결과는 지금처럼 `results\<장비>_<시각>.json` 의 `cases[].id` 에 `JX759_04` 같은 번호 그대로 올리면 대시보드의 "회귀에 넣은 완료 일감 TC" 표에 붙는다. 정기 시트로 옮기며 번호를 바꾸면 `results\moved.json` 에 `{"JX759_04": "XVD-043"}` 처럼 적는다.
- FW_COND 칸은 비워서 낸다. 수정 커밋이 들어간 RC 이름이 정해지면 랙에서 채운다(`needs` 참고).

