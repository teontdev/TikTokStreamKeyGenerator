@echo off
rem Run the app from source. First run creates .venv and installs requirements.
rem   run.bat            start the app
rem   run.bat --update   reinstall requirements, then start the app
cd /d "%~dp0"

set "UPDATE="
set "APP_ARGS="
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="--update" (set "UPDATE=1") else (set APP_ARGS=%APP_ARGS% %1)
shift
goto parse
:parsed

if not exist ".venv\Scripts\python.exe" (
    py -3.11 -m venv .venv 2>nul || python -m venv .venv
    if errorlevel 1 goto fail
    set "UPDATE=1"
    set "NEWVENV=1"
)
if defined UPDATE (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt -r requirements-test.txt
    if errorlevel 1 (
        rem Drop a half-installed new venv so the next run retries the install.
        if defined NEWVENV rmdir /s /q .venv
        goto fail
    )
)

start "" ".venv\Scripts\pythonw.exe" TiktokStreamKeyGenerator.py%APP_ARGS%
exit /b 0

:fail
echo.
echo Could not set up the Python environment. Install Python 3.11 and try again.
pause
exit /b 1
