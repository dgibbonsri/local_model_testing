@echo off
rem Windows launcher: finds Python 3 and starts the app.
setlocal EnableExtensions
cd /d "%~dp0"

call :find
if not defined PY call :install
if not defined PY (
    echo ERROR: Python 3.10 or newer with tkinter was not found.
    echo Install it from https://www.python.org/downloads/ - "Install Now" needs no admin rights.
    echo Without internet: on a computer where this app works, open Models ^> Programs, download
    echo Python for Windows, and copy the offline folder next to this app.
    pause
    exit /b 1
)

%PY% launcher.py || (
    echo ERROR: The app stopped with the error above.
    pause
    exit /b 1
)
endlocal
exit /b 0

:find
rem "python" can be a Microsoft Store shortcut that does nothing, so run it to be sure.
set "PY="
set "CHECK=import sys, tkinter; sys.exit(sys.version_info[:2] < (3, 10))"
py -3 -c "%CHECK%" >nul 2>nul && set "PY=py -3"
if defined PY exit /b 0
python -c "%CHECK%" >nul 2>nul && set "PY=python"
if defined PY exit /b 0
rem A Python installed a moment ago is not on this window's PATH yet.
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :try "%%~D\python.exe"
exit /b 0

:try
if not exist "%~1" exit /b 0
"%~1" -c "%CHECK%" >nul 2>nul && set PY="%~1"
exit /b 0

:install
rem Use the installer in the offline folder, which is in or next to this app's folder.
set "CHIP=amd64"
if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "CHIP=arm64"
set "SETUP="
for /d %%D in ("*" "..\*") do call :look "%%~D"
call :look ".."
if not defined SETUP exit /b 0
echo This computer has no Python that can run the app. Found an installer:
echo   %SETUP%
choice /c YN /m "Install Python for your account now? No admin rights needed"
if errorlevel 2 exit /b 0
"%SETUP%" /passive InstallAllUsers=0 InstallLauncherAllUsers=0 PrependPath=1 Include_test=0
call :find
exit /b 0

:look
for /d %%V in ("%~1\programs\python\*") do if exist "%%~V\python-%%~nxV-%CHIP%.exe" set "SETUP=%%~V\python-%%~nxV-%CHIP%.exe"
exit /b 0
