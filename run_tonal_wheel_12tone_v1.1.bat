@echo off
setlocal EnableExtensions

set "SCRIPT_DIR=%~dp0"

if "%~1"=="" (
    echo.
    echo ==========================================
    echo TONAL WHEEL VIDEO GENERATOR - 12 TONE WHEEL
    echo ==========================================
    echo.
    echo Drag the MusicXML file into this window and press Enter.
    set /p INPUT=File:
) else (
    set "INPUT=%~1"
)

set "INPUT=%INPUT:"=%"

for %%F in ("%INPUT%") do set "NAME=%%~nF"

set "SCRIPT_DIR=%~dp0"
set "OUTDIR=%SCRIPT_DIR%videos\%NAME%_12tone"

if not exist "%OUTDIR%" mkdir "%OUTDIR%"

echo.
echo Processing:
echo %INPUT%
echo.

set /p WIDTH=Video width [ex. 3840, 2560, 1920... 426 used as default]:
if "%WIDTH%"=="" set "WIDTH=426"

set /p HEIGHT=Video height [ex. 2160, 1440, 1080... 240 used as default]:
if "%HEIGHT%"=="" set "HEIGHT=240"

set /p LUT_SIZE=LUT size [4096 used as default]:
if "%LUT_SIZE%"=="" set "LUT_SIZE=4096"
echo.

echo INPUT=%INPUT%
echo NAME=%NAME%
echo OUTDIR=%OUTDIR%
echo.

python "%SCRIPT_DIR%scripts\tonal_wheel_video_v1.1.py" ^
    "%INPUT%" ^
    "%SCRIPT_DIR%\json\pitch-color-mapping.json" ^
    "%SCRIPT_DIR%\json\12tone-wheel-geometries.json" ^
    --width %WIDTH% ^
    --height %HEIGHT% ^
    --lut_size %LUT_SIZE%^
    --frames "%OUTDIR%" ^
    --video "%OUTDIR%\%NAME%_12tone.mkv"

echo.
echo Finished.
echo Created:
echo   %OUTDIR%\%NAME%_12tone.mkv
echo   %OUTDIR%\
echo.

pause