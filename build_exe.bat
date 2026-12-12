@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   MERQAN - Build EXE and Setup installer
echo ============================================
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    set "PY=py -3"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PY=python"
    ) else (
        echo Python was not found on this computer.
        echo Install Python from https://www.python.org/downloads/
        echo IMPORTANT: during install, check the box "Add python.exe to PATH".
        echo Then run this file again.
        pause
        exit /b 1
    )
)

echo Step 1/3: installing PyInstaller ...
%PY% -m pip install --upgrade pyinstaller >nul
if errorlevel 1 (
    echo Could not install PyInstaller. Check your internet connection.
    pause
    exit /b 1
)

echo Step 2/3: building MerqanERP.exe ...
%PY% -m PyInstaller --onefile --name MerqanERP --icon app-icon.ico --distpath dist_customer --workpath build_tmp --specpath build_tmp app.py
if errorlevel 1 (
    echo Build failed. See the messages above.
    pause
    exit /b 1
)

xcopy /E /I /Y public dist_customer\public >nul
xcopy /E /I /Y fonts dist_customer\fonts >nul

echo Step 3/3: building the Setup installer ...
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"

if defined ISCC (
    "%ISCC%" installer.iss
    echo.
    echo DONE. Send the customer this one file only:
    echo    dist_customer\MERQAN_Setup.exe
) else (
    echo.
    echo Inno Setup was not found, so no Setup.exe was built.
    echo Install it once from https://jrsoftware.org/isdl.php and run this file again
    echo to get MERQAN_Setup.exe. For now, you can send the whole dist_customer folder
    echo (it contains MerqanERP.exe, public, and fonts).
)

echo.
echo Do NOT send the seller_tools folder, this file, or installer.iss to any customer.
pause
