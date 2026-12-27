@echo off
rem Windows launcher: finds Python 3 and starts the app.
setlocal
cd /d "%~dp0"

rem "python" can be a Microsoft Store shortcut that does nothing, so run it to be sure.
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info[0] != 3)" >nul 2>nul && set "PY=python"
if not defined PY (
    echo ERROR: Python 3 was not found.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
    pause
    exit /b 1
)

%PY% -c "import tkinter" >nul 2>nul || (
    echo ERROR: This Python has no tkinter, which the app window needs.
    echo Run the Python installer again, choose Modify, and tick "tcl/tk and IDLE".
    pause
    exit /b 1
)

%PY% launcher.py || (
    echo ERROR: The app stopped with the error above.
    pause
    exit /b 1
)
endlocal
