@echo off
chcp 65001 >nul
rem The ProfClip window (assets\status\status.html) shows the setup while it runs, before there is Python. Claude follows it
rem with: setup_windows.bat wait
rem The one-file installer (ProfClipSetup.exe) calls "open" and "step N" first, and sets PCBASE=2 and PCOF=7: its own two
rem steps come before these five, in the same window.
set "PCS=%USERPROFILE%\.profclip\status"
if /i "%~1"=="wait" goto wait
if not defined PCBASE set "PCBASE=0"
if not defined PCOF set "PCOF=5"
if /i "%~1"=="step" (call :step %~2 & exit /b 0)
if /i "%~1"=="failed" (call :status setup_failed & exit /b 0)
mkdir "%PCS%" 2>nul
if not defined PCW (
  copy /y "%~dp0..\assets\status\status.html" "%PCS%\status.html" >nul 2>nul
  set "PCW=%RANDOM%%RANDOM%"
  set "PCSTEP=1"
  set "PCNEW=1"
)
if /i "%~1"=="open" (call :status setup & call :window & exit /b 0)
call :step 1
if defined PCNEW call :window
call :setup
set "PCRC=%errorlevel%"
if "%PCRC%"=="0" (call :status ready) else (call :status setup_failed)
exit /b %PCRC%

:status
rem JSON for the page, and the same in one line for "wait". Written aside first, so that a half file is never read.
>"%PCS%\status.tmp" echo profclip({"kind":"%~1","step":%PCSTEP%,"of":%PCOF%,"window":1%PCW%})
move /y "%PCS%\status.tmp" "%PCS%\status.js" >nul 2>nul
>"%PCS%\setup.txt" echo %~1 %PCSTEP%
exit /b 0

:step
set /a PCSTEP=%~1+PCBASE
call :status setup
exit /b 0

:window
rem The desktop (explorer) opens it, through a shortcut to Edge as a small window of its own. A browser started from here would
rem belong to the setup: stopping the setup would close it, with every other window the user has open in it.
rem Without Edge or without PowerShell: a page in the usual browser.
del "%PCS%\ProfClip.lnk" >nul 2>nul
set "PCE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not exist "%PCE%" set "PCE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if not exist "%PCE%" goto anybrowser
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "$l = (New-Object -ComObject WScript.Shell).CreateShortcut($env:PCS + '\ProfClip.lnk'); $l.TargetPath = $env:PCE; $l.Arguments = '--app=' + ([uri]($env:PCS + '\status.html')).AbsoluteUri + ' --window-size=560,680 --no-first-run'; $l.Save()" >nul 2>nul <nul
if not exist "%PCS%\ProfClip.lnk" goto anybrowser
"%SystemRoot%\explorer.exe" "%PCS%\ProfClip.lnk" >nul 2>nul <nul
exit /b 0
:anybrowser
"%SystemRoot%\explorer.exe" "%PCS%\status.html" >nul 2>nul <nul
exit /b 0

:wait
rem returns when the step changes or the setup ends, and after three minutes at the latest
set "PCOLD="
set "PCNOW="
set "PCN=0"
if exist "%PCS%\setup.txt" set /p PCOLD=<"%PCS%\setup.txt"
:again
"%SystemRoot%\System32\ping.exe" -n 6 127.0.0.1 >nul
if exist "%PCS%\setup.txt" set /p PCNOW=<"%PCS%\setup.txt"
set /a PCN+=1
if "%PCNOW:~0,6%"=="setup " if "%PCNOW%"=="%PCOLD%" if %PCN% lss 36 goto again
echo SETUP=%PCNOW% of 5
exit /b 0

:setup
echo === ProfClip one-time setup (Windows) ===
rem tools installed now are put on this window's PATH right away, so no restart is needed
set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
rem a clean Windows has a "python" that only opens the Store: "where" finds it, so Python is tried for real
python -c "import sys" >nul 2>nul || (
  echo Installing Python...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
)
rem winget is missing in a new Windows profile, or refused: Python's own installer, for this user only, no administrator
python -c "import sys" >nul 2>nul || (
  echo Trying the installer from python.org...
  "%SystemRoot%\System32\curl.exe" -fsSL -o "%TEMP%\profclip-python.exe" https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe && start "" /wait "%TEMP%\profclip-python.exe" /quiet InstallAllUsers=0 Include_launcher=0 PrependPath=1
  del "%TEMP%\profclip-python.exe" 2>nul
)
python -c "import sys" >nul 2>nul || (echo Python could not be installed automatically. Install it from python.org and run this again. & exit /b 1)
call :step 2
where ffmpeg >nul 2>nul || (
  echo Installing ffmpeg...
  winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
)
rem winget does not always make a command alias: look for ffmpeg where winget unpacked it
where ffmpeg >nul 2>nul || for /d %%D in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*") do for /d %%E in ("%%D\ffmpeg-*") do set "PATH=%%E\bin;%PATH%"
rem and without winget: the same build, unpacked in the user's own folder
where ffmpeg >nul 2>nul || (
  echo Trying the ffmpeg download...
  mkdir "%LOCALAPPDATA%\ProfClip" 2>nul
  "%SystemRoot%\System32\curl.exe" -fsSL -o "%TEMP%\profclip-ffmpeg.zip" https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip && "%SystemRoot%\System32\tar.exe" -xf "%TEMP%\profclip-ffmpeg.zip" -C "%LOCALAPPDATA%\ProfClip"
  del "%TEMP%\profclip-ffmpeg.zip" 2>nul
)
where ffmpeg >nul 2>nul || for /d %%E in ("%LOCALAPPDATA%\ProfClip\ffmpeg-*") do set "PATH=%%E\bin;%PATH%"
where ffmpeg >nul 2>nul || (echo ffmpeg could not be installed. Check the internet connection and run this again. & exit /b 1)
call :step 3
echo Installing Python packages...
python -m pip install --upgrade pip
python -m pip install numpy opencv-python-headless pillow python-pptx sherpa-onnx pymupdf python-bidi pywin32 truststore || exit /b 1
call :step 4
echo Installing the card designer (uses Edge, which every Windows computer has)...
python -m pip install playwright || exit /b 1
rem optional: reading text inside picture-only slides (Windows OCR). If this fails, everything else still works.
python -m pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Storage winrt-Windows.Storage.Streams winrt-Windows.Foundation
call :step 5
echo Installing the Hebrew transcription model (about 75 MB, one time)...
python "%~dp0..\scripts\asr.py" --install || exit /b 1
rem a program that was already open does not see a Python installed now: its full path is for the next commands
python -c "import sys; print('PYTHON=' + sys.executable)"
echo === Setup finished ===
exit /b 0
