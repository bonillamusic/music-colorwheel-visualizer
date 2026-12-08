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
echo THIS IS FOR TESTING VIDEO DRAFTS. SETTINGS ARE LOCKED AT 426X240, LUT SIZE 4096.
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

set "WIDTH=426"
set "HEIGHT=240"
set "LUT_SIZE=4096"
echo.

echo INPUT=%INPUT%
echo NAME=%NAME%
echo WHEEL=%WHEEL%
echo WIDTH=%WIDTH%
echo HEIGHT=%HEIGHT%
echo LUT_SIZE=%LUT_SIZE%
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

python "%SCRIPT_DIR%scripts\tonal_wheel_video_vTEST.py" ^
    "%INPUT%" ^
    "%SCRIPT_DIR%\json\pitch-color-mapping.json" ^
    "%SCRIPT_DIR%\json\%GEOMETRY%" ^
    --width %WIDTH% ^
    --height %HEIGHT% ^
    --lut_size %LUT_SIZE%^
    --frames "%OUTDIR%" ^
    --video "%OUTDIR%\%NAME%_%TONE%.mkv"

echo Created:
echo   %OUTDIR%\%NAME%_%TONE%.mkv
echo   %OUTDIR%\
exit /b