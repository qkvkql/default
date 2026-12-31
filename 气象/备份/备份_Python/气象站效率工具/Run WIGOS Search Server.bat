@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo Starting WIGOS Search local server...
python "%~dp0wigos_server.py"
set "exitCode=%ERRORLEVEL%"

if not "%exitCode%"=="0" (
    echo.
    echo Server exited with an error. Check the messages above.
    pause
)
exit /b %exitCode%
