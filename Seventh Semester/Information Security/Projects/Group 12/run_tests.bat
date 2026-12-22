@echo off
rem Runs all automated tests and refreshes test_results and project_evidence.json.
setlocal
cd /d "%~dp0"
if exist "%ProgramFiles%\nodejs\node.exe" set "PATH=%ProgramFiles%\nodejs;%PATH%"
if not exist "backend\.venv\Scripts\python.exe" (
  echo Run setup.bat first.
  exit /b 1
)
"backend\.venv\Scripts\python.exe" "tools\run_all_tests.py"
exit /b %errorlevel%
