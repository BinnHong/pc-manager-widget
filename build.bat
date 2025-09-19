@echo off
REM ──────────────────────────────────────────────
REM PCManager + Updater Build Script
REM ──────────────────────────────────────────────

set NAME_APP=PCManager
set NAME_UPDATER=updater
set ICON=asset\mirus.ico

echo [1] Original Build Output Delete...
rmdir /s /q build dist 2>nul
del "%NAME_APP%.spec" "%NAME_UPDATER%.spec" 2>nul

echo [2] PCManager Build...
pyinstaller pc_manager.py ^
  --name %NAME_APP% ^
  --onefile ^
  --noconsole ^
  --icon=%ICON% ^
  --add-data "asset\mirus.ico;asset" ^
  --add-data "asset/logo.png;asset" 

if errorlevel 1 (
  echo PCManager Build Failed!
  exit /b 1
)

echo [3] Updater Build...
pyinstaller updater.py ^
  --name %NAME_UPDATER% ^
  --onefile ^
  --noconsole ^
  --icon=%ICON%

if errorlevel 1 (
  echo Updater Build Faied!
  exit /b 1
)

echo [4] Output Checking...
dir dist

echo.
echo Build Completed! → dist\%NAME_APP%.exe , dist\%NAME_UPDATER%.exe
pause
