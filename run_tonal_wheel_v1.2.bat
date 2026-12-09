@echo off
setlocal EnableExtensions

set "SCRIPT_DIR=%~dp0"

if "%~1"=="" (
    echo.
    echo ==========================================
    echo TONAL WHEEL VIDEO GENERATOR
    echo ==========================================
    echo.
    echo Drag the MusicXML file into this window and press Enter.
    set /p INPUT=File:
) else (
    set "INPUT=%~1"
)

set "INPUT=%INPUT:"=%"

for %%F in ("%INPUT%") do set "NAME=%%~nF"

echo.
echo Select wheel:
echo   1. 8-tone
echo   2. 12-tone
echo   3. Both
choice /c 123 /n /m "Choose 1, 2, or 3: "
if errorlevel 3 (
    set "WHEEL=both"
) else if errorlevel 2 (
    set "WHEEL=12tone"
) else (
    set "WHEEL=8tone"
)

echo.
echo Processing:
echo %INPUT%
echo.

set "TEST_MODE=False"
set "TEST_MODE_CHOICE="
set /p "TEST_MODE_CHOICE=Enable test mode? (y/N): "
if /I "%TEST_MODE_CHOICE%"=="Y" (
    set "TEST_MODE=True"
    set "WIDTH=426"
    set "HEIGHT=240"
    set "LUT_SIZE=1024"
    goto :CONFIG_DONE
)

set /p WIDTH=Video width [ex. 3840, 2560, 1920... 3840 used as default]:
if "%WIDTH%"=="" set "WIDTH=3840"

set /p HEIGHT=Video height [ex. 2160, 1440, 1080... 2160 used as default]:
if "%HEIGHT%"=="" set "HEIGHT=2160"

set /p LUT_SIZE=LUT size [4096 used as default]:
if "%LUT_SIZE%"=="" set "LUT_SIZE=4096"

:CONFIG_DONE
echo.

echo INPUT=%INPUT%
echo NAME=%NAME%
echo WHEEL=%WHEEL%
echo.

if "%WHEEL%"=="both" (
    call :GENERATE 8tone 8tone-wheel-geometries.json
    call :GENERATE 12tone 12tone-wheel-geometries.json
) else if "%WHEEL%"=="12tone" (
    call :GENERATE 12tone 12tone-wheel-geometries.json
) else (
    call :GENERATE 8tone 8tone-wheel-geometries.json
)

echo.
echo Finished.
pause
exit /b

:GENERATE
set "TONE=%~1"
set "GEOMETRY=%~2"
set "OUTDIR=%SCRIPT_DIR%videos\%NAME%_%TONE%"

if not exist "%OUTDIR%" mkdir "%OUTDIR%"

echo.
echo Processing %TONE% video:
echo %INPUT%
echo OUTDIR=%OUTDIR%
echo.

python "%SCRIPT_DIR%scripts\tonal_wheel_video_v1.2.py" ^
    "%INPUT%" ^
    "%SCRIPT_DIR%\json\pitch-color-mapping.json" ^
    "%SCRIPT_DIR%\json\%GEOMETRY%" ^
    --width %WIDTH% ^
    --height %HEIGHT% ^
    --lut_size %LUT_SIZE%^
    --frames "%OUTDIR%" ^
    --video "%OUTDIR%\%NAME%_%TONE%.mkv" ^
    --test_mode %TEST_MODE%

echo Created:
echo   %OUTDIR%\%NAME%_%TONE%.mkv
echo   %OUTDIR%\
exit /b