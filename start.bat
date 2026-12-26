@echo off
chcp 65001 >nul
cd /d "%~dp0"

where py >nul 2>&1
if errorlevel 1 (
    echo Не найден запускатель Python "py". Установи Python 3.10+ с python.org
    pause
    exit /b 1
)

py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 (
    echo Не найден Python 3.10 или новее. Установи его с python.org
    pause
    exit /b 1
)

py -3 -c "import PyQt6, winrt.windows.media.control, winrt.windows.storage.streams" >nul 2>&1
if errorlevel 1 (
    echo Устанавливаю нужные библиотеки из requirements.txt...
    py -3 -m pip install --user --disable-pip-version-check -r "%~dp0requirements.txt"
    if errorlevel 1 (
        echo Не удалось установить библиотеки. Проверь интернет и попробуй снова.
        pause
        exit /b 1
    )
)

rem Запуск «Зарядки» без консоли
start "" pyw -3 "%~dp0app.py"
