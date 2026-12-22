@echo off
setlocal
title TUF SecureLab - Setup
cd /d "%~dp0"
echo.
echo  TUF SecureLab - Setup
echo  ---------------------
echo.

rem A terminal opened before Node.js was installed does not know its folder yet.
if exist "%ProgramFiles%\nodejs\node.exe" set "PATH=%ProgramFiles%\nodejs;%PATH%"

echo [1/5] Checking project files
for %%F in ("backend\app\main.py" "backend\requirements.txt" "frontend\package.json" "frontend\package-lock.json" "frontend\src\main.tsx" "sample_data\SYNTHETIC_viewer_demo.pcap") do (
  if not exist %%F (
    echo   Missing file: %%F
    echo   Extract the complete ZIP archive again and restart setup.bat.
    goto :failed
  )
)

echo [2/5] Checking Python 3.11 or newer
set "PYTHON="
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PYTHON=python"
if not defined PYTHON py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PYTHON=py -3"
if not defined PYTHON (
  echo   Python 3.11 or newer was not found.
  echo   Install it from https://www.python.org/downloads/ and tick "Add Python to PATH".
  goto :failed
)
%PYTHON% --version

echo [3/5] Checking Node.js 22.12 or newer
node -e "const [a,b]=process.versions.node.split('.').map(Number); process.exit(a>22||(a===22&&b>=12)?0:1)" >nul 2>&1
if errorlevel 1 (
  echo   Node.js 22.12 or newer was not found.
  echo   Install the LTS version from https://nodejs.org/ and restart setup.bat.
  goto :failed
)
node --version

echo [4/5] Installing backend packages
if not exist "backend\.venv\Scripts\python.exe" %PYTHON% -m venv "backend\.venv"
if errorlevel 1 goto :failed
"backend\.venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r "backend\requirements.txt"
if errorlevel 1 (
  echo   The Python packages could not be installed. Check the internet connection.
  goto :failed
)

echo [5/5] Installing frontend packages. This can take a few minutes.
pushd frontend
call npm ci --no-audit --no-fund
set "NPM_RESULT=%errorlevel%"
popd
if not "%NPM_RESULT%"=="0" (
  echo   The frontend packages could not be installed. Check the internet connection.
  goto :failed
)

echo.
echo  Setup is complete. Double-click run.bat to start the application.
if /i not "%~1"=="/nopause" pause
exit /b 0

:failed
echo.
echo  Setup did not finish. Read the message above.
if /i not "%~1"=="/nopause" pause
exit /b 1
