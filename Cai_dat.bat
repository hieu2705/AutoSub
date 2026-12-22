@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PIP_DISABLE_PIP_VERSION_CHECK=1
set "PY=runtime\Scripts\python.exe"
if exist "runtime\python.exe" (
    echo Da co ban portable. Mo AutoSub.bat de su dung.
    pause
    exit /b 0
)
echo Can Python 3.12 x64, Internet va khoang 15 GB trong.
if not exist "%PY%" py -3.12 -m venv runtime
if not exist "%PY%" goto :fail
"%PY%" -c "import sys; assert sys.version_info[:2] == (3,12) and sys.maxsize > 2**32" || goto :fail
set "TORCH=cpu"
nvidia-smi -L >nul 2>&1 && set "TORCH=cu128"
echo PyTorch %TORCH%
"%PY%" -m pip install --only-binary=:all: torch==2.11.0 --index-url https://download.pytorch.org/whl/%TORCH% || goto :fail
"%PY%" -m pip install --only-binary=:all: -r requirements.txt || goto :fail
"%PY%" -X utf8 setup_assets.py || goto :fail
"%PY%" -X utf8 app\portable_boot.py --check --report data\diagnostic.json || goto :fail
echo Da cai xong. Mo AutoSub.bat de bat dau.
pause
exit /b 0
:fail
echo Cai dat chua xong. Kiem tra Python 3.12 x64, dung luong va ket noi mang roi thu lai.
pause
exit /b 1
