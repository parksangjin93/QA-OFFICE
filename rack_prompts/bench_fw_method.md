# 회사 PC 펌웨어 올리기·내리기 방법

- 작성: 회사 PC 세션, 2026-12-11. 검증1 은 회사 PC 장비로 한다(랙은 하네스만).
- 여기 적힌 방법 말고 다른 방법(FOTA, U-Boot, USB, 수동 SD 복사 등)은 쓰지 않는다.
- 장비 구성이나 평소 버전이 바뀌면 이 파일을 다시 써야 한다.

## 대상 장비

| 장비(이름) | 제품 | 2026-12-11 버전 | 비상용 원복 이미지 (회사 PC 로컬) | 원복 이미지 md5 | ACC |
|---|---|---|---|---|---|
| crx3212 | CRX3212 | 1.3.0.RC10 | `C:\qa-bench\fw_restore\CRX3212_1.3.0.RC10.img` | a53903ee0abc8601c2db1c6c8e3c3886 | COM40 CH2 (혼자) |
| trx3208 | TRX3208 | 1.3.0.RC7 | `C:\qa-bench\fw_restore\TRX3208_1.3.0.RC7.img` | cfb2e8a877918417e7846078eb733785 | COM40 CH4 (VMC8PRO 와 같이) |
| vmc8pro | VMC8PRO | X697.1 | `C:\qa-bench\fw_restore\VMC8PRO_1.3.0.RC11.img` | d8ef2eba40a4bd4dba3ee06804cb40f8 | COM40 CH4 (TRX3208 과 같이) |

- xvm508 은 FW 교체 방법이 아직 없다. xvm508 검증1 은 FW 를 올리지 않고 멈춘다.
- xvd302_xt (XVD-302 XT, adb 0013605, 콘솔 COM24) 는 아래 "XVD-302 (adb)" 방법으로 올린다. 2026-12-11 에 8d5a65_261208 → 85033d_261211 로 한 번 성공했다(약 6분).
- vmc8pro 도 검증1 장비다(2026-12-14 추가). 콘솔 COM4, 회사망 eth0 연결됨. FW 교체를 회사 PC 에서 해 본 적은 아직 없다(방식은 crx3212·trx3208 과 같다).
- trx3208 과 vmc8pro 는 ACC(CH4)를 같이 쓴다. 한쪽을 ACC 로 재부팅하면 다른 쪽도 같이 재부팅된다. 대상 장비가 아닌 쪽은 따로 건드리지 않는다.
- 원복 이미지는 fs2 의 정식 RC 폴더에서 복사해 둔 것이다(2026-12-11, md5 대조함).

## 방식

SD 카드의 `program` 폴더에 이미지를 넣고 재부팅하면 장비가 스스로 설치한다. 올릴 때와 내릴 때 방법이 같다(랙과 같은 방식).
장비는 회사망(eth0)으로 회사 PC 의 HTTP(8797) 에서 이미지를 받는다. 장비 콘솔은 CoTerm 을 거친다.

## 도구

`C:\qa-bench\tools\bench_fwswap.py` 하나로 한다. 작업 폴더는 `C:\qa-bench\tools`.

```
cd C:\qa-bench\tools
$env:PYTHONIOENCODING='utf-8'
..\.venv\Scripts\python -u bench_fwswap.py state   <장비>                 # 읽기만
..\.venv\Scripts\python -u bench_fwswap.py backup  <장비>                 # 올리기 전에 한 번
..\.venv\Scripts\python -u bench_fwswap.py install <장비> <이미지 전체 경로>
..\.venv\Scripts\python -u bench_fwswap.py check   <장비>                 # backup 때와 비교(버전 빼고)
```

- 이미지 경로는 로컬 경로만 쓴다. 커밋 빌드는 검토함 복사본의 `fw\<일감 번호>\` 에 있고, 원복 이미지는 위 표의 경로다. `\\fs2\...` 경로는 쓰지 않는다.
- 이미지 파일 이름은 제품 이름으로 시작해야 한다(`CRX3212_`, `TRX3208_`, `VMC8PRO_`). 다르면 도구가 거부한다.
- 한 번에 한 대만 한다.

## 순서

1. `state <장비>` 로 지금 버전을 본다. 버전은 무엇이든 된다(사용자가 직접 시험하면서 바꿔 둘 수 있다). 기록만 한다.
2. (회사 PC 는 끝나고 되돌리지 않는다. 원복 이미지는 커밋 빌드가 부팅하지 못할 때 장비를 살리는 비상용이다.)
3. `backup <장비>` — 버전, setting.ini md5·줄 수, 설정 폴더 목록이 `C:\qa-bench\tools\backup\<장비>_state.json` 에 남는다. 이 값이 원복 확인의 기준이다.
4. `install <장비> <커밋 빌드 이미지>` — 출력 마지막에 `RESULT OK <버전>` 이 나와야 한다. 받은 파일 md5 가 다르면 설치하지 않고 끝난다(장비는 그대로).
5. 설치 뒤 버전이 커밋 빌드 버전(예: X705.1)인지 본다. 아니면 멈춘다(장비가 부팅했으면 그대로 둔다).
6. (시험)
7. **펌웨어는 되돌리지 않는다.** 사용자가 이어서 같은 커밋 빌드로 직접 시험한다(2026-12-11 사용자 결정).
8. `check <장비>` → `RESULT OK` 여야 한다(설정만 본다). `DIFF` 면 무엇이 다른지 summary 에 그대로 적는다(파일은 지우지 않는다).
9. 커밋 빌드로 올린 뒤 장비가 부팅하지 못하면, 위 표의 비상용 원복 이미지로 한 번만 `install` 해서 장비를 살린다.

## 시간

- 받기 + 설치 + 재부팅: 장비 한 대에 약 6~15분(랙 기준). 회사 PC 에서 아직 재지 않았다.

## XVD-302 (adb)

- 2026-12-11 실측: 전송 772MB 94초(8.2MB/s), md5 일치, adb reboot 뒤 약 4분 만에 새 버전으로 부팅. 설치 중 장비가 program 폴더를 비운다. 설정(NAND setting.ini md5, 설정 폴더 목록)은 그대로였다.
- 2026-12-11 사용자 안내 방식: `adb push XVD-302_<버전>.img /mnt/mmc0/program/` 후 `adb reboot`. SD 는 `/mnt/mmc0`, `program` 폴더가 있다.
- 이미지가 580~810MB 라 전송이 끊기면 반쪽 파일이 남을 수 있다. 그래서 도구는 SD 의 임시 이름으로 넣고, md5 를 PC 이미지와 대조한 뒤에만 `program` 폴더로 옮기고 재부팅한다. md5 가 다르면 지우고 설치하지 않는다(장비는 그대로).
- SD 여유가 이미지 크기 + 100MB 보다 작으면 설치하지 않는다(2026-12-11 여유 약 1.2GB).
- 이미지: 커밋 빌드는 검토함 복사본 `fw\<일감 번호>\` 의 `XVD-302_<sha6>_<날짜>.img`. xvd302_xt 에는 끝에 X 가 **없는** 이미지를 쓴다(장비 버전이 `8d5a65_261208` 처럼 X 없음). X 이미지는 XVD-302X 용이다.
- 설치 확인: 재부팅 뒤 `cat /version` 이 `VERSION=<sha6>_<날짜>` 로 바뀌고 1분 뒤에도 같으면 끝난 것으로 본다(최대 30분).
- 명령:
  ```
  cd C:\qa-bench\tools
  ..\.venv\Scripts\python -u bench_fwswap.py state   xvd302_xt
  ..\.venv\Scripts\python -u bench_fwswap.py backup  xvd302_xt
  ..\.venv\Scripts\python -u bench_fwswap.py install xvd302_xt <이미지 전체 경로>
  ..\.venv\Scripts\python -u bench_fwswap.py check   xvd302_xt
  ```
- 전원: XVD-302 ACC 는 COM11 릴레이 CH1 (사용자 확인 2026-12-11). CoTerm(XVD 쪽, 8767) 전원 탭의 CH1 별칭은 아직 "OBD PRO" 로 돼 있다. FW 교체는 adb reboot 를 써서 릴레이를 건드리지 않는다.
- 끝나도 되돌리지 않는다(회사 PC 공통).
