@echo off
setlocal

title MHAB-SEARCH - close this window to stop the server
cd /d "%~dp0"

set "OPEN_WEBUI_VERSION=0.11.4"
set "OPEN_WEBUI_HOST=127.0.0.1"
set "OPEN_WEBUI_PORT=8080"
set "WEBUI_NAME=MHAB-SEARCH"
set "VENV_DIR=%~dp0backend\releases\%OPEN_WEBUI_VERSION%\.venv"
set "DATA_DIR=%~dp0backend\shared\data"
set "DRIVE_PYTHON=%~dp0drive-search\.venv\Scripts\python.exe"
set "ENABLE_VALVE_ENCRYPTION=true"
set "DRIVE_STARTED_BY_LAUNCHER=0"

rem Keep uv's downloads, Python runtime, and application caches in this project.
set "UV_CACHE_DIR=%~dp0backend\runtime\uv-cache"
set "UV_PYTHON_INSTALL_DIR=%~dp0backend\runtime\python"
set "HF_HOME=%~dp0backend\shared\cache\huggingface"
set "HF_HUB_CACHE=%~dp0backend\shared\cache\huggingface\hub"
set "SENTENCE_TRANSFORMERS_HOME=%~dp0backend\shared\cache\sentence-transformers"
set "TORCH_HOME=%~dp0backend\shared\cache\torch"
set "TIKTOKEN_CACHE_DIR=%~dp0backend\shared\cache\tiktoken"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
set "UVICORN_WORKERS=1"
set "CORS_ALLOW_ORIGIN=http://127.0.0.1:8080;http://localhost:8080"

if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"
if not exist "%HF_HOME%" mkdir "%HF_HOME%"

if exist "%VENV_DIR%\Scripts\python.exe" if exist "%VENV_DIR%\Scripts\open-webui.exe" goto :runtime_ready

where uv >nul 2>nul
if errorlevel 1 (
    echo ERROR: uv is required for the first installation but is not on PATH.
    echo Install uv from https://docs.astral.sh/uv/ and run this script again.
    echo.
    pause
    exit /b 1
)

if not exist "%VENV_DIR%\Scripts\python.exe" (
    echo Creating the project-local Python 3.11 environment...
    uv venv --python 3.11 --managed-python "%VENV_DIR%"
    if errorlevel 1 goto :install_failed
)

if not exist "%VENV_DIR%\Scripts\open-webui.exe" (
    echo Installing Open WebUI %OPEN_WEBUI_VERSION% into the release directory...
    uv pip install --python "%VENV_DIR%\Scripts\python.exe" "open-webui==%OPEN_WEBUI_VERSION%"
    if errorlevel 1 goto :install_failed
)

:runtime_ready
"%VENV_DIR%\Scripts\python.exe" "%~dp0customizations\apply_branding.py" "%VENV_DIR%"
if errorlevel 1 goto :branding_failed

if not exist "%DRIVE_PYTHON%" goto :drive_setup_missing

echo Configuring the mandatory read-only Google Drive grounding filter...
"%VENV_DIR%\Scripts\python.exe" "%~dp0customizations\configure_drive_grounding.py"
if errorlevel 1 goto :drive_configuration_failed

powershell.exe -NoProfile -Command "if (Get-NetTCPConnection -State Listen -LocalPort 8091 -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if errorlevel 1 (
    echo Starting the read-only Google Drive search service in this window...
    start "" /b "%DRIVE_PYTHON%" -m mhab_drive_search serve
    set "DRIVE_STARTED_BY_LAUNCHER=1"
    call :wait_for_drive
    if errorlevel 1 goto :drive_start_failed
)

echo MHAB-SEARCH is starting in this window.
echo.
echo Release: %OPEN_WEBUI_VERSION%
echo URL:  http://%OPEN_WEBUI_HOST%:%OPEN_WEBUI_PORT%
echo Data: %DATA_DIR%
echo Drive: live read-only search at http://127.0.0.1:8091
echo.
echo Press Ctrl+C or close this window to stop the server.
echo.

rem Run in the foreground: this console owns the server process.
cd /d "%DATA_DIR%"
"%VENV_DIR%\Scripts\open-webui.exe" serve --host %OPEN_WEBUI_HOST% --port %OPEN_WEBUI_PORT%

set "OPEN_WEBUI_EXIT_CODE=%ERRORLEVEL%"
if "%DRIVE_STARTED_BY_LAUNCHER%"=="1" call :stop_drive
if not "%OPEN_WEBUI_EXIT_CODE%"=="0" (
    echo.
    echo Open WebUI exited with code %OPEN_WEBUI_EXIT_CODE%.
    pause
)

exit /b %OPEN_WEBUI_EXIT_CODE%

:wait_for_drive
for /l %%I in (1,1,30) do (
    powershell.exe -NoProfile -Command "try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8091/health' -TimeoutSec 2; if ($health.status) { exit 0 } } catch {}; exit 1"
    if not errorlevel 1 exit /b 0
    timeout /t 1 /nobreak >nul
)
exit /b 1

:stop_drive
powershell.exe -NoProfile -Command "$listener = Get-NetTCPConnection -State Listen -LocalPort 8091 -ErrorAction SilentlyContinue | Select-Object -First 1; if ($listener) { $process = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $listener.OwningProcess); if ($process.CommandLine -like '*mhabgpt*python.exe*-m mhab_drive_search serve*') { Stop-Process -Id $listener.OwningProcess -Force } }"
exit /b 0

:branding_failed
echo.
echo The MHAB-GPT branding patch could not be applied to this release.
pause
exit /b 1

:drive_setup_missing
echo.
echo The Google Drive search environment is missing.
echo Run setup-drive-search.bat, then try again.
pause
exit /b 1

:drive_configuration_failed
echo.
echo The mandatory Google Drive grounding filter could not be configured.
echo Review the message above. Open WebUI was not started without grounding.
pause
exit /b 1

:drive_start_failed
if "%DRIVE_STARTED_BY_LAUNCHER%"=="1" call :stop_drive
echo.
echo The Google Drive search service did not become ready to accept requests.
pause
exit /b 1

:install_failed
echo.
echo Open WebUI installation failed. Review the messages above, then try again.
pause
exit /b 1
