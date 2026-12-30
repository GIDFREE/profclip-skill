@echo off
chcp 65001 >nul
rem Installs ProfClip for this user, with no administrator. Two ways in:
rem  - ProfClipSetup.exe unpacks this file with "files" into %USERPROFILE%\.profclip\setup and runs it hidden, as
rem    "install.bat quiet": no black window, everything is shown in the ProfClip window, the log goes to install.log.
rem  - from ProfClip-installer.zip (or the repository) by a double-click: the same, with this window open too.
set "QUIET="
if /i "%~1"=="quiet" set "QUIET=1"
title ProfClip - install
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
rem the package keeps the skill in "files" beside this file; the repository in ..\plugins
set "SRC=%~dp0files\plugins\profclip\skills\profclip"
if not exist "%SRC%" set "SRC=%~dp0..\plugins\profclip\skills\profclip"
if not exist "%SRC%\SKILL.md" goto nofiles
set "DEST=%USERPROFILE%\.claude\skills\profclip"

rem the ProfClip window, open from the first second: 7 steps, the first two are this file's
set "PCW="
set "PCBASE=0"
set "PCOF=7"
call "%SRC%\setup\setup_windows.bat" open

echo == 1/7 Claude Code
where claude >nul 2>nul || (
  "%SystemRoot%\System32\curl.exe" -fsSL https://claude.ai/install.cmd -o "%TEMP%\claude-install.cmd" && "%SystemRoot%\System32\cmd.exe" /c "%TEMP%\claude-install.cmd"
  del "%TEMP%\claude-install.cmd" 2>nul
)
where claude >nul 2>nul || goto failed

echo == 2/7 The ProfClip skill
call "%SRC%\setup\setup_windows.bat" step 2
if exist "%DEST%" rmdir /s /q "%DEST%"
mkdir "%DEST%" 2>nul
xcopy /e /i /q /y "%SRC%" "%DEST%" >nul || goto failed

echo == 3-7/7 Python, ffmpeg, packages, the graphics designer, the transcription model
set "PCBASE=2"
call "%DEST%\setup\setup_windows.bat"
if errorlevel 1 goto failed

echo == The ProfClip icon on the desktop, and the ProfClip window
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\ProfClip.lnk'); $s.TargetPath=$env:DEST+'\setup\ProfClip.bat'; $s.IconLocation=$env:DEST+'\setup\ProfClip.ico'; $s.WindowStyle=7; $s.Save()" >nul 2>nul <nul
call "%DEST%\setup\ProfClip.bat"
echo == Done
if not defined QUIET (echo. & echo   ProfClip is installed. From now on: the ProfClip icon on the desktop. & echo. & pause)
exit /b 0

:failed
call "%SRC%\setup\setup_windows.bat" failed
echo == Stopped
if not defined QUIET pause
exit /b 1

:nofiles
rem opened from inside the zip without unpacking it
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('ProfClip: open the file ProfClipSetup to install. / Unzip first (Extract All).','ProfClip') | Out-Null" >nul 2>nul <nul
exit /b 1
