@echo off
cd /d "%~dp0"

REM --- 1. VERIFY OFFICIAL PYTHON 3.12 AND BYPASS PLATFORMIO ---
py -3.12 --version >nul 2>&1
IF %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Official Python 3.12 was not found!
    echo Please install 64-bit Python 3.12 from python.org and try again.
    pause
    exit /b 1
)

REM --- 2. CREATE DESKTOP SHORTCUT ON FIRST RUN ---
set "SHORTCUT_PATH=%USERPROFILE%\Desktop\SMART Lab DfMA Tool.lnk"
set "ICON_PATH=%~dp0lab_logo.ico"

if not exist "%SHORTCUT_PATH%" (
    echo Building quick access desktop icon...
    powershell -Command "$wshell = New-Object -ComObject WScript.Shell; $shortcut = $wshell.CreateShortcut('%SHORTCUT_PATH%'); $shortcut.TargetPath = '%~dp0Install_and_Run.bat'; $shortcut.WorkingDirectory = '%~dp0'; $shortcut.IconLocation = '%ICON_PATH%'; $shortcut.Save()"
)

REM --- 3. CREATE AND POPULATE VENV ---
if not exist "venv\Scripts\activate.bat" (
    echo Welcome to the SMART Lab DfMA Tool!
    echo Initializing Python 3.12 virtual environment...
    py -3.12 -m venv venv
)

echo Activating the environment...
call venv\Scripts\activate.bat

echo Installing required packages...
python -m pip install --default-timeout=120 --retries 10 --trusted-host pypi.org --trusted-host files.pythonhosted.org -r requirements.txt
IF %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Package installation failed! Check your internet connection and re-run.
    pause
    exit /b 1
)

echo Launching the DfMA Tool...
streamlit run DfMA_tool-Win_v0.1.0/Jose_Task_2.2_resumed/Panel_Input.py

pause
