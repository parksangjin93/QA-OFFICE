<#
  run_until.ps1 - 지정한 시각까지 run_all.py 를 연달아 돌린다.

  사용:
    powershell -ExecutionPolicy Bypass -File .\run_until.ps1                 # 내일 08:00 까지
    powershell -ExecutionPolicy Bypass -File .\run_until.ps1 -Until "2026-11-26 08:00"
    powershell -ExecutionPolicy Bypass -File .\run_until.ps1 -Until "08:00" -RunArgs "--source daemon --only xvm508"

  동작:
    - 한 번 끝나면 바로 다음 실행을 건다. 마감 시각이 지나면 새 실행을 걸지 않는다
      (돌던 실행은 끝까지 간다. 한 번에 약 1시간 30분).
    - 같은 폴더에 STOP_LOOP 파일을 만들면 지금 실행이 끝난 뒤 멈춘다.
    - 5분 안에 끝난 실행이 3번 연속이면 멈춘다 (시작도 못 하고 죽는 상황에서 헛돌지 않게).
    - 진행 기록: automation\loop_logs\loop_<시작시각>.log
#>
param(
    [string]$Until = "",
    [string]$RunArgs = "--source daemon"
)
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

if ($Until -eq "") {
    $deadline = (Get-Date).Date.AddDays(1).AddHours(8)
} else {
    $deadline = [datetime]::Parse($Until)
    if ($deadline -le (Get-Date)) { $deadline = $deadline.AddDays(1) }   # "08:00" 처럼 시각만 주면 다음 날로
}

$logDir = Join-Path $PSScriptRoot "automation\loop_logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir ("loop_{0}.log" -f (Get-Date -Format "yyyyMMdd_HHmmss"))
$stopFile = Join-Path $PSScriptRoot "STOP_LOOP"
if (Test-Path $stopFile) { Remove-Item $stopFile -Confirm:$false }

function Write-Loop([string]$msg) {
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Write-Host $line
    Add-Content -Path $log -Value $line -Encoding utf8
}

# 창의 "빠른 편집 모드" 를 이 실행 동안만 끈다.
# 켜져 있으면 창 안을 마우스로 클릭하는 순간 선택 모드가 되어 화면 출력이 막히고,
# run_all.py 가 결과를 찍다가 멈춰 다음 실행이 걸리지 않는다
# (2026-11-26 18:02 3회차가 끝난 뒤 14시간 멈춤. 창 제목이 "선택 관리자: ..." 였다).
$quickEditOld = $null
try {
    Add-Type -Namespace Harness -Name ConMode -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr GetStdHandle(int n);
[DllImport("kernel32.dll", SetLastError = true)] public static extern bool GetConsoleMode(IntPtr h, out uint mode);
[DllImport("kernel32.dll", SetLastError = true)] public static extern bool SetConsoleMode(IntPtr h, uint mode);
'@ -ErrorAction Stop
    $hIn = [Harness.ConMode]::GetStdHandle(-10)          # 표준 입력
    $mode = [uint32]0
    if ([Harness.ConMode]::GetConsoleMode($hIn, [ref]$mode)) {
        # 0x40 = 빠른 편집, 0x80 = 확장 플래그(이게 있어야 0x40 변경이 먹는다)
        $new = ($mode -band (-bnot 0x40)) -bor 0x80
        if ([Harness.ConMode]::SetConsoleMode($hIn, [uint32]$new)) { $quickEditOld = $mode }
    }
} catch { }
function Restore-QuickEdit {
    if ($null -ne $quickEditOld) { [void][Harness.ConMode]::SetConsoleMode($hIn, [uint32]($quickEditOld -bor 0x80)) }
}

Write-Loop "반복 실행 시작. 마감 $($deadline.ToString('yyyy-MM-dd HH:mm')), 명령: python run_all.py $RunArgs"
if ($null -ne $quickEditOld) { Write-Loop "빠른 편집 모드 끔 (창을 클릭해도 멈추지 않음). 끝나면 되돌림" }
else { Write-Loop "경고: 빠른 편집 모드를 끄지 못함 - 실행 중에는 이 창 안을 클릭하지 말 것" }
$n = 0; $quick = 0
try {
while ((Get-Date) -lt $deadline) {
    if (Test-Path $stopFile) { Write-Loop "STOP_LOOP 파일 발견 - 멈춤"; break }
    $n++
    $t0 = Get-Date
    Write-Loop "[$n] 실행 시작"
    $argList = @("run_all.py") + ($RunArgs -split "\s+" | Where-Object { $_ })
    & python @argList
    $rc = $LASTEXITCODE
    $min = [math]::Round(((Get-Date) - $t0).TotalMinutes, 1)
    Write-Loop "[$n] 실행 끝. rc=$rc, ${min}분"
    if ($min -lt 5) {
        $quick++
        if ($quick -ge 3) { Write-Loop "5분 안에 끝난 실행이 3번 연속 - 멈춤 (장비/설정 확인 필요)"; break }
        Write-Loop "너무 빨리 끝남 ($quick/3) - 5분 뒤 다시 시도"
        Start-Sleep -Seconds 300
    } else {
        $quick = 0
        Start-Sleep -Seconds 30
    }
}
} finally { Restore-QuickEdit }
Write-Loop "반복 실행 종료. 총 $n 회"
