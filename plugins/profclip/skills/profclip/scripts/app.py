#!/usr/bin/env python3
"""The ProfClip app: the one place where the lecturer (or the editor) works with ProfClip.

    python project.py app [FOLDER]

A page on this computer only (127.0.0.1), opened as its own window. Pick the folder from the studio, write to Claude in
Hebrew in the box, and everything happens there: Claude's answers, the questions it stops for (with buttons), the
pictures to check (framing, green screen, graphics), the progress of the long steps and the finished film.

Behind it runs Claude Code (installed by the setup, signed in once with the user's Claude account) in the chosen folder,
with this skill. Every message goes to the same conversation; it goes on after the app is closed and opened again.
Nothing is uploaded except what Claude Code itself sends to Claude, as in the desktop app."""
import json, mimetypes, os, queue, re, shutil, subprocess, sys, threading, time, uuid, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote

HERE = os.path.dirname(os.path.abspath(__file__)); SKILL = os.path.dirname(HERE)
PAGE = os.path.join(SKILL, 'assets', 'app', 'index.html')
sys.path.insert(0, HERE)
import project, window

TOOLS = 'Bash PowerShell Read Write Edit Glob Grep WebFetch TodoWrite'   # on Windows Claude Code runs commands with PowerShell
RULES = """You are running inside the ProfClip app, not in a chat window. The person types to you in the app's box.
Every word you write is shown to a lecturer, who may not read English: write ONLY in Hebrew (file names, ProfClip and
Claude may stay as they are). Never write notes to yourself or about your own steps ("reading SKILL.md", "skill_dir
differs"): work silently and tell the lecturer only what they need to know or decide.
For every request about the footage in this folder, use the profclip skill and follow its SKILL.md exactly.
Answer in Hebrew, short and plain. The app already shows progress and the ProfClip window, so do not open the
ProfClip status window and do not paste progress lines again and again: one line when a long step starts and the
result when it ends. Every picture you Read (framing, green check, graphics stills) is shown to the person in the app
beside your message, so Read each picture you want them to see and refer to it in words ("בתמונה שמימין").
When you ask a question that has a few short answers, end the message with a line of the answers in this exact form:
[[תשובות: כן, מאשר | לא, יש לי הערות]]  (two to four answers; the app turns them into buttons)."""


def claude_exe():
    p = shutil.which('claude')
    if p: return p
    for c in (os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude.exe'), os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude')):
        if os.path.exists(c): return c
    return None


class Chat:
    """One Claude Code conversation for one folder, kept open while the app runs."""
    def __init__(self):
        self.folder = None; self.proc = None; self.events = []; self.cond = threading.Condition(); self.busy = False
        self.pictures = []; self.film = None; self.lock = threading.Lock(); self.last = self.waiting = None; self.asked_login = False

    def emit(self, **e):
        with self.cond:
            e['n'] = len(self.events); self.events.append(e); self.cond.notify_all()

    def session_file(self): return os.path.join(project.pc(self.folder, project.WORK), 'app_session.json')

    def open(self, folder):
        self.close(); self.folder = os.path.abspath(folder); project.migrate(self.folder)
        self.events, self.pictures, self.film = [], [], None
        old = []
        try:
            s = json.load(open(self.session_file(), encoding='utf-8')); old = s.get('log', [])
        except Exception: s = {}
        for e in old[-200:]: self.emit(**{k: v for k, v in e.items() if k != 'n'})
        self.pictures = s.get('pictures', [])[-40:]; self.film = s.get('film')
        w = project.pc(self.folder, project.WORK)
        for p in (os.path.join(w, 'framing.jpg'), os.path.join(w, 'green', 'green_check.jpg')):   # checks made before
            if os.path.isfile(p) and p not in self.pictures: self.pictures.append(p); self.emit(kind='picture', path=p, name=os.path.basename(p))
        self.sid = s.get('session'); self.emit(kind='folder', folder=self.folder, name=os.path.basename(self.folder))

    def save(self):
        try:
            log = [e for e in self.events if e['kind'] in ('me', 'claude', 'picture', 'film', 'note')][-300:]
            json.dump(dict(session=self.sid, log=log, pictures=self.pictures, film=self.film),
                      open(self.session_file(), 'w', encoding='utf-8'), ensure_ascii=False)
        except Exception: pass

    def start(self):
        exe = claude_exe()
        if not exe: self.emit(kind='error', text='Claude Code לא מותקן במחשב הזה. צריך להריץ שוב את התקנת ProfClip.'); return False
        new = not self.sid
        if new: self.sid = str(uuid.uuid4())
        cmd = [exe, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
               '--permission-mode', 'acceptEdits', '--allowedTools', TOOLS, '--add-dir', SKILL,
               '--append-system-prompt', RULES] + (['--session-id', self.sid] if new else ['--resume', self.sid])
        env = dict(os.environ, PROFCLIP_IN_APP='1', PYTHONIOENCODING='utf-8')
        flags = dict(creationflags=0x08000000) if sys.platform == 'win32' else {}    # no black console window
        self.proc = subprocess.Popen(cmd, cwd=self.folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env=env, text=True, encoding='utf-8', errors='replace', bufsize=1, **flags)
        threading.Thread(target=self.read, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self.read_err, args=(self.proc,), daemon=True).start()
        return True

    def send(self, text, again=False):
        with self.lock:
            if not self.folder: return
            if not self.proc or self.proc.poll() is not None:
                if not self.start(): return
            self.last = text
            if not again: self.emit(kind='me', text=text)
            self.busy = True; self.emit(kind='busy', on=True)
            msg = dict(type='user', message=dict(role='user', content=[dict(type='text', text=text)]))
            try: self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + '\n'); self.proc.stdin.flush()
            except Exception as ex: self.emit(kind='error', text=f'Claude לא עונה ({ex}). נסו שוב.'); self.proc = None
            self.save()

    def read(self, proc):
        for line in proc.stdout:
            try: m = json.loads(line)
            except ValueError: continue
            t = m.get('type')
            if t == 'assistant':
                for c in (m.get('message') or {}).get('content') or []:
                    if c.get('type') == 'text' and c['text'].strip(): self.say(c['text'])
                    elif c.get('type') == 'tool_use': self.tool(c.get('name'), c.get('input') or {})
            elif t == 'result':
                self.busy = False; self.emit(kind='busy', on=False)
                if m.get('is_error') or m.get('subtype', 'success') != 'success':
                    txt = str(m.get('result') or m.get('subtype') or '')
                    if re.search(r'log(ged)? ?in|auth|api key|credential', txt, re.I):
                        self.login_needed()
                    else: self.emit(kind='error', text='העבודה נעצרה: ' + txt[:300])
                self.save()
        self.busy = False; self.emit(kind='busy', on=False)

    def read_err(self, proc):
        tail = []
        for line in proc.stderr: tail = (tail + [line.strip()])[-5:]
        if proc.returncode not in (0, None) and any(tail):
            txt = ' '.join(tail)
            if re.search(r'log(ged)? ?in|auth|api key|credential', txt, re.I): self.login_needed()
            else: self.emit(kind='error', text='Claude נעצר: ' + txt[-300:])

    def login_needed(self):
        if self.waiting is None: self.waiting = self.last
        if not self.asked_login: self.asked_login = True; self.emit(kind='login', text=LOGIN)

    def say(self, text):
        if re.match(r'\s*(not logged in|invalid api key|please run /login)', text, re.I): self.login_needed(); return
        if not re.search(r'[\u0590-\u05FF]', text) and len(text) < 400 and not re.search(r'\[\[', text): return   # a note to itself, in English
        m = re.search(r'\[\[\s*תשובות\s*:\s*(.+?)\]\]', text)
        answers = [a.strip() for a in m.group(1).split('|') if a.strip()][:4] if m else []
        if m: text = (text[:m.start()] + text[m.end():]).strip()
        for f in re.findall(r'[A-Za-z]:\\[^\n`"<>|*?]+?\.mp4|/[^\n`"<>|*?]+?\.mp4', text):
            if os.path.isfile(f.strip()): self.set_film(f.strip())
        self.emit(kind='claude', text=text, answers=answers); self.save()

    def tool(self, name, inp):
        if name == 'Read':
            p = inp.get('file_path') or ''
            if re.search(r'\.(jpe?g|png|webp)$', p, re.I) and os.path.isfile(p):
                self.pictures.append(p); self.emit(kind='picture', path=p, name=os.path.basename(p))
        elif name == 'Bash':
            c = inp.get('command') or ''
            m = re.search(r'project\.py\s+(\w+)', c)
            if m and m.group(1) not in ('wait', 'waiting', 'status'):
                self.emit(kind='step', text=project.DOING.get(m.group(1), m.group(1)))

    def set_film(self, f):
        if f != self.film: self.film = f; self.emit(kind='film', path=f, name=os.path.basename(f))

    def close(self):
        if self.proc and self.proc.poll() is None:
            try: self.proc.stdin.close(); self.proc.terminate()
            except Exception: pass
        self.proc = None


CHAT = Chat()


def allowed(path):
    """Files the page may show: inside the chosen folder or this skill, nothing else."""
    p = os.path.realpath(path)
    roots = [os.path.realpath(r) for r in (CHAT.folder, SKILL) if r]
    return any(p == r or p.startswith(r + os.sep) for r in roots) and os.path.isfile(p)


def pick_folder():
    code = ("import tkinter as tk\nfrom tkinter import filedialog\nr=tk.Tk(); r.withdraw(); r.attributes('-topmost',True)\n"
            "print(filedialog.askdirectory(title='התיקייה עם הצילומים מהאולפן'))")
    try:
        return subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, encoding='utf-8',
                              env=dict(os.environ, PYTHONIOENCODING='utf-8'), timeout=900).stdout.strip()
    except Exception: return ''


def logged_in():
    """True, False, or None when it cannot be told (no Claude Code, or an old one without "auth status")."""
    exe = claude_exe()
    if not exe: return None
    try:
        r = subprocess.run([exe, 'auth', 'status'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30,
                           stdin=subprocess.DEVNULL, **(dict(creationflags=0x08000000) if sys.platform == 'win32' else {}))
    except Exception: return None
    out = (r.stdout or '') + (r.stderr or '')
    if re.search(r'loggedIn"?\s*:\s*true', out, re.I): return True
    if re.search(r'loggedIn"?\s*:\s*false|not logged in', out, re.I): return False
    return None


def login():
    """Opens the sign-in page in the browser, then watches until the person is signed in, and sends again what waited."""
    exe = claude_exe()
    if not exe: return
    subprocess.Popen([exe, 'auth', 'login'], stdin=subprocess.DEVNULL,
                     **(dict(creationflags=0x08000000) if sys.platform == 'win32' else {}))
    def watch():
        for _ in range(200):                                  # up to 10 minutes
            time.sleep(3)
            if logged_in():
                CHAT.emit(kind='note', text='מחוברים לחשבון Claude. מעכשיו זה לא יידרש שוב במחשב הזה.')
                CHAT.asked_login = False
                if CHAT.waiting:
                    t, CHAT.waiting = CHAT.waiting, None
                    if CHAT.proc and CHAT.proc.poll() is None: CHAT.proc.kill()
                    CHAT.proc = None; CHAT.send(t, again=True)
                return
    threading.Thread(target=watch, daemon=True).start()


def check_login():
    if logged_in() is False: CHAT.asked_login = False; CHAT.login_needed()


LOGIN = ('פעם אחת בלבד במחשב הזה: מתחברים לחשבון Claude. בלחיצה על הכפתור נפתח דפדפן. נכנסים בו עם החשבון שבו משתמשים '
         'ב-Claude (למשל Continue with Google, עם חשבון האוניברסיטה) ולוחצים Authorize. אחרי זה ProfClip ממשיך לבד.')


def state():
    s = window.read()
    return dict(folder=CHAT.folder, name=os.path.basename(CHAT.folder or ''), busy=CHAT.busy, version=project.VERSION,
                progress={k: s.get(k) for k in ('kind', 'head', 'frac', 'left', 'file', 't')}, film=CHAT.film,
                pictures=CHAT.pictures[-12:], claude=bool(claude_exe()))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def js(self, o, code=200):
        b = json.dumps(o, ensure_ascii=False).encode('utf-8'); self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8'); self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store'); self.end_headers(); self.wfile.write(b)

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        try: return json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        except ValueError: return {}

    def local(self):                                          # only this computer's own page may call the app
        o = self.headers.get('Origin')
        return not o or re.match(r'^http://(127\.0\.0\.1|localhost):\d+$', o)

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == '/':
            b = open(PAGE, 'rb').read(); self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Content-Length', str(len(b)))
            self.end_headers(); self.wfile.write(b)
        elif u.path == '/logo.png': self.file(os.path.join(SKILL, 'brands', 'tau', 'logos', 'he_en_on_light.png'))
        elif u.path == '/api/state': self.js(state())
        elif u.path == '/api/events':
            since = int((q.get('since') or ['0'])[0])
            with CHAT.cond:
                if len(CHAT.events) <= since: CHAT.cond.wait(25)
                ev = CHAT.events[since:]
            self.js(dict(events=ev, next=since + len(ev)))
        elif u.path == '/file':
            p = unquote((q.get('path') or [''])[0])
            if allowed(p): self.file(p)
            else: self.send_error(404)
        else: self.send_error(404)

    def file(self, path):
        size = os.path.getsize(path); ctype = mimetypes.guess_type(path)[0] or 'application/octet-stream'
        m = re.match(r'bytes=(\d*)-(\d*)', self.headers.get('Range') or ''); start, end = 0, size - 1
        if m:
            if m.group(1): start = int(m.group(1))
            if m.group(2): end = int(m.group(2))
        end = min(end, size - 1)
        self.send_response(206 if m else 200); self.send_header('Content-Type', ctype); self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        if m: self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        with open(path, 'rb') as f:
            f.seek(start); left = end - start + 1
            try:
                while left > 0:
                    b = f.read(min(1 << 20, left))
                    if not b: break
                    self.wfile.write(b); left -= len(b)
            except (BrokenPipeError, ConnectionResetError): pass

    def do_POST(self):
        if not self.local(): return self.send_error(403)
        u = urlparse(self.path); b = self.body()
        if u.path == '/api/folder':
            f = b.get('folder') or pick_folder()
            if f and os.path.isdir(f): CHAT.open(f); threading.Thread(target=check_login, daemon=True).start(); self.js(dict(ok=True, folder=CHAT.folder))
            else: self.js(dict(ok=False))
        elif u.path == '/api/send':
            t = (b.get('text') or '').strip()
            if t: threading.Thread(target=CHAT.send, args=(t,), daemon=True).start()
            self.js(dict(ok=bool(t)))
        elif u.path == '/api/login': login(); self.js(dict(ok=True))
        elif u.path == '/api/show':
            if CHAT.film: window.reveal(CHAT.film)
            elif CHAT.folder: window.reveal(CHAT.folder)
            self.js(dict(ok=True))
        else: self.send_error(404)


def open_window(url):
    """Its own window (Edge or Chrome in app mode), else the usual browser."""
    env = os.environ.get
    if sys.platform == 'win32':
        for v in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
            for n in (('Microsoft', 'Edge', 'Application', 'msedge.exe'), ('Google', 'Chrome', 'Application', 'chrome.exe')):
                p = os.path.join(env(v) or '', *n)
                if env(v) and os.path.exists(p):
                    subprocess.Popen([p, f'--app={url}', '--window-size=1280,860', '--no-first-run']); return
    elif sys.platform == 'darwin':
        b = next((n for n in ('Google Chrome', 'Microsoft Edge') if os.path.exists(f'/Applications/{n}.app')), None)
        if b: subprocess.Popen(['open', '-na', b, '--args', f'--app={url}', '--window-size=1280,860']); return
    webbrowser.open(url)


def main(folder=None, port=None, no_window=False):
    srv = ThreadingHTTPServer(('127.0.0.1', int(port if port is not None else os.environ.get('PROFCLIP_APP_PORT') or 0)), H)
    url = f'http://127.0.0.1:{srv.server_address[1]}/'
    if folder and os.path.isdir(folder): CHAT.open(folder); threading.Thread(target=check_login, daemon=True).start()
    print('ProfClip app:', url, flush=True)
    if not no_window: open_window(url)
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
    finally: CHAT.close()


if __name__ == '__main__':
    a = [x for x in sys.argv[1:] if not x.startswith('--')]
    main(a[0] if a else None, None, '--no-window' in sys.argv)
