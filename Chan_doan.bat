@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
chcp 65001 >nul
set "PY=runtime\python.exe"
if not exist "%PY%" set "PY=runtime\Scripts\python.exe"
"%PY%" -X utf8 "app\portable_boot.py" --check --report "data\diagnostic.json"
if not "%AUTOSUB_NO_PAUSE%"=="1" pause
