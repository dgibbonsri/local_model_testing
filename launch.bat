@echo off
rem Model Performance Sweep - Windows launcher
rem Opens the GUI launcher; run it to pick models, options, and start the sweep.
setlocal
set "DIR=%~dp0"
cd /d "%DIR%"

where py >nul 2>nul && (
    py -3 launcher.py
    goto :end
)
where python >nul 2>nul && (
    python launcher.py
    goto :end
)

echo ERROR: Python 3 was not found on PATH.
echo Install Python 3 (https://www.python.org/downloads/) or add it to PATH, then run this again.
pause

:end
endlocal
