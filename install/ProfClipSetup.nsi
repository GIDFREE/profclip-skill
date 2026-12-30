; ProfClipSetup.exe: the one file a lecturer downloads and opens. Built by build_installer.py (makensis, on Linux too).
; It asks nothing and shows no window of its own: it unpacks the installer into %USERPROFILE%\.profclip\setup, for this
; user only (no administrator), starts it hidden and ends. From the first second the ProfClip window shows the steps,
; and at the end the ProfClip app opens.
Unicode true
!ifndef STAGE
  !error "makensis -DSTAGE=<folder> -DVERSION=<x.y.z> -DOUT=<file>"
!endif
Name "ProfClip"
Caption "ProfClip"
OutFile "${OUT}"
Icon "${STAGE}\files\plugins\profclip\skills\profclip\setup\ProfClip.ico"
RequestExecutionLevel user
SilentInstall silent
SetCompressor /SOLID lzma
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "ProfClip"
VIAddVersionKey "FileDescription" "ProfClip setup"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "CompanyName" "Tel Aviv University"
VIAddVersionKey "LegalCopyright" "Tel Aviv University"

Section
  StrCpy $0 "$PROFILE\.profclip\setup"
  RMDir /r "$0\files"
  SetOutPath "$0"
  File "/oname=install.bat" "${STAGE}\install.bat"
  File /r "${STAGE}\files"
  ExecShell "" "$SYSDIR\cmd.exe" '/c ""$0\install.bat" quiet >"$0\install.log" 2>&1"' SW_HIDE
SectionEnd
