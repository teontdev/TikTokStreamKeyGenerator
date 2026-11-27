@echo off
rem Build the Windows installer (artifacts\TiktokStreamKeyGenerator-Setup-<version>.exe).
rem   build.bat            version taken from _version.py
rem   build.bat 1.2.0      explicit version
rem   build.bat --update   reinstall the build requirements first (can be combined with a version)
rem Needs Python 3.11+, Visual Studio Build Tools (C++ / MSVC), Inno Setup 6 and (optionally) _telegram_secret.py next to this file.
rem The first build is slow: Nuitka compiles the whole app with MSVC (many minutes).
cd /d "%~dp0"

set "UPDATE="
set "VERSION="
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="--update" (set "UPDATE=1") else (set "VERSION=%~1")
shift
goto parse
:parsed

if not exist ".venv-build\Scripts\python.exe" (
    py -3.11 -m venv .venv-build 2>nul || python -m venv .venv-build
    if errorlevel 1 goto fail
    set "UPDATE=1"
    set "NEWVENV=1"
)
if defined UPDATE (
    ".venv-build\Scripts\python.exe" -m pip install -r requirements-build.txt
    if errorlevel 1 (
        rem Drop a half-installed new venv so the next run retries the install.
        if defined NEWVENV rmdir /s /q .venv-build
        goto fail
    )
)

if not defined VERSION (
    rem "call" stops cmd from stripping the quotes around a command that starts with a quote.
    for /f "usebackq delims=" %%v in (`call ".venv-build\Scripts\python.exe" -c "from _version import __version__ as v; print(v)"`) do set "VERSION=%%v"
)
if not defined VERSION goto fail

".venv-build\Scripts\python.exe" scripts\build_release.py --version "%VERSION%" --compiler msvc --installer
if errorlevel 1 goto fail

echo.
echo Installer: %~dp0artifacts\TiktokStreamKeyGenerator-Setup-%VERSION%.exe
exit /b 0

:fail
echo.
echo Build failed. See the messages above.
pause
exit /b 1
