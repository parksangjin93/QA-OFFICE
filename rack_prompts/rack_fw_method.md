# 랙 펌웨어 올리기 방법 (CRX 계열, XVD-302)

- 작성: 랙 PC 세션(rack-A), 2026-12-08. 고침: 2026-12-24 (검증1 이 끝나도 펌웨어를 되돌리지 않는 구성으로 바뀜).
- 근거: CRX3212-674 검증(2026-12-07, 2026-12-08)에서 3대 모두 RC11 → X674.1 → RC11 왕복을 두 번씩 한 것과, 2026-12-24 에 trx3208 한 대로 이 문서의 명령을 그대로 돌려 본 것. 해 보지 않은 것은 "해 본 적 없음"이라고 적었다.
- 여기 적힌 방법 말고 다른 방법(FOTA, U-Boot, USB 등)은 쓰지 않는다.
- 대상 장비는 아래 5대다. xvm508 은 이 문서의 방법으로 올리지 않는다. `rack_xvd302_` 로 시작하는 두 대는 "공통", "장비별" 절이 아니라 맨 끝의 "XVD-302 랙 장비" 절만 따른다(2026-12-29 추가).

  | 일감 파일·지시문의 이름 | 랙 내부 이름 | 이미지 파일 이름의 머리 | 로그의 버전 표기 |
  |---|---|---|---|
  | `rack_crx3212` | crx3212 | `CRX3212_` | `CG3-<버전>` |
  | `rack_trx3208` | trx3208 | `TRX3208_` | `TR3-<버전>` |
  | `rack_vmc8pro` | vmc8pro | `VMC8PRO_` | `VMC3-<버전>` |
  | `rack_xvd302_xt` | 랙 #4 | `XVD-302_` (끝에 X) | `<sha6>_<날짜>X` |
  | `rack_xvd302_vz` | 랙 #5 | `XVD-302_VZ_` (끝에 X) | `VZ_<sha6>_<날짜>X` |

  - 도구(`fwswap.py`, `n_final_check.py`)는 두 이름을 다 받는다. 지시문이 준 "대상 장비" 값을 그대로 넣으면 된다.
- **한 번의 검증1 은 요청에 적힌 장비 한 대만 올린다.** 나머지 장비는 그 시간에 정기 하네스가 돌고 있을 수 있다.
- **검증1 이 끝나도 펌웨어를 되돌리지 않는다.** 장비는 수정 빌드인 채로 남는다(2026-12-23 사용자 결정). 정식 RC 로 되돌리는 것은 사용자가 따로 요청했을 때만 한다.

## 공통

### 방식

SD 카드의 `program` 폴더에 이미지를 넣고 재부팅하면 장비가 스스로 설치한다.

### 준비물 (랙 PC)

- 작업 폴더 `C:\fw674` 와 그 안의 `fwswap.py`, `n_final_check.py`. 명령은 `C:\fw674` 에서 돌린다.
- `fwswap.py` 는 `C:\Users\HW-RACK\Desktop\새 폴더\xvm205_auto\x205.py` 를 불러 쓴다.
- 장비 콘솔은 상시 로그 프로그램(`continuous_log.py --dut <장비>`)의 입력 통로로 쓴다. 이 프로그램이 떠 있어야 한다. 떠 있는지는 실행기의 사전 점검이 본다.
- 올릴 이미지는 검증 실행기가 작업 폴더에 복사해 둔다.
  ```
  C:\fw674\qa_base_<장비 이름>\fw\<일감 번호>\<제품>_<버전>.img
  ```
  - 한 폴더에 세 제품의 이미지가 같이 있고, 같은 제품의 이미지가 여러 차수(`X705.1`, `X705.2` …) 있을 수 있다.
  - **대상 장비의 제품으로 시작하는 파일만 올린다.** 어느 차수가 이 일감 커밋의 빌드인지는 `python verify_report.py --job <일감> --list` 의 `firmware` 항목(파일, 만든 시각, 릴리즈 노트)으로 가린다. 고르는 기준은 `bench_fw_method.md` 와 같다.
  - `fwswap.py` 는 장비의 제품과 파일 이름의 머리가 다르면 거부한다(`제품이 다른 이미지: …`).

### 올리기 전 확인

1. 대상 장비의 로그 폴더에 `dut_<CRX|TRX|VMC>.lock` 이 없는지 본다. 있으면 다른 프로그램이 그 장비의 입력 포트에 붙어 있는 것이다. 올리지 않고 멈춘다. (실행기의 잠금과 사전 점검을 통과했다면 없어야 한다. 프로세스 명령줄로는 확인하지 않는다. 랙에서는 읽히지 않는다.)
2. 올릴 이미지의 md5 를 원본(검증 도구가 알려준 경로)과 대조한다.
3. **상태를 백업한다. 필수다.** 끝난 뒤 확인이 이 백업과 비교한다.
   ```
   cd C:\fw674
   $env:PYTHONIOENCODING='utf-8'
   python -u fwswap.py backup <장비 이름>
   ```
   - 출력의 `VERSION=`, setting.ini 의 md5, 줄 수를 적어 둔다. 이 값이 "시작 전" 값이다.
   - **현재 버전은 무엇이든 된다.** 앞선 검증1 이 남긴 커밋 빌드일 수 있다. 기록만 한다.
   - setting.ini 사본이 SD(`/mnt/mmc0/v674_setting_backup.ini`)와 PC(`C:\fw674\backup\`)에 남는다.
   - 설정 폴더 두 곳(`/mnt/user0/config`, `/mnt/user0`)의 파일 이름 목록도 같이 적힌다(출력의 `file:` 줄, `C:\fw674\backup\<장비>_config_files.json`).
   - 백업 기록은 장비마다 한 벌이고 매번 덮어쓴다. 한 검증 안에서 백업은 시작 때 한 번만 한다. 수정 전 빌드와 수정 빌드를 차례로 올리는 경우에도 다시 백업하지 않는다(다시 하면 "시작 전" 값이 바뀐다).

   실제 출력(2026-12-24, trx3208, 일부):
   ```
   [08:40:59]    VERSION=1.3.0.RC11
   [08:40:59]    e0323cec33a86a079f2c03be65eb946f  /mnt/user0/config/setting.ini
   [08:40:59]    1255 /mnt/user0/config/setting.ini
   [08:41:00]    /mnt/mmc0/v674_setting_backup.ini: No such file or directory
   [08:41:04] setting.ini 1259줄 받음 -> C:\fw674\backup
   ```
   (`1259줄 받음` 은 콘솔로 받아 PC 에 저장한 사본의 줄 수라 장비의 줄 수와 몇 줄 다를 수 있다. 비교에는 장비가 센 값을 쓴다.)

### 올리기

```
python -u fwswap.py install <장비 이름> <이미지 전체 경로>
```

- 이미지는 전체 경로로 준다(2026-12-24 부터). 파일 이름만 주면 `C:\fw674` 바로 아래에서 찾는다.
- **한 번에 한 대만 한다.** PC 쪽에서 이미지를 내주는 HTTP 포트가 하나로 고정이다. 이 포트는 `fwswap.py` 만 쓴다(하네스는 PC 에서 HTTP 를 띄우지 않는다). 다른 장비로 도는 정기 하네스와는 겹치지 않는다.
- 스크립트가 하는 일, 순서대로:
  1. 장비에 로그인하고 현재 상태를 읽는다.
  2. SD 의 `program` 폴더를 만들고 그 안의 옛 이미지를 지운다.
  3. PC 가 이미지가 있는 폴더를 HTTP 로 띄우고, 장비가 받아서 SD 의 임시 파일로 쓴다.
  4. 받은 파일의 md5 를 PC 의 이미지와 비교한다. 다르면 임시 파일을 지우고 끝낸다. 이때 장비는 바뀌지 않는다.
  5. 같으면 `program` 폴더로 옮기고 `reboot` 을 보낸다.
  6. 장비가 설치하고 스스로 한 번 더 재부팅한다. 부팅이 끝날 때까지 기다린다(최대 25분).
  7. 다시 로그인해서 상태를 읽고, `program` 폴더의 이미지를 지운다.
- 결과는 화면 출력과 `C:\fw674\results\<시각>_<장비>_<이미지>.json` 에 남는다(`ok`, `boot_done`, 시작·끝 시각).

### 올린 뒤 확인

출력에 아래 줄이 차례로 다 있어야 한다. 하나라도 없으면 실패로 본다.

| 줄 | 뜻 |
|---|---|
| `(dvr_app) old version(<전 버전>), new version(<새 버전>)` | 설치 시작 |
| `(dvr_app) Upgrade succeed` | 설치 성공 |
| `(dvr_app) Same version(<새 버전>), FW upgrade skip...` | 다시 부팅해 보니 새 버전임 |
| `RecorderFWVersion : <새 버전>(...)` | 앱이 보고하는 버전 |
| `post: VERSION=<새 버전>` | 셸에서 읽은 버전 |
| `post: <md5>  /mnt/user0/config/setting.ini` | 백업 때의 md5 와 같아야 함 |

실제 출력(2026-12-24, trx3208, 1.3.0.RC11 → X674.1, 이미지를 전체 경로로 줌, 5분 45초):
```
[08:42:35]   dl: 370f973a79d16cd888b586aff147000e  /mnt/mmc0/.v674_dl.tmp
[08:42:40] reboot 보냄
[08:42:50] Loader Start: ok
[08:44:27] BOOT 줄: (LogWriter) BOOT
[08:45:46] BOOT 줄: (LogWriter) BOOT
[08:46:31]   log: ... (dvr_app) old version(TR3-1.3.0.RC11), new version(TR3-X674.1)
[08:46:31]   log: ... (dvr_app) Upgrade succeed
[08:46:31]   log: ... (dvr_app) Same version(TR3-X674.1), FW upgrade skip...
[08:46:31]   log: ... (dms4:uploader) RecorderFWVersion : TR3-X674.1(TR3-X674.1;HWV-2003)
[08:46:56]   post: VERSION=X674.1
[08:46:56]   post: e0323cec33a86a079f2c03be65eb946f  /mnt/user0/config/setting.ini
[08:46:56]   post: 1255 /mnt/user0/config/setting.ini
```

### 시험 도중 확인

설정을 바꾼 TC 뒤, 그리고 설정 적용에 실패해 다시 시도하기 전에 돌린다. 아무것도 지우지 않는다.

```
python n_final_check.py <장비 이름> --mid
```

- 버전은 비교하지 않는다. setting.ini 의 md5·줄 수, 하네스 백업 파일(`/mnt/user0/setting.ini.harness_bak`)이 남았는지, 설정 폴더 파일 목록을 백업 때와 비교한다.
- 설정 적용에 실패한 뒤에는 `--run`, `--tc` 를 같이 준다(`rack_harness_method.md` 4번의 재시도 절차).
  ```
  python n_final_check.py <장비 이름> --mid --run <그 장비의 하네스 실행 폴더> --tc <적용에 실패한 TC_ID>
  ```
  - `/mnt/user0/config` 에 새 파일이 정확히 하나 생겼고 없어진 파일이 없을 때만, 도구가 그 파일을 판정한다. 기준은 하나다: 새 파일과 setting.ini 를 줄 단위로 비교해서, 새 파일에만 있는 줄이 전부 그 TC 가 넣으려던 KEY=VAL 이고 setting.ini 에만 있는 줄이 전부 그 KEY 의 원래 줄일 때 "이름이 틀린 복사본"으로 본다. setting.ini 와 완전히 같은 파일은 복사본으로 보지 않는다.
  - 복사본이면 도구가 직접 지우고 목록을 다시 확인한다. 이때 아래 두 줄이 나온다. **결과에는 `STRAY_FOUND` 줄을 옮겨 적는다**(장비, 파일, 크기, md5 가 이 줄에 있다. `STRAY_REMOVED` 줄에는 경로만 있다).
    ```
    <장비> | STRAY_FOUND 장비=… 파일=… 크기=… md5=… 판정=이름이 틀린 복사본 (…, TC …)
    <장비> | STRAY_REMOVED <파일>
    ```
  - 지우지 않은 경우 `STRAY_KEEP <파일>: <이유>` 가 나온다. 이름이 setting.ini 인 파일, 시작 전 목록에 있던 파일, `/mnt/user0/config` 밖의 파일은 어떤 경우에도 지우지 않는다.
  - 판정과 삭제는 이 도구만 한다. `rm` 을 직접 보내지 않는다.
  - `--run` 에 주는 실행 폴더와 `--tc` 에 주는 TC_ID 는 `rack_harness_method.md` 4번에 적혀 있다.

실제 출력(2026-12-24, trx3208, 커밋 빌드가 올라가 있는 상태):
```
trx3208 | VERSION=X674.1
trx3208 | e0323cec33a86a079f2c03be65eb946f  /mnt/user0/config/setting.ini
trx3208 | 1255 /mnt/user0/config/setting.ini
trx3208 | /mnt/user0/setting.ini.harness_bak: No such file or directory
trx3208 | PROGRAM=0
trx3208 | FILES_SAME 설정 폴더 파일 16개, 백업 때와 같음
trx3208 | RESULT OK
```

### 끝난 뒤 확인

검증1 의 마지막에 한 번 돌린다. 펌웨어는 되돌리지 않은 상태에서 돌린다.

```
python n_final_check.py <장비 이름> --keep-fw
```

- **장비 이름을 반드시 적는다.** 이름이 없거나 틀리면 실행을 거부한다(종료 코드 2). 2026-12-08 판에서는 이름이 없으면 3대를 다 봤는데, 정기 하네스가 도는 다른 장비의 콘솔에 붙게 되므로 막았다.
- 마지막 줄이 `<장비> | RESULT OK` 여야 한다. 종료 코드는 OK 면 0, 아니면 1 이다.
- 버전은 비교하지 않고 보여주기만 한다. 결과의 fw 는 여기 나온 `VERSION=` 과 로그의 `RecorderFWVersion` 줄로 적는다.
- 비교하는 것(기준은 이번 실행 시작 때의 백업):
  - setting.ini 의 md5 와 줄 수. 다르면 `STATE_DIFF 백업 때 […] 지금 […]`.
  - `/mnt/user0/setting.ini.harness_bak` 가 없어야 한다. 있으면 하네스가 원복하지 못한 TC 가 있는 것이다.
  - `PROGRAM=0` (SD 의 `program` 폴더가 비어 있음).
  - 설정 폴더의 파일 목록. 같으면 `FILES_SAME`, 다르면 `FILES_DIFF 새로 생김: [...] 없어짐: [...]`.
    - 새로 생긴 파일은 **지우지 않는다.** 장비와 파일 이름을 결과의 summary 에 적는다.
- 이 확인이 지우는 것은 이 도구가 SD 에 직접 만든 두 파일뿐이다: `/mnt/mmc0/v674_setting_backup.ini`(백업 때 만든 사본), `/mnt/mmc0/.v674_dl.tmp`(이미지를 받다 만 임시 파일). 설정 폴더의 파일은 지우지 않는다.
- 이 확인을 돌린 뒤에는 SD 의 사본이 없다. 그 뒤에 또 올릴 일이 있으면 백업부터 다시 한다.

실제 출력(2026-12-24, trx3208, X674.1 을 올린 뒤, 종료 코드 0):
```
trx3208 | VERSION=X674.1
trx3208 | e0323cec33a86a079f2c03be65eb946f  /mnt/user0/config/setting.ini
trx3208 | 1255 /mnt/user0/config/setting.ini
trx3208 | /mnt/user0/setting.ini.harness_bak: No such file or directory
trx3208 | /mnt/mmc0/v674_setting_backup.ini: No such file or directory
trx3208 | PROGRAM=0
trx3208 | FILES_SAME 설정 폴더 파일 16개, 백업 때와 같음
trx3208 | RESULT OK
```

### 올린 빌드가 부팅하지 못할 때

- 지금까지 랙에서 부팅 실패는 한 번도 없었다. 그래서 **아래 절차는 해 본 적 없음**이다.
- 정상 부팅은 `Loader Start` 뒤 약 50~60초에 `RecorderFWVersion` 이 나온다. `fwswap.py install` 이 25분을 기다려도 부팅 완료 줄을 못 보면 결과 파일의 `boot_done` 이 false 로 남는다.
- 그때 할 일:
  1. 장비에 로그인이 되는지 한 번만 본다. `python n_final_check.py <장비 이름> --mid` 를 돌린다. 셸이 안 올라오면 `<장비> | 로그인 실패` 와 `<장비> | RESULT FAIL` 이 나온다. 이 명령은 장비에서 아무것도 지우지 않고 백업 기록도 건드리지 않는다. **여기서 `fwswap.py backup` 을 돌리지 않는다**(백업 기록이 덮어써져 "시작 전" 값을 잃는다).
  2. **셸이 올라오면** 비상용 원복 이미지로 한 번만 올리고(`python -u fwswap.py install <장비 이름> <제품>_1.3.0.RC11.img`), 성공하든 실패하든 거기서 멈춘다.
  3. **셸이 안 올라오면** 아무것도 더 하지 않고 멈춘다. ACC 를 끊었다 넣거나 다시 올리기를 반복하지 않는다. 랙은 전원(B+)을 끊을 수 없다. 사람이 가서 조치해야 한다.
- 멈출 때 사유에 적는다: 장비 이름, 올리려던 이미지 파일 이름, 마지막으로 본 로그 줄, 셸이 올라왔는지.
- 비상용 원복 이미지: `C:\fw674\<제품>_1.3.0.RC11.img`. 사본이 `C:\fw_keep\` 에 있다. `C:\fw_keep\` 은 읽기만 한다(쓰거나 지우지 않는다). `C:\fw674` 의 것이 없어졌을 때만 거기서 `C:\fw674` 로 복사해 쓴다.

### 정식 RC 로 되돌리기 (사용자가 요청했을 때만)

검증1 은 이 절을 하지 않는다. 사용자가 따로 요청했을 때 랙 PC 세션이 한다.

```
python -u fwswap.py backup <장비 이름>
python -u fwswap.py install <장비 이름> <제품>_1.3.0.RC11.img
python n_final_check.py <장비 이름> --keep-fw
```

2026-12-24 에 trx3208 을 X674.1 → 1.3.0.RC11 로 이 순서대로 되돌렸다(이미지를 파일 이름으로 줌, 5분 43초, 마지막 확인 `RESULT OK`).

### 실제로 겪은 문제

- crx3212 가 이미지를 못 받은 적이 한 번 있다(`can't connect to remote host ... No route to host`). 스크립트가 "md5 불일치 또는 받기 실패 -> 설치 안 함"으로 끝났고 장비는 그대로였다. 같은 명령을 다시 돌려서 성공했다. 두 번 연속 실패한 적은 없다. 두 번 연속 실패하면 멈춘다.
- PowerShell 에서 출력을 파일로 받으면 위 메시지가 오류처럼 보이고 종료 코드가 1 이 된다. 내용을 읽고 판단한다.
- crx3212 는 설치 직후 첫 부팅에서 `RecorderFWVersion` 이 한 번은 전 버전으로 찍힌다. 마지막 줄을 본다.

## 장비별

현재 버전은 2026-12-24 에 읽은 값이다. 검증1 이 돌 때마다 바뀌므로, 실제 값은 매번 백업 때 읽는다.

| 장비 | 2026-12-24 현재 버전 | 비상용 원복 이미지 | 한 번 올리는 데 걸리는 시간 |
|---|---|---|---|
| `rack_vmc8pro` | `1.3.0.RC11` | `C:\fw674\VMC8PRO_1.3.0.RC11.img` (183,671,628 바이트, md5 `d8ef2eba40a4bd4dba3ee06804cb40f8`) | 약 6분 |
| `rack_crx3212` | `X697.1` (커밋 빌드. 사용자 결정으로 되돌리지 않음) | `C:\fw674\CRX3212_1.3.0.RC11.img` (183,672,476 바이트, md5 `8f76ac8f876fd95148e818286b2ad043`) | 약 11~15분 (이 장비만 이미지 받기가 8~11분으로 느리다) |
| `rack_trx3208` | `1.3.0.RC11` | `C:\fw674\TRX3208_1.3.0.RC11.img` (183,671,324 바이트, md5 `54cb91f827ff95c6658f6ab0eee400d6`) | 약 6분 |

- 걸리는 시간은 받기와 설치·재부팅 2회를 합친 것이다. vmc8pro, crx3212 의 시간은 2026-12-08 기록이고, trx3208 은 2026-12-24 에 5분 45초였다.
- 2026-12-24 에 이 문서의 명령으로 실제 돌려 본 장비는 trx3208 한 대다. vmc8pro, crx3212 는 12/8 판의 명령(이미지를 파일 이름으로 줌, 끝난 뒤 버전까지 비교)으로만 해 봤다.

## xvm508 — 방법 없음

## XVD-302 랙 장비 (rack_xvd302_xt, rack_xvd302_vz. 2026-12-29 초안)

**이 방법으로 랙에서 FW 를 올려 본 적이 아직 없다.** 랙 XVD 는 지금까지 FOTA 로만 올렸다. 도구(`xvd_fwswap.py`)는 회사 PC 의 `bench_fwswap.py` XVD 부분을 떼어 낸 것이고, 회사 PC XT 장비에서는 같은 코드로 성공한 적이 있다. 랙에서는 `state` 만 돌려 봤다. 첫 실행은 #4(rack_xvd302_xt) 한 대로 사용자가 보는 자리에서 한다. 내려 올리기(예전 빌드 설치)는 XVD 에서 해 본 적이 없다.

CRX 계열용인 위의 "공통", "장비별" 절(fwswap.py, n_final_check.py)은 해당 없다.

### 방식

adb push 로 SD 에 이미지를 넣고 → md5 대조 → `/mnt/mmc0/program/` 으로 옮김 → `adb reboot` → 새 버전이 올라와 1분 유지될 때까지 기다린다(최대 30분). FOTA 는 쓰지 않는다.

### 준비물 (랙 PC)

| 무엇 | 위치 |
|---|---|
| 도구 | `C:\fw674\xvd\xvd_fwswap.py` (랙 값은 옆의 `xvd_site.json`. 고치지 않는다) |
| 시작 전 상태 기록 | `C:\fw674\xvd\fwswap_backup\<장비>_state.json` (장비마다 한 벌, 매번 덮어씀) |
| 설치 기록 | `C:\fw674\xvd\fwswap_results\` |
| 이미지 | 실행기가 작업 폴더에 복사해 준 것만 쓴다: `fw\<일감 번호>\`(수정 빌드), `fw_prev\<일감 번호>\`(직전 빌드) |

### 이미지 규칙

| 장비 | 받는 이미지 |
|---|---|
| rack_xvd302_xt (#4, adb 0011280) | `XVD-302_<sha6>_<날짜>X.img` — 끝에 X 있음, `VZ_` 없음 |
| rack_xvd302_vz (#5, adb 0010506) | `XVD-302_VZ_<sha6>_<날짜>X.img` — 끝에 X 있음, `VZ_` 있음 |

- 도구가 X 유무와 XT/VZ 계열을 보고 다르면 거부한다. 거부되면 다른 이미지를 찾아 넣지 않는다. 멈추고 이미지 파일 이름을 적는다.
- 이미지는 771~820MB(12/28 빌드 기준)이고 SD 여유는 약 1.2GB 다. 도구는 여유가 이미지 크기 + 100MB 보다 적으면 설치하지 않는다. 그때 SD 의 파일을 지워서 자리를 만들지 않는다. 멈춘다.

### 올리기 전 확인

```
cd C:\fw674\xvd
$env:PYTHONIOENCODING='utf-8'
python xvd_run.py    preflight <장비>
python xvd_fwswap.py backup    <장비>
```

- `preflight` 가 `"ok": true` 가 아니면 올리지 않는다.
- `backup` 은 장비에 아무것도 쓰지 않는다. 버전, setting.ini(내장·SD) md5 와 줄 수, 설정 폴더 두 곳의 파일 목록을 PC 에 적어 둔다.
- **한 검증 안에서 `backup` 은 맨 처음 한 번만 한다.** 직전 빌드와 수정 빌드를 차례로 올려도 다시 하지 않는다. 다시 하면 끝난 뒤의 `check` 가 의미가 없어진다.
- 설정 파일은 이 도구가 백업·복원하지 않는다. 설정 원복은 `xvd_run.py` 가 TC 마다 한다.

### 올리기

```
python xvd_fwswap.py install <장비> <이미지 전체 경로>
```

- 마지막 줄이 `RESULT OK <버전>` 이면 성공이다. 그 줄을 그대로 적는다.
- 한 대에 걸리는 시간은 랙에서 재 본 적이 없다(회사 PC XT 에서 약 6분). 30분까지 기다릴 수 있으니 중간에 끊지 않는다.
- 도는 동안 그 장비에 다른 adb 명령을 보내지 않는다.

### 올린 뒤 확인

```
python xvd_fwswap.py state    <장비>
python xvd_run.py    preflight <장비>
```

- `state` 의 `version` 이 올린 이미지의 `<sha6>_<날짜>X`(VZ 는 `VZ_<sha6>_<날짜>X`)와 같아야 한다.
- setting.ini 의 md5 가 `backup` 때와 같아야 한다(내장·SD 둘 다). 다르면 TC 를 시작하지 않고 두 md5 를 적는다.

### 끝난 뒤 확인

```
python xvd_fwswap.py check <장비>
```

- `RESULT OK` 가 아니면(`RESULT DIFF | …`) 그 줄을 그대로 적는다. setting.ini 가 다르면 설정 원복이 안 된 것이다. 파일 목록만 다르면 검증 도중 누가 설정 폴더에 파일을 만들거나 지운 것이다.
- FW 는 되돌리지 않는다. 장비는 수정 빌드인 채로 남는다.

### 올린 빌드가 부팅하지 못할 때

도구는 전원과 릴레이를 건드리지 않는다. 30분 안에 새 버전이 안 올라오면 `RESULT FAIL …` 로 끝난다. **어느 경우든 다시 올리지 않고 멈춘다.**

| 마지막 줄 | 뜻 | 할 일 |
|---|---|---|
| `RESULT FAIL <예전 버전>` | 장비는 살아 있고 설치만 안 됐다 | 멈춘다. `state` 를 한 번 돌려 버전과 SD 여유를 적는다 |
| `RESULT FAIL adb 없음` | 재부팅 뒤 adb 가 안 붙는다 | 멈춘다. 5분 뒤 `adb devices` 를 한 번 더 보고 결과를 적는다 |

- **ACC 릴레이를 껐다 켜지 않는다.** 랙은 B+ 가 살아 있어서 ACC 를 끊어도 장비가 꺼지지 않는다(Guard 로 갈 뿐이다). 멈춘 장비를 살리는 수단이 못 된다.
- 공통 전원은 내리지 않는다. 내리면 하네스 4대가 같이 꺼진다. 복구는 사용자가 한다.
- `adb kill-server` 를 하지 않는다(하네스가 같은 adb 서버를 쓴다).
- 멈춤 이유에 적을 것: 장비 이름, 올리려던 이미지 파일 이름, 도구의 마지막 줄, `adb devices` 에 그 serial 이 보이는지.
- 장비의 UART 로그는 CoTerm 이 따로 수집하고 있다(#4 = COM13, #5 = COM11). 검증1 은 읽지 않는다. 사용자가 원인을 볼 때 쓴다고만 적는다.

### 실제로 겪은 문제

- 2026-12-29 재배선 중 #4 의 USB 가 두 번 빠졌다. 장비는 켜져 있는데 adb 만 안 붙었고, 커널 로그에 `read descriptors` / `read strings` 가 1초마다 반복됐다. 사람이 USB 를 다시 꽂아 붙였다. FW 를 올리는 도중 같은 일이 생기면 `RESULT FAIL adb 없음` 으로 끝난다.
