@echo off
cd /d "%~dp0"

where py >nul 2>&1
if errorlevel 1 (
    echo Python launcher "py" not found. Install Python 3.10+ from python.org
    pause
    exit /b 1
)

py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 (
    echo Python 3.10 or newer not found. Install it from python.org
    pause
    exit /b 1
)

py -3 -c "import PyQt6, winrt.windows.media.control, winrt.windows.storage.streams" >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies from requirements.txt...
    py -3 -m pip install --user --disable-pip-version-check -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo Failed to install dependencies. Check internet and try again.
        pause
        exit /b 1
    )
)

rem Launch Zaryadka without console
start "" pyw -3 "%~dp0app.py"
