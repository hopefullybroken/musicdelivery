@echo off
setlocal
rem Double-click this file to start the bot.
rem The first start installs everything and asks for the bot token.
cd /d "%~dp0"
title Playlist Bot

call :find_python
if defined PY goto run

echo Python 3.12 or newer is not installed.
where winget >nul 2>nul
if errorlevel 1 goto manual_python
choice /c YN /m "Install Python 3.12 now"
if errorlevel 2 goto manual_python
winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
call :find_python
if defined PY goto run
echo.
echo Python is installed. Close this window and double-click start.bat again.
goto end

:manual_python
echo Install Python 3.12 or newer from https://www.python.org/downloads/
echo In the installer tick "Add python.exe to PATH", then double-click start.bat again.
goto end

:run
%PY% "%~dp0scripts\launcher.py"
if errorlevel 1 goto end
exit /b 0

:end
echo.
pause
exit /b 1

:find_python
set "PY="
call :try_python py -3
if defined PY exit /b 0
call :try_python python
if defined PY exit /b 0
call :try_python "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined PY exit /b 0
call :try_python "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY exit /b 0
call :try_python "%ProgramFiles%\Python313\python.exe"
if defined PY exit /b 0
call :try_python "%ProgramFiles%\Python312\python.exe"
exit /b 0

:try_python
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if errorlevel 1 exit /b 1
set PY=%*
exit /b 0
