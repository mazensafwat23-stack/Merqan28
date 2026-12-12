@echo off
setlocal
cd /d "%~dp0"
set "PYDIR=%~dp0runtime"
set "PYEXE=%PYDIR%\python.exe"
if exist "%PYEXE%" goto runapp
if not exist "%PYDIR%" mkdir "%PYDIR%"
echo Setting up the program for first use. Please wait...
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_runtime.ps1"
if errorlevel 1 goto failed
:runapp
if not exist "%PYEXE%" goto failed
"%PYEXE%" app.py
if errorlevel 1 pause
exit /b
:failed
echo.
echo Setup did not complete. Check your internet connection and try again.
pause
exit /b 1
