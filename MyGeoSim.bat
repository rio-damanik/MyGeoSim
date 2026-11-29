@echo off
setlocal EnableExtensions
title MyGeoSim - Panduan iPhone
cd /d "%~dp0"

rem ---------------------------------------------------------------
rem  MyGeoSim launcher for beginners.
rem  Usage:  MyGeoSim.bat            (menu)
rem          MyGeoSim.bat install    (setup only)
rem          MyGeoSim.bat bridge     (setup if needed, then run the bridge)
rem          MyGeoSim.bat local      (setup if needed, then run the local app)
rem  Text is kept ASCII on purpose so it renders correctly in any
rem  Windows console code page.
rem ---------------------------------------------------------------

set "MODE=%~1"
set "VPY=%~dp0.venv\Scripts\python.exe"
set "CLOUD=https://mygeosim.vercel.app"

if /i "%MODE%"=="install" goto :install
if /i "%MODE%"=="bridge"  goto :runbridge
if /i "%MODE%"=="local"   goto :runlocal
if /i "%MODE%"=="guide"   goto :guide

:menu
cls
echo.
echo  ===========================================================
echo    MyGeoSim  -  aplikasi lokasi GPS palsu untuk iPhone
echo  ===========================================================
echo.
echo    1. Pasang MyGeoSim         (sekali saja, butuh internet)
echo    2. Jalankan Bridge          (untuk aplikasi online)
echo    3. Jalankan aplikasi lokal  (tanpa internet)
echo    4. Buka panduan pemula
echo    5. Keluar
echo.
set "PILIH="
ver >nul 2>&1
set /p PILIH="  Pilih nomor [1-5]: "
if errorlevel 1 goto :bye
if "%PILIH%"=="1" goto :install
if "%PILIH%"=="2" goto :runbridge
if "%PILIH%"=="3" goto :runlocal
if "%PILIH%"=="4" goto :guide
if "%PILIH%"=="5" goto :bye
echo.
echo  Mohong ketik angka 1 sampai 5.
timeout /t 2 >nul
goto :menu

rem ---------------------------------------------------------------
rem  Find a usable Python
rem ---------------------------------------------------------------
:checkpy
set "PY="
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto :pyok
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto :pyok
echo.
echo  ===========================================================
echo   Python belum ada di komputer ini.
echo  ===========================================================
echo.
echo   1. Buka: https://www.python.org/downloads/
echo   2. Unduh dan pasang Python 3 ke atas.
echo   3. PENTING: saat memasang, centang kotak kecil
echo      "Add python.exe to PATH" di pojok kiri bawah.
echo.
echo   Browser akan terbuka ke halaman unduhan.
echo.
pause
start "" "https://www.python.org/downloads/"
exit /b 1

:pyok
exit /b 0

rem ---------------------------------------------------------------
rem  Make sure the environment exists before running anything
rem ---------------------------------------------------------------
:checkvenv
if exist "%VPY%" exit /b 0
echo.
echo  Komponen MyGeoSim belum terpasang. Memasang sekarang...
echo  (butuh internet, bisa beberapa menit)
echo.
call :install
if not exist "%VPY%" (
    echo.
    echo  Pemasangan gagal. Silakan coba lagi atau baca panduan.
    pause
    exit /b 1
)
exit /b 0

rem ---------------------------------------------------------------
rem  Install
rem ---------------------------------------------------------------
:install
call :checkpy
echo.
if exist "%VPY%" (
    echo  [1/4] Folder .venv sudah ada, dilewati.
) else (
    echo  [1/4] Membuat folder .venv ...
    %PY% -m venv "%~dp0.venv"
    if errorlevel 1 goto :fail
)
echo  [2/4] Memperbarui pip ...
"%VPY%" -m pip install --upgrade pip --quiet --disable-pip-version-check
if errorlevel 1 goto :fail
echo  [3/4] Mengunduh komponen bridge (butuh internet) ...
"%VPY%" -m pip install -r "%~dp0requirements-bridge.txt" --quiet --disable-pip-version-check
if errorlevel 1 goto :fail
echo  [4/4] Mengpasang komponen aplikasi lokal ...
"%VPY%" -m pip install -r "%~dp0requirements.txt" --quiet --disable-pip-version-check
if errorlevel 1 goto :fail
echo.
echo  ===========================================================
echo   SIAP. Semua komponen sudah terpasang.
echo   Sekarang pilih nomor 2 untuk menjalankan Bridge.
echo  ===========================================================
if /i "%MODE%"=="install" (
    echo.
    pause
    exit /b 0
)
goto :menu

:fail
echo.
echo  Pemasangan gagal. Periksa koneksi internet, lalu ulangi.
echo  Detail pesan errornya ada di layar ini.
echo.
pause
if /i "%MODE%"=="install" exit /b 1
goto :menu

rem ---------------------------------------------------------------
rem  Run the bridge (the online app talks to it)
rem ---------------------------------------------------------------
:runbridge
call :checkvenv
echo.
echo  Memeriksa iPhone yang tersambung ke komputer ...
"%VPY%" -m pymobiledevice3 usbmux list
echo.
echo  ===========================================================
echo   Bridge akan berjalan di http://127.0.0.1:8000
echo.
echo   - JANGAN tutup jendela ini.
echo   - Browser terbuka otomatis ke %CLOUD%
echo   - Di halaman itu, baris "Backend" harus menulis "Local bridge".
echo   - Untuk berhenti, tekan Ctrl+C di jendela ini.
echo  ===========================================================
echo.
start "" /b powershell -NoProfile -Command "Start-Sleep -Seconds 5; Start-Process '%CLOUD%'"
"%VPY%" bridge.py
echo.
echo  Bridge sudah dihentikan.
if /i "%MODE%"=="bridge" (
    pause
    exit /b 0
)
pause
goto :menu

rem ---------------------------------------------------------------
rem  Run the whole app locally
rem ---------------------------------------------------------------
:runlocal
call :checkvenv
echo.
echo  Memeriksa iPhone yang tersambung ke komputer ...
"%VPY%" -m pymobiledevice3 usbmux list
echo.
echo  ===========================================================
echo   Aplikasi lokal berjalan di http://127.0.0.1:5000
echo.
echo   - JANGAN tutup jendela ini.
echo   - Browser terbuka otomatis.
echo   - Untuk berhenti, tekan Ctrl+C di jendela ini.
echo  ===========================================================
echo.
start "" /b powershell -NoProfile -Command "Start-Sleep -Seconds 4; Start-Process 'http://127.0.0.1:5000'"
"%VPY%" app.py
echo.
echo  Aplikasi sudah dihentikan.
if /i "%MODE%"=="local" (
    pause
    exit /b 0
)
pause
goto :menu

rem ---------------------------------------------------------------
rem  Open the guide
rem ---------------------------------------------------------------
:guide
if exist "%~dp0docs\panduan-awam.html" (
    start "" "%~dp0docs\panduan-awam.html"
) else (
    echo  File panduan tidak ditemukan.
    timeout /t 3 >nul
)
if /i "%MODE%"=="guide" exit /b 0
goto :menu

:bye
echo.
echo  Sampai jumpa.
exit /b 0
