@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PY=%LOCALAPPDATA%\Python\bin\python.exe"
if not exist "%PY%" set "PY=python"

echo === wiiu_launcher ===
"%PY%" "%~dp0wiiu_launcher.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo Launcher exited with code %RC%.
    pause
)
endlocal
exit /b %RC%
