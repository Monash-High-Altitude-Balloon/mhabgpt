@echo off
setlocal

cd /d "%~dp0"
set "DRIVE_PYTHON=%~dp0drive-search\.venv\Scripts\python.exe"

if not exist "%DRIVE_PYTHON%" (
    echo ERROR: Run setup-drive-search.bat first.
    pause
    exit /b 1
)

"%DRIVE_PYTHON%" -m mhab_drive_search authorize
if errorlevel 1 (
    echo.
    echo Google Drive authorization failed. Review the message above.
    pause
    exit /b 1
)

echo.
"%DRIVE_PYTHON%" -m mhab_drive_search verify
if errorlevel 1 (
    echo.
    echo Authorization succeeded, but the configured Drive folder could not be verified.
    pause
    exit /b 1
)

pause

