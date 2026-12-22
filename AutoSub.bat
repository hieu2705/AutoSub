@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "PY=runtime\pythonw.exe"
if not exist "%PY%" set "PY=runtime\Scripts\pythonw.exe"
if not exist "%PY%" goto :missing
start "" "%PY%" -X utf8 "app\portable_boot.py"
exit /b 0
:missing
echo Vui long chay Cai_dat.bat truoc hoac giai nen day du ban portable.
pause
exit /b 1
