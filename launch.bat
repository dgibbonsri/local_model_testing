@echo off
rem Updated Windows launcher: ensures Python 3 is on PATH and captures errors.
setlocal
set "DIR=%~dp0"
cd /d "%DIR%"

rem Check for python
where python >nul 2>nul || (
    echo ERROR: Python 3 was not found on PATH.
    echo Install Python 3 ^(https://www.python.org/downloads/^) or add it to PATH, then run this again.
    pause
    exit /b 1
)

rem Run the module, capture any exception output
python launcher.py || (
    echo ERROR: Failed to launch the GUI.
    pause
    exit /b 1
)

:end
endlocal
