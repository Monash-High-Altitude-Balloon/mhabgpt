@echo off
setlocal

cd /d "%~dp0"
set "DRIVE_VENV=%~dp0drive-search\.venv"
set "UV_CACHE_DIR=%~dp0backend\runtime\uv-cache"
set "UV_PYTHON_INSTALL_DIR=%~dp0backend\runtime\python"

where uv >nul 2>nul
if errorlevel 1 (
    echo ERROR: uv is required to install the Drive search service but is not on PATH.
    echo Install uv from https://docs.astral.sh/uv/ and run this script again.
    pause
    exit /b 1
)

if not exist "%DRIVE_VENV%\Scripts\python.exe" (
    echo Creating the small Drive search environment...
    uv venv --python 3.11 --managed-python "%DRIVE_VENV%"
    if errorlevel 1 goto :failed
)

echo Installing the Drive search service and its test dependencies...
uv pip install --python "%DRIVE_VENV%\Scripts\python.exe" -e "%~dp0drive-search[test]"
if errorlevel 1 goto :failed

echo.
echo Drive search installation is ready.
if exist "%~dp0backend\shared\secrets\drive-search\config.env" (
    echo Private configuration already exists.
) else (
    echo Next: "%DRIVE_VENV%\Scripts\python.exe" -m mhab_drive_search init-config
)
exit /b 0

:failed
echo.
echo Drive search installation failed. Review the messages above.
pause
exit /b 1
