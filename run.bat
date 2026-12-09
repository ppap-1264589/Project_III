@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.10 or newer, then run this file again.
  exit /b 1
)

set "VENV_PYTHON=backend\.venv\Scripts\python.exe"
set "REQ_HASH_FILE=backend\.venv\.requirements.sha256"

if not exist "%VENV_PYTHON%" (
  echo Creating this project's local Python environment...
  python -m venv backend\.venv
  if errorlevel 1 exit /b 1
)

"%VENV_PYTHON%" -c "import hashlib, pathlib, sys; h = hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(); p = pathlib.Path(r'%REQ_HASH_FILE%'); sys.exit(0 if p.is_file() and p.read_text(encoding='utf-8').strip() == h else 1)"
if errorlevel 1 (
  echo Installing backend dependencies...
  call "%VENV_PYTHON%" -m pip install -r requirements.txt
  if errorlevel 1 exit /b 1
  "%VENV_PYTHON%" -c "import hashlib, pathlib; pathlib.Path(r'%REQ_HASH_FILE%').write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(), encoding='utf-8')"
  if errorlevel 1 exit /b 1
)

echo Starting the server...
call "%VENV_PYTHON%" run_server.py %*
