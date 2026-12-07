@echo off
setlocal

title MHAB-GPT Google Drive Search - close this window to stop
cd /d "%~dp0"
set "DRIVE_PYTHON=%~dp0drive-search\.venv\Scripts\python.exe"

if not exist "%DRIVE_PYTHON%" (
    echo ERROR: Run setup-drive-search.bat first.
    pause
    exit /b 1
)

echo MHAB-GPT Google Drive search is starting in this window.
echo URL: http://127.0.0.1:8091
echo This service accepts only read-only Google Drive authorization.
echo.
echo Press Ctrl+C or close this window to stop the service.
echo.

"%DRIVE_PYTHON%" -m mhab_drive_search serve
set "DRIVE_EXIT_CODE=%ERRORLEVEL%"

if not "%DRIVE_EXIT_CODE%"=="0" (
    echo.
    echo Drive search exited with code %DRIVE_EXIT_CODE%.
    pause
)
exit /b %DRIVE_EXIT_CODE%
