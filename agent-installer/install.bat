@echo off
title JARVIS Agent Installer
color 0A
setlocal EnableDelayedExpansion

echo ============================================
echo        JARVIS Remote Agent Installer
echo ============================================
echo.

:: ── Server URL (optional argument, else default) ─────────────────────────
if not "%~1"=="" (
    set "SERVER_URL=%~1"
) else (
    set "SERVER_URL=https://neo-api-oths.onrender.com"
)

:: ── Check for a real Python (not the Microsoft Store stub) ───────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or is the Microsoft Store stub.
    echo Install Python from https://python.org and tick "Add to PATH",
    echo then run this installer again.
    pause
    exit /b 1
)
echo [OK] Python found
echo.

:: ── Device name (Enter keeps the computer name) ───────────────────────────
set "DEVICE_NAME=%COMPUTERNAME%"
set /p "INPUT_NAME=Device name [Enter = %COMPUTERNAME%]: "
if not "%INPUT_NAME%"=="" set "DEVICE_NAME=%INPUT_NAME%"
echo.

:: ── Install into ~/.jarvis with its own venv (no global pip pollution) ───
set "JARVIS_DIR=%USERPROFILE%\.jarvis"
if not exist "%JARVIS_DIR%" mkdir "%JARVIS_DIR%"

if not exist "%JARVIS_DIR%\venv\Scripts\python.exe" (
    echo Creating virtual environment...
    python -m venv "%JARVIS_DIR%\venv"
    if errorlevel 1 (
        echo [ERROR] Could not create venv.
        pause
        exit /b 1
    )
)
echo Installing dependencies...
"%JARVIS_DIR%\venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check websockets psutil
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies (check internet/proxy).
    pause
    exit /b 1
)
echo [OK] Dependencies installed
echo.

:: ── Deploy the agent + config ─────────────────────────────────────────────
copy /Y "%~dp0jarvis_agent.py" "%JARVIS_DIR%\jarvis_agent.py" >nul

(
echo JARVIS_SERVER=%SERVER_URL%
echo JARVIS_DEVICE_NAME=%DEVICE_NAME%
) > "%JARVIS_DIR%\config.env"

:: ── Run script: loads config, restarts the agent if it ever exits ─────────
(
echo @echo off
echo title JARVIS Agent - %DEVICE_NAME%
echo cd /d "%JARVIS_DIR%"
echo for /f "usebackq tokens=1,* delims==" %%%%a in ^(config.env^) do set "%%%%a=%%%%b"
echo :loop
echo "%JARVIS_DIR%\venv\Scripts\python.exe" jarvis_agent.py
echo echo Agent exited - restarting in 10 seconds ^(close this window to stop^)...
echo timeout /t 10 /nobreak ^>nul
echo goto loop
) > "%JARVIS_DIR%\run_agent.bat"

:: ── Hidden launcher for autostart (no console window flash) ───────────────
powershell -NoProfile -Command "Set-Content -Path '%JARVIS_DIR%\run_hidden.vbs' -Value 'Set sh = CreateObject(\"WScript.Shell\")','sh.Run \"\"\"%JARVIS_DIR%\run_agent.bat\"\"\", 0, False' -Encoding ASCII"

:: ── Desktop shortcut (visible console, shows the pairing code) ────────────
powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%USERPROFILE%\Desktop\JARVIS Agent.lnk'); $s.TargetPath = '%JARVIS_DIR%\run_agent.bat'; $s.WorkingDirectory = '%JARVIS_DIR%'; $s.WindowStyle = 7; $s.IconLocation = 'shell32.dll,21'; $s.Save()"

:: ── Auto-start at logon (hidden, no admin needed for own-user task) ───────
schtasks /Delete /TN "JarvisAgent" /F >nul 2>&1
schtasks /Create /TN "JarvisAgent" /SC ONLOGON /TR "wscript.exe \"%JARVIS_DIR%\run_hidden.vbs\"" /F >nul 2>&1
if errorlevel 1 (
    echo [WARN] Could not create the autostart task ^(may need admin^).
    echo        The desktop shortcut still works manually.
) else (
    echo [OK] Auto-start at logon configured ^(hidden^).
)

:: ── Start it now (hidden) ──────────────────────────────────────────────────
start "" wscript.exe "%JARVIS_DIR%\run_hidden.vbs"

echo.
echo ============================================
echo        Installation Complete!
echo ============================================
echo.
echo  Server:    %SERVER_URL%
echo  Agent dir: %JARVIS_DIR%
echo  Autostart: yes ^(Task Scheduler: JarvisAgent^)
echo.
echo  Your pairing code is shown by the desktop
echo  shortcut ^(JARVIS Agent^) and saved at:
echo  %JARVIS_DIR%\pairing_code
echo.
echo  To uninstall: schtasks /Delete /TN JarvisAgent /F
echo  and delete %JARVIS_DIR%
echo.
pause
