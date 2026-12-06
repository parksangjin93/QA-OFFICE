@echo off
rem QA status collector. Restarts itself if it stops (for example when fs2 is not reachable yet after logon).
rem Close this window to stop it.
title QA status collector
cd /d "%~dp0"
:loop
python "%~dp0status_collector.py" --pc company
echo [%date% %time%] collector stopped. retry in 20 seconds. Close this window to stop.
timeout /t 20 /nobreak >nul
goto loop
