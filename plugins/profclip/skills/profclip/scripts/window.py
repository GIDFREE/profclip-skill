"""The ProfClip window: a small page with the logo that shows, without asking, that ProfClip is installed and working - the
step, how much is done, how long is left and when the last sign of life came. The page (assets/status/status.html) is
copied to ~/.profclip/status and reads status.js beside it once in two seconds. Nothing is installed and no server runs, so
setup_windows.bat shows the same window before there is Python.

Showing it is never a reason to stop: every failure here is swallowed, the edit goes on without a window."""
import contextlib, json, os, pathlib, random, shutil, subprocess, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.join(os.environ.get('PROFCLIP_HOME') or os.path.join(os.path.expanduser('~'), '.profclip'), 'status')
PAGE = os.path.join(os.path.dirname(HERE), 'assets', 'status', 'status.html')
SIZE = '--window-size=560,680'
BEAT = 5                                                      # seconds between two signs of life; the page doubts after 90
_now = {}; _lock = threading.RLock(); _off = False


def _path(): return os.path.join(HOME, 'status.js')


def read():
    """The last state written, by Python or by the setup; {} when there is none."""
    try:
        s = open(_path(), encoding='utf-8').read(); return json.loads(s[s.index('(') + 1:s.rindex(')')])
    except Exception: return {}


def _write():
    try:
        with _lock:
            os.makedirs(HOME, exist_ok=True); tmp = _path() + f'.{os.getpid()}'
            with open(tmp, 'w', encoding='ascii') as f: f.write('profclip(' + json.dumps(dict(_now, t=int(time.time()))) + ')')
            for i in range(5):                                # Windows refuses while the page is reading it
                try: os.replace(tmp, _path()); return
                except PermissionError: time.sleep(.05)
            os.remove(tmp)
    except Exception: pass


def put(**kv):
    """Changes what the window shows; what is not given stays as it was."""
    with _lock: _now.update(kv); _write()


def _by_explorer(page, url, quiet):
    """Windows: the desktop itself opens the window, through a shortcut. A browser started from here would belong to this
    program: stopping the edit would close it, with every other window the user has open in it."""
    target, env = page, os.environ.get
    try:
        exe = next(p for p in (os.path.join(env(v) or '', *n) for n in (('Microsoft', 'Edge', 'Application', 'msedge.exe'), ('Google', 'Chrome', 'Application', 'chrome.exe'))
                               for v in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA') if env(v)) if os.path.exists(p))
        import win32com.client
        lnk = os.path.join(HOME, 'ProfClip.lnk')
        if os.path.exists(lnk): os.remove(lnk)
        c = win32com.client.Dispatch('WScript.Shell').CreateShortcut(lnk)
        c.TargetPath, c.Arguments = exe, f'"--app={url}" {SIZE} --no-first-run'; c.Save()
        if os.path.exists(lnk): target = lnk
    except Exception: pass                                    # then as a page in the usual browser
    subprocess.Popen([os.path.join(env('SystemRoot') or r'C:\Windows', 'explorer.exe'), target], **quiet)


def reveal(film):
    """Opens the folder on the computer with the film selected in it, so nobody has to look for it."""
    if _off: return
    try:
        quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if sys.platform == 'win32':                            # explorer wants exactly this form of quotes
            exe = os.path.join(os.environ.get('SystemRoot') or r'C:\Windows', 'explorer.exe')
            subprocess.Popen(f'"{exe}" /select,"{os.path.normpath(film)}"', **quiet)
        elif sys.platform == 'darwin': subprocess.Popen(['open', '-R', film], **quiet)
    except Exception: pass


def done(film):
    put(kind='done', file=os.path.basename(film), folder=os.path.dirname(film), url=pathlib.Path(film).as_uri()); reveal(film)


def hello(version, title=''):
    """The first sign on a computer where everything is installed: "installed and working". A window that was opened in the
    last half hour, by the setup too, is taken over instead of opening another."""
    old, at = read(), 0
    try: at = os.path.getmtime(_path()) if old.get('kind') == 'ready' else float(old.get('opened') or 0)
    except OSError: pass
    keep = old.get('window') and time.time() - at < 1800
    _now.clear(); _now.update(kind='idle', version=version, title=title)
    if keep: put(window=old['window'], opened=int(at))
    else: show()


def waiting(what, version):
    """Claude asked the user something and nothing runs until they answer. Stays as it is until the next command."""
    old = read(); _now.clear(); _now.update({k: old[k] for k in ('window', 'opened', 'title') if k in old})
    put(kind='waiting', head=what.strip().rstrip('.?!'), version=version)


def show():
    """Opens the window. One that is still open from before closes itself when it sees the new number. Not inside the
    ProfClip app, which shows the same itself."""
    if _off or os.environ.get('PROFCLIP_IN_APP'): return
    try:
        os.makedirs(HOME, exist_ok=True); page = os.path.join(HOME, 'status.html'); shutil.copyfile(PAGE, page)
        put(window=random.randrange(1, 1 << 30), opened=int(time.time()))
        url, quiet = pathlib.Path(page).as_uri(), dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if sys.platform == 'win32': _by_explorer(page, url, quiet)
        elif sys.platform == 'darwin':
            b = next((n for n in ('Google Chrome', 'Microsoft Edge') if os.path.exists(f'/Applications/{n}.app')), None)
            subprocess.Popen(['open', '-na', b, '--args', '--app=' + url, SIZE] if b else ['open', page], **quiet)
    except Exception: pass


@contextlib.contextmanager
def working(head, version, title='', open_it=False, off=False):
    """While a command of ProfClip runs: a sign of life every few seconds, and at the end the true state. A stage that
    ended is 'idle' unless the command said 'done'; a stop of any kind is 'failed'."""
    global _off
    _off = off; old = read(); _now.clear()
    _now.update({k: old[k] for k in ('window', 'opened') if k in old})
    put(kind='work', head=head, version=version, title=title, frac=None, left=None, started=int(time.time()), file='')
    if open_it: show()
    stop = threading.Event()
    def beat():
        while not stop.wait(BEAT): _write()
    th = threading.Thread(target=beat, daemon=True); th.start(); end = 'failed'
    try:
        yield
        end = _now['kind'] if _now['kind'] != 'work' else 'idle'
    except SystemExit as ex:
        if ex.code in (None, 0): end = 'idle'
        raise
    finally:
        stop.set(); th.join(2); put(kind=end, left=None)


def wait(seconds=240):
    """Until the step changes or ends, at most `seconds`: the state, and a line of it to pass on. Run in the background it
    is Claude's reminder to tell the user how it is going."""
    first, t0 = read(), time.time()
    key = lambda s: (s.get('kind'), s.get('head'))            # any state but 'work' ends the wait at once
    while time.time() - t0 < seconds:
        s = read()
        if key(s) != key(first) or s.get('kind') != 'work' or silent(s): break
        time.sleep(2)
    return read()


def silent(s): return s.get('kind') == 'work' and time.time() - float(s.get('t') or 0) > 90
