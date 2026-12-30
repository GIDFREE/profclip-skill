@echo off
rem The ProfClip app: one window for the whole work. The setup puts a ProfClip icon on the desktop that runs this.
set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%USERPROFILE%\.local\bin;%PATH%"
where pythonw >nul 2>nul && (start "" pythonw "%~dp0..\scripts\project.py" app %*) || (start "" /min python "%~dp0..\scripts\project.py" app %*)
