@echo off
rem QA review server. Restarts itself if it stops (for example when fs2 is not reachable yet after logon).
rem Close this window to stop it.
title QA review server (8790)
cd /d "%~dp0"
:loop
python "%~dp0review_server.py"
echo [%date% %time%] server stopped. retry in 20 seconds. Close this window to stop.
timeout /t 20 /nobreak >nul
goto loop
