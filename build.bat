@echo off
setlocal enabledelayedexpansion

echo ============================================
echo   Video Soundboard - Build Script
echo ============================================
echo.

REM ---- Find a local VLC install (we bundle its DLLs and plugins) -----------
set "VLC_PATH="
if exist "C:\Program Files\VideoLAN\VLC\libvlc.dll" set "VLC_PATH=C:\Program Files\VideoLAN\VLC"
if exist "C:\Program Files (x86)\VideoLAN\VLC\libvlc.dll" set "VLC_PATH=C:\Program Files (x86)\VideoLAN\VLC"

if "%VLC_PATH%"=="" (
    echo VLC was not found in standard install locations.
    echo Install VLC 64-bit from https://www.videolan.org/vlc/ and re-run this script.
    echo.
    pause
    exit /b 1
)
echo Bundling VLC from: %VLC_PATH%
echo.

REM ---- Install / upgrade Python dependencies ------------------------------
echo Installing/upgrading Python dependencies...
python -m pip install --upgrade pip
python -m pip install --upgrade -r requirements.txt
if errorlevel 1 (
    echo Dependency install failed.
    pause
    exit /b 1
)
echo.

REM ---- Clean previous build artifacts -------------------------------------
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist VideoSoundboard.spec del /q VideoSoundboard.spec

REM ---- Build the EXE (onedir = faster startup than onefile) ---------------
echo Running PyInstaller...
python -m PyInstaller ^
    --noconfirm ^
    --onedir ^
    --windowed ^
    --name "VideoSoundboard" ^
    soundboard.py
if errorlevel 1 (
    echo PyInstaller failed.
    pause
    exit /b 1
)
echo.

REM ---- Bundle VLC next to the EXE -----------------------------------------
echo Copying VLC binaries...
copy /Y "%VLC_PATH%\libvlc.dll" "dist\VideoSoundboard\" >nul
copy /Y "%VLC_PATH%\libvlccore.dll" "dist\VideoSoundboard\" >nul
xcopy /E /I /Q /Y "%VLC_PATH%\plugins" "dist\VideoSoundboard\plugins\" >nul

REM ---- Bundle docs --------------------------------------------------------
if exist README.md copy /Y README.md "dist\VideoSoundboard\" >nul

echo.
echo ============================================
echo   Build complete.
echo   Output folder: dist\VideoSoundboard
echo   Run VideoSoundboard.exe inside that folder.
echo   Zip the whole folder to ship it.
echo ============================================
pause
endlocal
