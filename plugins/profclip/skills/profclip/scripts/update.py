#!/usr/bin/env python3
"""ProfClip and git: the first and the last step of every edit. Standard library only, so it runs before the setup.

    python update.py check                     get the newest ProfClip from git; prints which copy to work with
    python update.py lesson FOLDER FILE.md     send what this edit taught (FILE.md: "# title" + text) for approval
    python update.py connect                   one time, for whoever has access: sign in to GitHub in the browser

`check` never fails silently: `verified` is true only if git itself answered just now. The installed copy is not
touched. Every version from git gets its own folder, so an edit that is already running keeps its files.

A lesson never goes into main by itself. It becomes a branch and a pull request, and reaches lecturers after the merge.
What can't be sent (no access, no network) waits on this computer and is tried again at the next check.

Everything is kept in ~/.profclip: repo.git, versions/<commit>, lessons (waiting), state.json.
"""
import argparse, hashlib, io, json, os, re, shutil, subprocess, sys, tarfile, tempfile, time, urllib.error, urllib.request, zipfile
import net
for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

PUBLIC, SOURCE = 'GIDFREE/profclip-skill', 'GIDFREE/profclip'   # what lecturers get; where it is developed (private, lessons go there)
URL = os.environ.get('PROFCLIP_GIT_URL') or f'https://github.com/{PUBLIC}.git'
ZIP = os.environ.get('PROFCLIP_ZIP_URL') or f'https://codeload.github.com/{PUBLIC}/zip/refs/heads/main'
SOURCE_URL = os.environ.get('PROFCLIP_SOURCE_URL') or f'https://github.com/{SOURCE}.git'
SKILL = 'plugins/profclip/skills/profclip'                # the skill inside the repository
LESSONS = 'references/lessons'
HOME = os.environ.get('PROFCLIP_HOME') or os.path.join(os.path.expanduser('~'), '.profclip')
REPO, COPIES, WAITING, STATE = (os.path.join(HOME, n) for n in ('repo.git', 'versions', 'lessons', 'state.json'))
INSTALLED = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF, SOURCE_REF = 'refs/profclip/main', 'refs/profclip/source'
KEEP = 5                                                   # versions kept on the computer


class GitError(Exception): pass


def git(*args, interactive=False, timeout=90, data=None, env=None, text=True):
    e = dict(os.environ, LC_ALL='C', **(env or {}))
    if not interactive: e.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', GIT_ASKPASS='')   # never wait for a password
    try: p = subprocess.run(['git', *args], input=data, capture_output=True, timeout=timeout, env=e)
    except FileNotFoundError: raise GitError('no git')
    except subprocess.TimeoutExpired: raise GitError('timeout')
    if p.returncode: raise GitError(p.stderr.decode('utf-8', 'replace').strip()[-600:] or 'git failed')
    return p.stdout.decode('utf-8', 'replace').strip() if text else p.stdout


def remote(*args, **kw):
    """A git command that talks to GitHub: with the computer's own sign-in, else with the sign-in of the gh tool."""
    try: return git('-C', REPO, *args, **kw)
    except GitError as first:
        if str(first) in ('no git', 'timeout') or not shutil.which('gh'): raise
        try: return git('-C', REPO, '-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential', *args, **kw)
        except GitError: raise first


def version_of(skill):
    try: m = re.search(r"^VERSION = '([^']+)'", open(os.path.join(skill, 'scripts', 'project.py'), encoding='utf-8').read(), re.M)
    except OSError: return None
    return m.group(1) if m else None


def key(v): return tuple(int(x) for x in re.findall(r'\d+', v or '')) or (0,)


def reason_of(msg):
    m = msg.lower()
    if m == 'no git': return 'no_git'
    if 'tunnel' in m or 'proxy' in m: return 'no_network'      # the network refused, not GitHub
    if any(s in m for s in ('not found', 'could not read username', 'authentication failed', 'access denied', ' 401', ' 403', ' 404')): return 'no_access'
    return 'no_network'


def install_copy(sha, unpack):
    """Puts one commit's skill in versions/<sha>; unpack(dir) writes the repository's files into dir."""
    dest = os.path.join(COPIES, sha)
    if not version_of(dest):
        os.makedirs(COPIES, exist_ok=True); tmp = tempfile.mkdtemp(prefix='tmp-', dir=COPIES)
        try:
            unpack(tmp); src = os.path.join(tmp, *SKILL.split('/'))
            if not version_of(src) or not os.path.exists(os.path.join(src, 'SKILL.md')): raise GitError('main holds no complete ProfClip')
            shutil.rmtree(dest, ignore_errors=True); os.replace(src, dest)
        finally: shutil.rmtree(tmp, ignore_errors=True)
    os.utime(dest)
    return dest


def copies():
    """ProfClip copies that came from git, the last one used first."""
    try: ds = [os.path.join(COPIES, n) for n in os.listdir(COPIES) if not n.startswith('tmp-')]
    except OSError: return []
    return sorted((d for d in ds if version_of(d)), key=os.path.getmtime, reverse=True)


def fetch(url, ref, interactive=False):
    if not os.path.isdir(os.path.join(REPO, 'objects')):
        os.makedirs(HOME, exist_ok=True); git('init', '-q', '--bare', REPO)
    remote('fetch', '-q', '--depth', '1', '--no-tags', url, f'+refs/heads/main:{ref}', interactive=interactive, timeout=300 if interactive else 90)
    return git('-C', REPO, 'rev-parse', ref)


def from_git(url, ref):
    sha = fetch(url, ref)
    def unpack(d):
        with tarfile.open(fileobj=io.BytesIO(git('-C', REPO, 'archive', '--format=tar', sha, SKILL, text=False))) as t:
            t.extractall(d, **({'filter': 'data'} if hasattr(tarfile, 'data_filter') else {}))
    return install_copy(sha, unpack)


def from_web():
    """The public repository without git on the computer."""
    with net.urlopen(ZIP, timeout=60) as r: z = zipfile.ZipFile(io.BytesIO(r.read()))
    sha = z.comment.decode('ascii', 'replace')              # GitHub writes the commit here
    if not re.fullmatch(r'[0-9a-f]{40}', sha): raise GitError('unexpected download')
    root = z.namelist()[0].split('/')[0]
    def unpack(d):
        z.extractall(d, [n for n in z.namelist() if n.startswith(f'{root}/{SKILL}/')])
        for n in os.listdir(os.path.join(d, root)): os.replace(os.path.join(d, root, n), os.path.join(d, n))
    return install_copy(sha, unpack)


def newest():
    """(folder of the newest version from git, None) or (None, why not)."""
    try: return from_git(URL, REF), None
    except (GitError, OSError, tarfile.TarError) as e: why, detail = reason_of(str(e)), str(e)
    try: return from_web(), None
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404) and why == 'no_network': why = 'no_access'
    except (GitError, OSError, zipfile.BadZipFile): pass
    try: return from_git(SOURCE_URL, SOURCE_REF), None      # whoever develops ProfClip, if the public one is unreachable
    except (GitError, OSError, tarfile.TarError): return None, (why, detail)


WHY = dict(no_access='המאגר של ProfClip ב-GitHub לא נגיש מהמחשב הזה', no_network='לא הצלחתי להגיע ל-GitHub',
           no_git='אין Git במחשב הזה וגם ההורדה מהמאגר לא הצליחה')


def cmd_check():
    v = version_of(INSTALLED) or ''
    if v.endswith('-test'):                                    # a build handed out for a trial is what is being tried: git has nothing for it
        state = dict(verified=True, reason='test_build', version=v, commit=None, checked=int(time.time()))
        os.makedirs(HOME, exist_ok=True)
        with open(STATE, 'w', encoding='utf-8') as f: json.dump(state, f)
        print(json.dumps(dict(state, installed=v, skill_dir=INSTALLED, line=f'גרסת ניסיון {v}.', detail=None, lessons=[], lessons_sent=[], lessons_waiting=0), ensure_ascii=False, indent=1)); return
    got, fail = newest(); mine = version_of(INSTALLED)
    options = [INSTALLED] + ([got] if got else copies()[:1])
    use = max(options, key=lambda d: (key(version_of(d)), d != INSTALLED))     # the same number: the copy from git
    v = version_of(use)
    if got:
        if use == INSTALLED and use != got: line = f'הגרסה המותקנת ({v}) חדשה מזו שב-Git ({version_of(got)}). עובד עם המותקנת.'
        elif key(v) > key(mine): line = f'נמצאה ב-Git גרסה חדשה: {v} (מותקנת: {mine}). עובד עם החדשה.'
        else: line = f'בדקתי ב-Git: גרסה {v} היא החדשה ביותר.'
    else: line = f'לא הצלחתי לבדוק אם יש גרסה חדשה: {WHY[fail[0]]}. עובד עם גרסה {v}, וייתכן שהיא לא האחרונה.'
    sent = send_waiting()
    if got:
        for d in copies()[KEEP:]:
            if d not in (use, INSTALLED): shutil.rmtree(d, ignore_errors=True)
    state = dict(verified=bool(got), reason=fail[0] if fail else None, version=v, commit=os.path.basename(use) if use != INSTALLED else None,
                 checked=int(time.time()))
    os.makedirs(HOME, exist_ok=True)
    with open(STATE, 'w', encoding='utf-8') as f: json.dump(state, f)
    ld = os.path.join(use, *LESSONS.split('/'))
    res = dict(state, installed=mine, skill_dir=use, line=line, detail=fail[1] if fail else None,
               lessons=[os.path.join(ld, n) for n in sorted(os.listdir(ld)) if n.endswith('.md') and n != 'README.md'] if os.path.isdir(ld) else [],
               lessons_sent=sent, lessons_waiting=len(waiting()))
    print(json.dumps(res, ensure_ascii=False, indent=1))


# ---------- lessons ----------
def waiting():
    try: return sorted(os.path.join(WAITING, n) for n in os.listdir(WAITING) if n.endswith('.md'))
    except OSError: return []


def private_words(folder):
    """What identifies this lecture or lecturer and must not be in a lesson."""
    st = {}
    for p in (os.path.join(folder, 'ProfClip', 'הגדרות.json'), os.path.join(folder, 'profclip.json')):
        if os.path.exists(p):
            with open(p, encoding='utf-8-sig') as f: st = json.load(f)
            break
    words = [st.get(k) or '' for k in ('title', 'subtitle', 'lecturer', 'course')] + [os.path.basename(os.path.abspath(folder))]
    words += [w for w in re.split(r'\s+', st.get('lecturer') or '') if not re.fullmatch(r'(ד["״\']?ר|פרופ[\'׳]?|מר|גב[\'׳]?|dr\.?|prof\.?)', w, re.I)]
    return sorted({w.strip() for w in words if len(w.strip()) >= 3})


def problems_in(text, folder):
    out = [f'mentions "{w}"' for w in private_words(folder) if re.search(r'(?<!\w)[ובלמהשכ]{0,2}' + re.escape(w) + r'(?!\w)', text, re.I)]
    if re.search(r'[\w.+-]+@[\w-]+\.\w', text): out.append('has an e-mail address')
    if re.search(r'[A-Za-z]:\\|/Users/|/home/', text): out.append('has a path on this computer')
    if not re.match(r'# \S', text): out.append('must start with "# title"')
    if len(text) > 3000: out.append('is too long: one lesson, up to 3000 characters')
    return out


def send(path):
    """One lesson -> a branch with one new file, and a pull request. Returns its address."""
    text = open(path, encoding='utf-8').read(); name = os.path.basename(path); branch = 'lesson/' + name[:-3]
    title = text.splitlines()[0][2:].strip()
    fd, index = tempfile.mkstemp(dir=HOME); os.close(fd); os.remove(index)
    env = dict(GIT_INDEX_FILE=index, GIT_AUTHOR_NAME='ProfClip', GIT_AUTHOR_EMAIL='lessons@profclip.invalid',
               GIT_COMMITTER_NAME='ProfClip', GIT_COMMITTER_EMAIL='lessons@profclip.invalid')
    try:
        blob = git('-C', REPO, 'hash-object', '-w', '--stdin', data=text.encode('utf-8'))
        git('-C', REPO, 'read-tree', SOURCE_REF, env=env)
        git('-C', REPO, 'update-index', '--add', '--cacheinfo', f'100644,{blob},{SKILL}/{LESSONS}/{name}', env=env)
        tree = git('-C', REPO, 'write-tree', env=env)
        commit = git('-C', REPO, 'commit-tree', tree, '-p', SOURCE_REF, data=f'Lesson: {title}\n'.encode('utf-8'), env=env)
    finally:
        if os.path.exists(index): os.remove(index)
    if not remote('ls-remote', SOURCE_URL, f'refs/heads/{branch}'): remote('push', '-q', SOURCE_URL, f'{commit}:refs/heads/{branch}')
    if shutil.which('gh'):
        body = f'לקח מעריכה עם ProfClip. מגיע למרצים רק אחרי מיזוג.\n\n{text}'
        try:
            p = subprocess.run(['gh', 'api', f'repos/{SOURCE}/pulls', '-f', f'title=לקח מעריכה: {title}', '-f', f'head={branch}', '-f', 'base=main',
                                '-f', f'body={body}', '--jq', '.html_url'], capture_output=True, timeout=60)
            if p.returncode == 0: return p.stdout.decode('utf-8', 'replace').strip()
        except (OSError, subprocess.TimeoutExpired): pass
    return f'https://github.com/{SOURCE}/compare/main...{branch}?expand=1'       # the page where the pull request is opened


def send_waiting():
    sent = []
    if not waiting(): return sent
    try: fetch(SOURCE_URL, SOURCE_REF)
    except (GitError, OSError): return sent                 # no access to the private repository: they stay here
    for p in waiting():
        try: sent.append(send(p)); os.remove(p)
        except (GitError, OSError): break                   # stays for next time
    return sent


def cmd_lesson(folder, path):
    with open(path, encoding='utf-8-sig') as f: text = f.read().strip() + '\n'
    bad = problems_in(text, folder)
    if bad:
        print(json.dumps(dict(sent=[], refused=bad), ensure_ascii=False, indent=1)); sys.exit(1)
    os.makedirs(WAITING, exist_ok=True)
    name = f"{time.strftime('%Y-%m-%d')}-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]}.md"
    with open(os.path.join(WAITING, name), 'w', encoding='utf-8', newline='\n') as f: f.write(text)
    trial = (version_of(INSTALLED) or '').endswith('-test')
    sent = [] if trial else send_waiting(); left = len(waiting())
    line = 'הלקח נשמר במחשב הזה.' if trial else 'הלקח נשלח ל-Git ומחכה לאישור.' if not left else \
        'הלקח נשמר במחשב הזה ולא נשלח ל-Git: אין מכאן חיבור למאגר עם הרשאת כתיבה. אנסה שוב בעריכה הבאה.'
    print(json.dumps(dict(sent=sent, waiting=left, line=line), ensure_ascii=False, indent=1))


def last_check(hours=24):
    """For the edit's report: was git checked before this edit, and what came out."""
    try:
        with open(STATE, encoding='utf-8') as f: s = json.load(f)
    except (OSError, ValueError): return dict(verified=False, reason='not_checked')
    return s if time.time() - s.get('checked', 0) < hours * 3600 else dict(verified=False, reason='not_checked')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('check'); sub.add_parser('connect')
    p = sub.add_parser('lesson'); p.add_argument('folder'); p.add_argument('file')
    a = ap.parse_args()
    if a.cmd == 'lesson': cmd_lesson(a.folder, a.file)
    else:
        if a.cmd == 'connect':
            try: fetch(SOURCE_URL, SOURCE_REF, interactive=True)
            except (GitError, OSError) as e: print(json.dumps(dict(connected=False, detail=str(e)), ensure_ascii=False)); sys.exit(1)
        cmd_check()
