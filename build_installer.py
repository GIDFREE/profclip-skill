#!/usr/bin/env python3
"""Builds the downloads for lecturers: python3 build_installer.py [OUT.zip] [--exe OUT.exe]
- ProfClipSetup.exe (Windows): one file. Open it, and the ProfClip window shows the setup and then the work. Needs makensis.
- ProfClip-installer.zip (Mac, and Windows by hand): one installer for each, and a folder "files" with the rest.
Names are written as UTF-8 in the zip, which Windows 10/11 and macOS read."""
import os, re, shutil, subprocess, sys, tempfile, zipfile
HERE = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
EXE = os.path.abspath(args.pop(args.index('--exe') + 1)) if '--exe' in args else None
if EXE: args.remove('--exe')
OUT = os.path.abspath(args[0] if args else os.path.join(HERE, 'ProfClip-installer.zip'))
TOP = {'install/Install ProfClip - Windows.bat': 'התקנת ProfClip - Windows.bat',
       'install/Install ProfClip - Mac.command': 'התקנת ProfClip - Mac.command'}
files = subprocess.run(['git', '-C', HERE, 'ls-files', '-z', 'install', 'plugins'], capture_output=True, check=True).stdout.decode().split('\0')
with zipfile.ZipFile(OUT, 'w', zipfile.ZIP_DEFLATED) as z:
    for f in sorted(x for x in files if x):
        if '__pycache__' in f: continue
        name = TOP.get(f) or ('files/' + f if f.startswith('plugins/') else None)
        if not name: continue
        info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
        info.external_attr = (0o100755 if f.endswith(('.command', '.sh')) else 0o100644) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, open(os.path.join(HERE, f), 'rb').read())
print(OUT)

if EXE:
    version = re.search(r"VERSION\s*=\s*'([^']+)'", open(os.path.join(HERE, 'plugins/profclip/skills/profclip/scripts/project.py'), encoding='utf-8').read()).group(1)
    stage = tempfile.mkdtemp()
    try:
        shutil.copy(os.path.join(HERE, 'install/Install ProfClip - Windows.bat'), os.path.join(stage, 'install.bat'))
        for f in files:
            if f.startswith('plugins/') and '__pycache__' not in f:
                os.makedirs(os.path.dirname(os.path.join(stage, 'files', f)), exist_ok=True)
                shutil.copy(os.path.join(HERE, f), os.path.join(stage, 'files', f))
        subprocess.run(['makensis', '-V2', '-DSTAGE=' + stage, '-DVERSION=' + version, '-DOUT=' + EXE,
                        os.path.join(HERE, 'install/ProfClipSetup.nsi')], check=True)
    finally:
        shutil.rmtree(stage)
    print(EXE)
