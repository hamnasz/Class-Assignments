@echo off
title Secure University Information Environment
cd /d "%~dp0"

where python >nul 2>nul
if %errorlevel%==0 (
    python app.py
    goto :end
)

where py >nul 2>nul
if %errorlevel%==0 (
    py app.py
    goto :end
)

echo.
echo [ERROR] Python 3 was not found on this computer.
echo Please install Python 3.8+ from https://www.python.org/
echo and check "Add python.exe to PATH".
echo.
pause

:end
