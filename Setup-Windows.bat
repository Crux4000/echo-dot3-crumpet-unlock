@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py -3 crumpet-setup.py %*) || (python crumpet-setup.py %*)
pause
