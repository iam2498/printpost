@echo off
setlocal
cd /d "%~dp0"
title PrintPost Build

echo [1/5] Checking Python...
where python >nul 2>&1
if errorlevel 1 (
    echo Python not found. Install Python 3.12+ from python.org with "Add Python to PATH".
    pause
    exit /b 1
)

echo [2/5] Installing dependencies...
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed.
    pause
    exit /b 1
)

echo [3/5] Running automated test suite...
python -m pytest tests/ -v
if errorlevel 1 (
    echo Tests failed! Fix failures before building.
    pause
    exit /b 1
)

echo [4/5] Building PyInstaller --onedir bundle...
set SUMATRA_ARG=
if exist "assets\sumatra\SumatraPDF.exe" (
    set SUMATRA_ARG=--add-data "assets\sumatra\SumatraPDF.exe;assets\sumatra"
) else (
    echo Note: assets\sumatra\SumatraPDF.exe not found; GDI/IPP/Spooler backends will be used.
)

python -m PyInstaller --noconfirm --clean --onedir --noconsole --name PrintPost ^
  --collect-all pypdfium2 --collect-all pypdfium2_raw ^
  --hidden-import win32timezone ^
  %SUMATRA_ARG% ^
  run.py
if errorlevel 1 (
    echo PyInstaller build failed.
    pause
    exit /b 1
)

echo [5/5] Creating portable ZIP and Inno Setup installer...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\PrintPost\*' -DestinationPath 'dist\PrintPost-portable.zip' -Force"

set ISCC="C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if exist %ISCC% (
    %ISCC% "installer\PrintPost.iss"
) else (
    echo Inno Setup 6 not found at %ISCC%. Skipping installer .exe build.
    echo Portable build is ready at dist\PrintPost-portable.zip
)

echo.
echo Build complete!
echo   App folder  : dist\PrintPost\
echo   Portable zip: dist\PrintPost-portable.zip
pause
