# 랙 하네스를 회사 PC 로 옮기기

- 작성: 랙 PC 세션, 2026-12-11. 랙 PC 의 코드와 설정을 읽어서 쓴 것이다. 회사 PC 에서 돌려 본 것은 없다.
- 비밀번호, 장비 로그인 계정, PDU 주소, PC 의 IP 는 이 폴더에 없다. 값이 필요한 곳은 "어느 파일의 어느 키"로만 적었다.
- 파일 위치는 이 폴더(`rack_export\`) 기준 상대 경로다. 줄 번호는 복사한 시점(12/11) 기준이다.

## 0. 먼저 알아둘 것

1. **`harness\` 는 사본 하네스(`C:\fw674\harness`)이고, 랙의 원본 하네스보다 오래됐다.** 원본에만 들어간 수정이 4개 파일에 있다.

   | 파일 | 사본 | 원본 | 원본에만 있는 수정 |
   |---|---|---|---|
   | `harness\dut.py` | 12/03 | 12/10 | 설정 파일 `cp` 뒤에 다시 읽어 확인(`_check_written`). UART 글자 빠짐으로 `seting.ini` 같은 엉뚱한 파일에 복사돼도 바로 잡고 한 번 다시 한다 |
   | `harness\logsource.py` | 11/23 | 12/09 | 수집기의 `latest.txt` 가 없으면 가장 최근 `*.log` 를 읽는다(보관기간 정리 때 지워져 밤새 "셸 응답 없음" 났던 문제) |
   | `harness\verdict.py` | 12/07 11:05 | 12/07 17:48 | 판정 쪽 수정. 내용은 원본 관리 세션에 확인 필요 |
   | `conftest.py` | 11/27 | 12/09 | 시작할 때 자기 PDU 채널이 꺼져 있으면 켜고 부팅을 기다린다(지난 실행이 ACC 를 끈 채 중단된 경우) |

   UART 송신을 16바이트·10ms 단위로 끊어 보내는 수정(12/10, 장비 수신 overrun 대응)은 수집기 쪽 `continuous\logsource.py` 의 `TX_CHUNK`, `TX_GAP_S` 에 있다. `continuous\` 는 랙의 최신 파일이라 이미 들어 있다.

   원본의 그 4개 파일과 정기 반복 실행 스크립트(`run_until.ps1`)는 `harness_original_newer\` 에 참고용으로 넣었다. **회사 PC 에서 새로 시작한다면 원본 쪽을 쓰는 게 맞다.** 다만 원본과 사본을 섞어 쓴 적은 없어서, 4개를 덮어쓴 조합이 그대로 도는지는 확인하지 않았다.

2. 하네스는 **PDU 를 직접 다루지 않는다.** CoTerm 이라는 별도 프로그램이 PDU(시리얼 Modbus 릴레이)를 열고 있고, 하네스는 CoTerm 이 띄운 로컬 HTTP 엔드포인트에 "채널 N 켜/꺼"만 보낸다(3장). 회사 PC 처럼 릴레이가 둘이면 이 부분을 바꿔 끼워야 한다.

3. **상시 로그 수집기의 입력 포트가 PDU 채널 번호에서 나온다**(`17000 + pdu_channel`). 회사 PC 처럼 릴레이 두 개에 각각 CH1~CH8 이 있으면 번호가 겹친다. 이 부분도 고쳐야 한다(6장).

## 1. 폴더 구성

| 폴더 | 내용 |
|---|---|
| `harness\` | 사본 하네스 코드. 실행 기록(`artifacts\`, `runs.db`), 캐시, 비밀번호 파일은 뺐다 |
| `harness\config\duts.example.yaml` | 장비 정의. 랙 `config\duts.yaml` 에서 `pdu.url`, `defaults.login_user` 값만 비웠다 |
| `harness\config\secrets.example.yaml` | 장비 비밀번호 자리. 값을 비웠다 |
| `harness_original_newer\` | 원본 하네스에서 사본보다 새 파일 4개 + `run_until.ps1` (0장 1번) |
| `spec\spec_v2.xlsx` | 랙 정기 실행용 TC 시트(원본 하네스의 것) |
| `spec\verify\*.xlsx` | 검증1 때 만든 임시 spec (CRX3212-674) |
| `tools\` | 검증1 도구: `fwswap.py`(FW 교체), `x205.py`(fwswap 이 쓰는 콘솔 클래스), `evid.py`(근거 추출), `loglines.py`(줄 번호 기준 로그 읽기), `n_final_check.py`(원복 확인), `stray.py`(엉뚱한 이름으로 생긴 설정 파일 판정), `mkspec.py`(임시 spec 생성), `test_mid_fake.py`(가짜 장비 시험) |
| `continuous\` | 상시 로그 수집기: `continuous_log.py`, 의존 모듈 `logsource.py`·`ports.py`, 수동 입력 `input_console.py`, 로그 보기 `view_log.py`, 랙의 시작 스크립트 `start_continuous.example.ps1` |

빠진 것: XVD-302 하네스(`xvd302-harness`, adb 방식)는 이번 묶음에 없다. 랙의 CoTerm 프로그램과 그 설정(`CoTerm.ini`)도 없다.

## 2. 장비마다 다른 값이 있는 곳

### 하네스와 수집기 공통: `harness\config\duts.yaml` (예시: `duts.example.yaml`)

| 키 | 뜻 | 쓰는 곳 |
|---|---|---|
| `pdu.url` | PDU 제어 엔드포인트(랙은 CoTerm 의 로컬 HTTP). **비워 둠** | `conftest.py` L272~277 |
| `pdu.timeout_s`, `pdu.min_gap_s`, `pdu.verify_timeout_s` | PDU 명령 제한 시간, 명령 사이 최소 간격, 되읽기 여유 | `harness\pdu.py` `PduClient` |
| `defaults.login_user` | 장비 셸 로그인 계정. **비워 둠** | `harness\dut.py` `DutConfig.login_user` |
| `defaults.baudrate` | UART 속도(랙 4대 모두 115200) | `dut.py`, `logsource.py` |
| `defaults.boot_timeout_s`, `shutdown_timeout_s` 등 | 부팅·종료 기다리는 시간 | `dut.py` `DutConfig` |
| `defaults.action_overrides` | `POWER_CYCLE` 을 `SOFT_CYCLE` 로 바꿔 씀(전원 B+ 차단 수단이 없어서) | `dut.py` |
| `duts[].name` | 장비 이름. `run_all.py --only`, 수집기 `--dut` 에 쓰는 이름 | 전체 |
| `duts[].product` | 제품 코드(XVM, TRX, VMC, CRX). spec 의 `PRODUCT` 열과 맞춘다 | `harness\spec.py` |
| `duts[].serial_port` | UART COM 포트 | `ports.py`, `logsource.py` |
| `duts[].port_match` | USB 시리얼 장치의 hwid 조각. 있으면 `serial_port` 보다 먼저 쓴다. `python -m harness.ports` 로 확인 | `ports.py` `resolve` |
| `duts[].log_dir` | 로그 폴더. 하네스 실행 폴더와 수집기 연속 로그가 여기 밑에 생긴다 | `run_all.py`, `conftest.py`, `continuous_log.py` |
| `duts[].pdu_channel` | 그 장비 ACC 를 끊는 PDU 채널 번호 | `dut.py` `acc_cycle`, 수집기 입력 포트 계산 |
| `duts[].pdu_alias` | PDU 채널 별칭과 대조할 글자(부분 일치). 채널은 맞는데 물리 대상이 바뀐 경우를 잡는다 | `pdu.py` `preflight` |
| `duts[].relay_channel` | 예전 값. 지금 전원 제어에는 안 쓴다(`POWER_CYCLE` 경로만 참조, 그 경로는 위 override 로 막혀 있음) | `dut.py` L563~570 |

### 장비 비밀번호

- `harness\config\secrets.yaml` 의 `dut_password` (예시: `secrets.example.yaml`), 또는 환경변수 `DUT_PASSWORD`. 환경변수가 먼저다(`harness\secrets.py`).
- `tools\x205.py` 는 비밀번호 파일 경로를 코드에 박아 두고 읽는다(L39 `SECRETS`). 회사 PC 경로로 바꿔야 한다.

### 검증1 도구에 박힌 값 (`tools\`)

| 파일 | 위치 | 값 |
|---|---|---|
| `fwswap.py` | L22~26 `DUTS` | 장비 이름 → (로그 폴더 이름, 수집기 입력 포트, 이미지 파일 이름 머리) |
| `fwswap.py` | L27 `PC_IP, HTTP_PORT` | 장비가 이미지를 받으러 오는 이 PC 의 IP(**비워 둠**)와 HTTP 포트 |
| `fwswap.py` | L18 | `x205.py` 를 찾는 랙 경로. 같은 폴더에 `x205.py` 가 있으면 그쪽이 쓰인다 |
| `x205.py` | L38~45 | `LOG_BASE`(XVM508 연속 로그 폴더), `SECRETS`, `CTRL_PORT`(17005), `PC_IP`(**비워 둠**), `HTTP_PORT`, `SD`(`/mnt/mmc0`) |
| `x205.py` | L753, L760 | PDU 엔드포인트(로컬 주소), 원본 하네스 경로(`harness.pdu` 를 가져다 씀) |
| `n_final_check.py` | 기본 장비 목록 | `vmc8pro`, `trx3208`, `crx3212` |
| `mkspec.py` | `PROD`, `CAMS` | 제품 코드 `CRX,TRX,VMC`, 랙에서 BSD type 이 들어 있는 채널 3~6 |
| `stray.py`, `test_mid_fake.py` | 시험 함수 | 랙 로그 폴더 경로(시험용이라 회사 PC 에서는 그대로는 안 돈다) |

## 3. PDU

### 랙의 PDU

- **시리얼 릴레이다.** Modbus RTU 8채널 릴레이 한 대가 시리얼 한 줄에 붙어 있다.
- 시리얼 포트와 속도는 CoTerm 설정 파일 `CoTerm.ini` 의 `[PDU]` 구역 `PORT`, `BAUD` 키에 있다. 속도는 9600 이다. 패리티·정지 비트는 그 파일에 키가 없다(CoTerm 기본값, 확인 안 함).
- 채널 별칭은 같은 구역의 `ALIAS1` ~ `ALIAS8` 키다. 하네스의 `pdu_alias` 는 이 값과 대조한다.
- **Modbus 프레임은 CoTerm 안에서 만든다.** 하네스는 Modbus 를 직접 보내지 않는다. CoTerm 의 README 에는 "Modbus RTU 8채널 릴레이(MQTTool 이식)", "8채널 일괄 반복은 FC 0x0F" 까지만 적혀 있고, 채널 하나 켜고 끄는 기능 코드와 슬레이브 주소는 문서에 없다. 회사 PC 릴레이의 명령 형식은 그 릴레이 문서로 확인해야 한다.
- 하네스 → CoTerm: `duts.yaml` 의 `pdu.url` (CoTerm 설정 `[MCP]` 구역 `PORT` 의 로컬 포트, 경로 `/mcp/PDU`)로 HTTP POST, JSON-RPC `tools/call`. 쓰는 도구는 두 개뿐이다.
  - `pdu_set` (인자: 채널, on/off)
  - `power_status` (응답 본문이 JSON. `ch[]` 에 `{n, alias, on}` 8개)
  - 8채널 일괄 제어(`pdu_all`)는 일부러 쓰지 않는다. 다른 시험 장비까지 꺼질 수 있어서다.

### 하네스에서 PDU 를 부르는 코드

| 위치 | 하는 일 |
|---|---|
| `harness\pdu.py` L41 `DEFAULT_ALLOWED_CHANNELS` | 하네스가 건드려도 되는 채널 {5,6,7,8}. 랙의 CH1~4 는 XVD-302 용이라 코드로 막았다 |
| `harness\pdu.py` L68 `_SerialGate` | 같은 PDU 에 보내는 명령 사이에 최소 간격을 두고, 여러 프로세스(장비 4대 동시 실행)가 동시에 보내지 않게 잠근다. 잠금 파일은 임시 폴더의 `crx_harness_pdu.lock`, Windows 전용(`msvcrt`) |
| `harness\pdu.py` L166 `PduClient` | CoTerm 엔드포인트에 JSON-RPC 를 보내는 클래스. `set_channel(ch, on)`(L256), `verify_channel`(L279, 켜고 끈 뒤 되읽기), `channels()`(L240), `preflight(mapping, aliases)`(L307, 시작 전 채널·별칭 대조) |
| `harness\pdu.py` L416 `PduRelay` | 장비 코드가 실제로 쓰는 얇은 껍데기. `set(channel, on)`, `preflight(...)` 두 개만 있다 |
| `conftest.py` L269~290 | 장비마다 `PduRelay(PduClient(url, ...))` 를 만들고 `preflight` 로 채널·별칭을 확인한 뒤 `UartDut(..., relay=relay)` 에 넘긴다 |
| `harness\dut.py` L572~ `acc_cycle` | `self.relay.set(pdu_channel, False)` → 종료 확인 → `self.relay.set(pdu_channel, True)` → 부팅 확인 (L598, L672, L701) |
| `harness\dut.py` L1215 `RelayController` | 예전에 만든 빈 껍데기. 쓰지 않는다 |

### 회사 PC 에서 바꿔 끼울 곳

- **가장 작게 바꾸는 방법**: `PduRelay` 와 같은 모양(`set(channel, on)`, `preflight(mapping, aliases)`)의 클래스를 새로 만들고, `conftest.py` L273 에서 그걸 만들도록 바꾼다. `dut.py` 는 `relay.set` 만 부르므로 손댈 필요가 없다.
- 릴레이가 둘이면 채널 번호 하나로는 장비를 구분할 수 없다. 예: `duts.yaml` 에 `pdu_relay`(COM11 쪽 / COM40 쪽)를 새 키로 넣고, 새 클래스가 그 키로 어느 릴레이에 보낼지 고른다. 그러면 `DutConfig`(`dut.py` L170 부근)에 키를 하나 더하고, `conftest.py` 에서 넘겨야 한다.
- `DEFAULT_ALLOWED_CHANNELS` 는 회사 PC 배선에 맞게 다시 정해야 한다. 릴레이가 둘이면 "(릴레이, 채널)" 단위로 막는 게 맞다.
- 시리얼 릴레이를 하네스가 직접 열면, 장비 4대가 동시에 돌 때 여러 프로세스가 같은 COM 포트를 열려고 다툰다. 랙에서는 CoTerm 하나가 포트를 쥐고 있어서 이 문제가 없었다. 직접 열 거라면 `_SerialGate` 같은 프로세스 간 잠금을 꼭 둬야 한다.
- `tools\x205.py` L753~761 도 `harness.pdu.PduClient` 를 직접 쓴다(XVM508 U-Boot 방식 FW 교체에서만).

## 4. 상시 로그 수집기

### 왜 필요한가

- 장비 UART 포트는 한 프로그램만 열 수 있다. 수집기가 장비마다 포트를 하나씩 계속 쥐고 앉아서 로그를 파일로 쌓고, 하네스와 FW 교체 도구는 그 파일을 읽고 수집기의 입력 소켓으로 명령을 보낸다.
- 그래서 하네스를 `--source daemon` 으로 돌리면 정기 실행·검증·사람이 보는 로그가 한 줄기로 남고, 하네스가 재부팅 사이에 로그를 놓치지 않는다.
- `fwswap.py`·`x205.py` 는 수집기의 입력 소켓만 쓴다. **수집기가 안 떠 있으면 FW 교체가 안 된다.**
- 하네스를 `--source direct`(기본값)로 돌리면 하네스가 포트를 직접 연다. 이때는 수집기를 꺼야 한다(포트 충돌).

### 띄우는 법

```
cd continuous
python -u continuous_log.py --dut <duts.yaml 의 name> --dut-config ..\harness\config\duts.yaml
```

- 장비마다 하나씩 띄운다. 랙은 4개가 늘 떠 있다.
- `--dut-config` 를 안 주면 랙 폴더 구조 기준 경로(`..\crx-harness\config\duts.yaml`, `continuous_log.py` L36)를 찾는다. 이 묶음에서는 위처럼 줘야 한다.
- 로그 위치: `<log_dir>\continuous\<시작한 날짜>\uart.log` (크기가 차면 `uart.001.log` …).
- 입력 소켓: `127.0.0.1:<17000 + pdu_channel>` (`continuous_log.py` L81). 같은 계산이 `harness\logsource.py` L416(`DaemonLogSource`), `continuous\input_console.py` L27, `tools\fwswap.py` `DUTS`, `tools\x205.py` `CTRL_PORT` 에도 있다. **회사 PC 에서 릴레이가 둘이라 채널 번호가 겹치면 이 다섯 곳을 같이 바꿔야 한다.** `duts.yaml` 에 `control_port` 키를 따로 두고 모두 그 값을 읽게 하는 게 낫다.
- 랙은 로그온할 때 예약 작업이 `start_continuous.example.ps1` 과 같은 스크립트를 돌려서 CoTerm, 수집기 4개, 로그 웹 보기를 띄운다. 이 스크립트에는 랙의 파이썬 경로와 CoTerm 실행 파일 경로가 박혀 있다(예시로만 쓴다).
- `continuous_log.py` L44~66 은 FOTA 구간을 자동으로 따로 저장하는 기능이다. 제품 이름 → 버전 접두어(XVM508 `VG3`, TRX3208 `TR3`, VMC8PRO `VMC3`, CRX3212 `CG3`) 표와 저장 위치(fs2 FOTA 폴더, 안 되면 랙 바탕화면 log)가 박혀 있다.

## 5. 파이썬과 패키지

- 랙: Python 3.13.14 (Windows 10). 문법상 3.10 이상이 필요하다(`str | None` 같은 표기).
- 하네스(`harness\requirements.txt`): `pytest`, `pyserial`, `openpyxl`, `PyYAML`, `fastapi`, `uvicorn`.
  랙에 깔린 버전: pytest 9.1.1, pyserial 3.5, openpyxl 3.1.5, PyYAML 6.0.3, fastapi 0.141.1, uvicorn 0.52.4.
- 수집기(`continuous\requirements.txt`): `pyserial`, `PyYAML`, `fastapi`, `uvicorn`, `websockets`. 수집기 자체는 `pyserial`, `PyYAML` 만 쓰고, 나머지는 웹 보기용이다.
- `tools\` 는 표준 라이브러리 + `PyYAML`(stray 시험), `openpyxl`(mkspec).
- Windows 전용 부분: `harness\pdu.py` 의 `msvcrt` 잠금, PowerShell 스크립트.

## 6. 랙에서만 맞는 가정이 박힌 곳

| 가정 | 위치 |
|---|---|
| 하네스가 건드리는 PDU 채널은 5~8 | `harness\pdu.py` L41 |
| PDU 는 CoTerm 이 쥐고 있고 하네스는 로컬 HTTP 로 부른다 | `harness\pdu.py` 전체, `duts.yaml` `pdu.url`, `conftest.py` L272 |
| 수집기 입력 포트 = 17000 + PDU 채널(채널 번호가 장비마다 유일) | `continuous_log.py` L81, `harness\logsource.py` L416, `continuous\input_console.py` L27, `tools\fwswap.py` `DUTS`, `tools\x205.py` L40 |
| 로그 폴더가 랙 바탕화면 `log\<제품 대문자>` | `duts.yaml` `log_dir`, `tools\fwswap.py` L36, `tools\x205.py` L38, `continuous_log.py` L66 |
| 수집기는 하네스 폴더 옆(`..\crx-harness`)에 있다 | `continuous_log.py` L36, `input_console.py` L26, `view_log.py` L24 |
| FW 교체 도구가 하네스·xvm205 폴더의 랙 경로를 찾는다 | `tools\fwswap.py` L18, `tools\x205.py` L39, L760 |
| 장비 4대, 이름 `xvm508`·`trx3208`·`vmc8pro`·`crx3212` | `duts.yaml`, `tools\fwswap.py` `DUTS`, `tools\n_final_check.py`, `continuous_log.py` L54~57 |
| 장비 SD 경로 `/mnt/mmc0`, 설정 파일 `/mnt/user0/config/setting.ini` | `tools\fwswap.py` L28~29, `tools\x205.py` L45, `harness\dut.py` `DutConfig.setting_path`, `tools\stray.py` |
| BSD type 이 CAM3~6 에만 들어 있다 | `tools\mkspec.py` `CAMS` |
| 전원(B+) 차단 수단이 없어서 `POWER_CYCLE` 을 `SOFT_CYCLE` 로 돌린다 | `duts.yaml` `defaults.action_overrides` |
| CP2108(4포트 USB 시리얼) 하나에 4대가 붙어 있다 | `duts.yaml` `port_match` 의 `SER=…`, `x.0`~`x.3` |
| 랙 TC 시트의 제품 코드는 `XVM`, `TRX`, `VMC`, `CRX` | `spec\spec_v2.xlsx` `PRODUCT` 열, `duts.yaml` `product` |

## 7. 랙의 지금 장비·PDU 대응표 (2026-12-11)

PDU 는 Modbus 릴레이 한 대(CH1~CH8)다.

| PDU 채널 | 별칭 | 끊는 선 | 장비 | 장비 UART | 수집기 입력 포트 |
|---|---|---|---|---|---|
| CH1 | XVD302 ACC | ACC | XVD-302 #1, #2, #4 (3대 묶음) | adb (UART 는 #4 만 COM13) | - |
| CH2 | XVD302 VCC | 전원 | XVD-302 #1, #2, #4 | | - |
| CH3 | XVD302 ACC | ACC | XVD-302 #5, #8, #9 (3대 묶음) | adb (UART 는 #5 COM11, #9 COM12) | - |
| CH4 | XVD302 VCC | 전원 | XVD-302 #5, #8, #9 | | - |
| CH5 | XVM508 ACC | ACC | xvm508 | COM40 | 17005 |
| CH6 | TRX3208 ACC | ACC | trx3208 | COM42 | 17006 |
| CH7 | VMC8PRO ACC | ACC | vmc8pro | COM39 | 17007 |
| CH8 | CRX3212 ACC | ACC | crx3212 | COM41 | 17008 |

- XVD-302 6대의 시리얼 끝 4자리: #1 1389, #2 3567, #4 1280, #5 0506, #8 1868, #9 4540.
- crx-harness 가 다루는 건 CH5~CH8 의 4대뿐이다. CH1~CH4 는 `xvd302-harness`(이 묶음에 없음)가 다룬다.
- 랙 4대의 BSD 카메라 type: vmc8pro·trx3208 은 CAM3 FRONT, CAM4 LEFT, CAM5 RIGHT, CAM6 REAR / crx3212 는 CAM3 FRONT, CAM4 DOOR1, CAM5 FRONT, CAM6 FRONT. 나머지 채널은 OFF.
- 랙은 전원(B+) 차단 릴레이가 CRX 계열 4대에는 없다. ACC 만 끊는다.

## 8. 검증1 도구를 쓸 때 (참고)

검증1 을 랙에서 어떻게 돌렸는지는 검토함 `tools\rack_harness_method.md`, `tools\rack_fw_method.md` 에 있다. 그 두 파일은 랙 경로(`C:\fw674`)와 랙 장비 기준이라, 회사 PC 용으로 다시 써야 한다.
