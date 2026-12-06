@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo Python environment was not found at:
    echo %PYTHON%
    echo.
    echo Please make sure the .venv folder is inside this project folder.
    pause
    exit /b 1
)

start "Temperature Records Console Server" "%PYTHON%" "%~dp0app.py"
timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:5000/"

endlocal
