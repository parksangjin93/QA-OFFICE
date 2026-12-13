# 회사 PC 하네스로 검증1 TC 를 돌리는 방법

- 작성: 회사 PC 세션, 2026-12-11. 랙 하네스(rack_export)를 가져와 CoTerm 을 거치게 바꾼 것이다.
- 대상 장비: crx3212, trx3208, vmc8pro. (xvm508 은 FW 교체 방법이 없어 아직 대상이 아니다.)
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
| 실행 폴더(로그) | `C:\qa-bench\log\<CRX3212, TRX3208, VMC8PRO>\<실행 시각>\` (uart.log, events.jsonl, summary.txt) |
| spec 파일을 둘 곳 | `C:\qa-bench\spec\` |

## 2. 장비 콘솔과 전원

- 장비 콘솔과 PDU 릴레이는 CoTerm 이 쥐고 있다. 하네스는 `--source coterm` 으로 CoTerm 의 로컬 HTTP(8768) 를 거친다. 포트를 직접 열지 않는다.
- CoTerm(CRX 쪽, `C:\Users\psj\Desktop\CoTerm_crx`) 이 떠 있고 콘솔 COM3(trx3208)·COM4(vmc8pro)·COM6(crx3212) 과 전원 탭(COM40)이 열려 있어야 한다. 아니면 하네스가 그 장비를 건너뛴다(skip). skip 이 나오면 멈춘다.
- 사람도 같은 CoTerm 창을 쓴다. 하네스가 보낸 명령은 창에 `[TX:mcp]` 로 표시된다.
- ACC 채널: crx3212 = CH2, trx3208 = CH4, vmc8pro = CH4(둘이 같이 씀. 한쪽 ACC 사이클이 다른 쪽도 재부팅시킨다). 하네스는 그 장비의 ACC 채널 하나만 건드릴 수 있게 막혀 있다.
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

- 스텝 함수: `S("KEY=VAL")` 설정(없으면 추가), `A("HARD_REBOOT")` 셸 재부팅, `A("ACC_CYCLE")` ACC 끊었다 넣기, `C(번호, "문자열", 초)` 로그 기다리기, `N(번호, "문자열")` 나오면 안 되는 문자열, `SC(번호, "셸 명령", "기대 정규식")` 셸 명령 출력 남기기(ordered="Y" 에서만).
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
