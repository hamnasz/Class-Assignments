@echo off
setlocal
title TUF SecureLab - Launcher
cd /d "%~dp0"
if exist "%ProgramFiles%\nodejs\node.exe" set "PATH=%ProgramFiles%\nodejs;%PATH%"
echo.
echo  TUF SecureLab
echo  -------------
echo.

if not exist "backend\.venv\Scripts\python.exe" goto :setup
if not exist "frontend\node_modules\vite" goto :setup
goto :start

:setup
echo  First start: installing the required packages.
call "%~dp0setup.bat" /nopause
if errorlevel 1 goto :failed

:start
call :check 8000 1
if not errorlevel 1 (
  echo  The Python backend is already running.
) else (
  echo  Starting the Python backend on 127.0.0.1:8000
  start "TUF SecureLab Backend" /min /d "%~dp0backend" cmd /k .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
)
call :check 5173 1
if not errorlevel 1 (
  echo  The interface is already running.
) else (
  echo  Starting the interface on 127.0.0.1:5173
  start "TUF SecureLab Interface" /min /d "%~dp0frontend" cmd /k npm run dev
)

echo  Waiting for both services
call :check 8000 40
if errorlevel 1 (
  echo  The Python backend did not answer. Open the window "TUF SecureLab Backend" to see why.
  goto :failed
)
rem The interface forwards this request to the backend, so this checks both together.
call :check 5173 40
if errorlevel 1 (
  echo  The interface did not answer. Open the window "TUF SecureLab Interface" to see why.
  goto :failed
)

echo.
echo  Ready: http://127.0.0.1:5173
echo  To stop the application, close the two minimised TUF SecureLab windows.
if /i not "%~1"=="/nobrowser" start "" "http://127.0.0.1:5173"
exit /b 0

:failed
echo.
echo  The application could not be started. See Troubleshooting in README.md.
if /i not "%~1"=="/nobrowser" pause
exit /b 1

rem :check PORT ATTEMPTS  - succeeds when TUF SecureLab answers on that port.
:check
powershell -NoProfile -Command "for ($i = 0; $i -lt %2; $i++) { try { if ((Invoke-RestMethod 'http://127.0.0.1:%1/api/health' -TimeoutSec 2).application -eq 'TUF SecureLab') { exit 0 } } catch { }; if ($i -lt %2 - 1) { Start-Sleep -Milliseconds 700 } }; exit 1"
exit /b %errorlevel%
