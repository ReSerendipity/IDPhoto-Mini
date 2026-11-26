@echo off
REM ============================================================================
REM  idphoto.cmd - CLI launcher for the IDPhoto-Mini desktop installer
REM ============================================================================
REM  Installed to <InstallDir>\idphoto.cmd by setup.nsi and registered on the
REM  current user's PATH, so `idphoto ...` works from any directory.
REM  It runs the bundled Python runtime, NOT the system Python:
REM
REM    <InstallDir>\app\runtime\python.exe       (bundled CPU runtime)
REM    <InstallDir>\app\idphoto\cli_main.py      (CLI entry point)
REM    <InstallDir>\app\                         (sys.path root, injected by CLI)
REM
REM  User data lives outside the install directory, exactly like the desktop
REM  shell: %LOCALAPPDATA%\IDPhoto-Mini\{weights,data,logs}.
REM  Keep this file ASCII-only: .cmd is parsed under the active code page.
REM ============================================================================
setlocal EnableExtensions

set "APPROOT=%~dp0app"
set "PYEXE=%APPROOT%\runtime\python.exe"
set "CLIPY=%APPROOT%\idphoto\cli_main.py"
set "USERROOT=%LOCALAPPDATA%\IDPhoto-Mini"

if not exist "%PYEXE%" (
    echo [idphoto] ERROR: bundled Python not found: %PYEXE% >&2
    echo [idphoto] Reinstall IDPhoto-Mini or use the source checkout. >&2
    exit /b 3
)
if not exist "%CLIPY%" (
    echo [idphoto] ERROR: CLI entry not found: %CLIPY% >&2
    exit /b 3
)

REM --- Offline / local-cache environment (no network on CLI invocation) ---
set "PYTHONNOUSERSITE=1"
set "PYTHONUNBUFFERED=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "HF_HUB_OFFLINE=1"
set "MODELSCOPE_OFFLINE=1"
set "HUGGINGFACE_HUB_CACHE=%APPROOT%\cache\huggingface"
set "MODELSCOPE_CACHE=%APPROOT%\cache\modelscope"
set "TORCH_HOME=%APPROOT%\cache\torch"
set "XDG_CACHE_HOME=%APPROOT%\cache"

REM --- Same user-data layout as the Tauri shell (weights are NOT in the app dir) ---
set "IDPHOTO_WEIGHTS_DIR=%USERROOT%\weights"
set "IDPHOTO_DATA_DIR=%USERROOT%\data"
set "IDPHOTO_LOG_DIR=%USERROOT%\logs"

"%PYEXE%" "%CLIPY%" %*
exit /b %ERRORLEVEL%
