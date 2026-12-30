#!/usr/bin/env python3
"""ProfClip for a lecturer's folder: the entry point the Claude skill uses.

    python project.py check                  is this computer ready (packages, ffmpeg, model, a browser for the cards)
    python project.py status     FOLDER      what is in the folder, the settings, the plan, the last result (JSON)
    python project.py transcript FOLDER      the transcript with times (transcribes first if needed)
    python project.py framing    FOLDER      how the lecturer will be framed (a picture), to check before the long steps
    python project.py app        [FOLDER]    the ProfClip app: one window for the whole work, with Claude inside it
    python project.py green      FOLDER      the green-screen check (a picture); --auto tries adjustments, --approve after the lecturer saw it
    python project.py cuts       FOLDER      what sounds like a repeat, for the lecturer to approve before the edit
    python project.py slides     FOLDER      every slide as a picture, with what is said on it (to choose where to zoom in)
    python project.py cards      FOLDER      draw the content cards of the plan (only new / changed ones) + a still of each
    python project.py edit       FOLDER [--preview]   cards, edit and render
    python project.py styles     FOLDER      design styles of the university, best fit first for the faculty / course
    python project.py plan       FOLDER      the material for the teaching plan (sections, slide text, key terms) -> pedagogy.json
    python project.py qa         FOLDER      quality check of the last edit: academic, teaching, visual, accessibility
    python project.py show       FOLDER      opens the folder on the computer, with the finished film selected
    python project.py wait                   until the running step changes or ends (4 minutes at most): how it is going, in a line
    python project.py waiting    "what for" the window says that ProfClip waits for the user's answer
    python project.py archive    search "words" [--lang he] | fetch FOLDER TITLE   free pictures from Wikimedia Commons

What the lecturer sees in FOLDER afterwards - nothing else is added next to the footage:
    FOLDER/<title> - הרצאה ערוכה.mp4      the finished lecture (the latest version only)
    FOLDER/ProfClip/הגדרות.json          settings (Claude edits it from the lecturer's requests)
    FOLDER/ProfClip/גרסאות קודמות/       earlier versions of the finished lecture
    FOLDER/ProfClip/גרפיקות/             the plan of content cards (plan.json), the drawn cards, pictures for them
    FOLDER/ProfClip/עבודה/               transcript, renders, progress log, last result

What the lecturer may put in FOLDER (anything missing is fine):
    the studio footage (one or more videos, in name order) and the slides (.pdf or .pptx)
    references/  logo, background picture, intro / outro videos, music, brand files
    media/       their own material to show during the lecture: videos and pictures (also: חומרי גלם, raw, assets)
An older layout (profclip.json, profclip_out, lecture_final*.mp4 next to the footage) is moved into ProfClip by itself.

A vMix recording (the lecturer on green + a capture of the presentation screen, two files recorded together) is found by
itself: the screen recording is shown in the slide shots, in sync, instead of slide pictures. "screen_video" in the
settings: "" = find it, a file name = this one, "none" = do not use one (use the .pdf / .pptx instead).
"screen_offset": seconds, only when the automatic sync is wrong.
"""
import argparse, json, os, re, subprocess, sys, time, shutil, difflib
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import window
# Hebrew names and texts are printed: a Windows console with another code page would crash the edit at its last step
for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
# tools the Linux setup puts in ~/.local/bin are found without a new shell
os.environ['PATH'] = os.path.join(os.path.expanduser('~'), '.local', 'bin') + os.pathsep + os.environ.get('PATH', '')
if sys.platform == 'win32' and not (shutil.which('ffmpeg') and shutil.which('ffprobe')):    # and ffmpeg where winget or the setup puts it
    import glob
    _l = os.environ.get('LOCALAPPDATA', ''); _w = os.path.join(_l, 'Microsoft', 'WinGet')
    os.environ['PATH'] += ''.join(os.pathsep + d for d in [os.path.join(_w, 'Links')] + glob.glob(os.path.join(_w, 'Packages', 'Gyan.FFmpeg*', 'ffmpeg-*', 'bin'))
                                  + glob.glob(os.path.join(_l, 'ProfClip', 'ffmpeg-*', 'bin')))

VIDEO = ('.mp4', '.mov', '.mxf', '.mkv', '.m4v', '.avi')
IMAGE = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')
MEDIA_DIRS = ('media', 'חומרי גלם', 'raw', 'assets', 'broll', 'b-roll')
REF_DIRS = ('references', 'reference', 'brand', 'מיתוג')
OUT_NAME = 'lecture_final'                                # older layout
VERSION = '0.9.15'
PC, SETTINGS, VERSIONS, CARDS, WORK = 'ProfClip', 'הגדרות.json', 'גרסאות קודמות', 'גרפיקות', 'עבודה'
FINAL = 'הרצאה ערוכה'
ASSETS = os.path.join(os.path.dirname(HERE), 'assets')
LECTURER_BESIDE_CARD = dict(cx=.22)                      # where the lecturer stands in a card shot (centre x), waist up


def pc(folder, *sub):
    d = os.path.join(folder, PC, *sub); os.makedirs(d if not os.path.splitext(d)[1] else os.path.dirname(d), exist_ok=True); return d


def is_output(name):
    n = name.lower()
    return n.startswith(OUT_NAME) or (FINAL in name and n.endswith('.mp4'))

DEFAULTS = {
    "title": "",
    "lecturer": "",
    "faculty": "",
    "course": "",
    "university": "tau",
    "style": "dekanat",
    "name_tag": True,
    "captions": False,
    "caption_size": 1.0,
    "subtitle": "",
    "theme": {"dark": "", "accent": "", "cream": "", "background": "",
              "logo": "dekanat", "logo_corner": "tl", "logo_size": 0.15,
              "university_logo": "auto", "university_logo_corner": "tr", "university_logo_size": 0.12, "logo_language": ""},
    "cards": True,
    "designed_opening": True,
    "shot_style": "varied",
    "shots": [],
    "force_shots": [],
    "slides": "most",
    "max_upscale": 1.6,
    "inserts": [],
    "auto_inserts": True,
    "intro_video": "",
    "outro_video": "",
    "music": "",
    "loudness": -16,
    "screen_video": "",
    "screen_offset": None,
    "approve_cuts": [],
    "keep_cuts": [],
    "remove": [],
    "garbage": [],
    "person": [],
    "key": {},
    "status_window": True,                                # the small window with the logo that shows how the work is going
    "full_speed": False,
    "preview": False
}


# ---------- folder ----------
def natural(s): return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', s)]


def scan(folder):
    folder = os.path.abspath(folder)
    top = sorted(os.listdir(folder), key=natural)
    videos = [os.path.join(folder, f) for f in top if f.lower().endswith(VIDEO) and not is_output(f)
              and os.path.isfile(os.path.join(folder, f))]
    decks = [os.path.join(folder, f) for f in top if f.lower().endswith(('.pdf', '.pptx')) and not f.startswith('~$')]
    sub = {f.lower(): os.path.join(folder, f) for f in top if os.path.isdir(os.path.join(folder, f)) and f != PC}
    media_dir = next((sub[d] for d in MEDIA_DIRS if d in sub), None)
    ref_dir = next((sub[d] for d in REF_DIRS if d in sub), None)
    media = [os.path.join(media_dir, f) for f in sorted(os.listdir(media_dir), key=natural)
             if f.lower().endswith(VIDEO + IMAGE)] if media_dir else []
    refs = sorted(os.listdir(ref_dir), key=natural) if ref_dir else []
    def ref(pred):
        f = next((f for f in refs if pred(f.lower())), None); return os.path.join(ref_dir, f) if f else ''
    found_refs = dict(
        logo=ref(lambda f: 'logo' in f and f.endswith(IMAGE)),
        background=ref(lambda f: ('background' in f or 'רקע' in f) and f.endswith(IMAGE)),
        intro_video=ref(lambda f: ('intro' in f or 'פתיח' in f) and f.endswith(VIDEO)),
        outro_video=ref(lambda f: ('outro' in f or 'סגיר' in f or 'סיום' in f) and f.endswith(VIDEO)),
        music=ref(lambda f: f.endswith(('.mp3', '.wav', '.m4a', '.aac'))),
        other=[os.path.join(ref_dir, f) for f in refs] if ref_dir else [])
    outputs = [f for f in top if FINAL in f and f.lower().endswith('.mp4')]
    return dict(folder=folder, videos=videos, deck=decks[0] if decks else '', other_decks=decks[1:], media=media,
                media_dir=media_dir or '', references=found_refs, outputs=outputs)


def migrate(folder):
    """Older layout -> ProfClip/. Moves only what ProfClip itself made; the lecturer's files stay where they are."""
    old_st = os.path.join(folder, 'profclip.json'); new_st = os.path.join(folder, PC, SETTINGS)
    if os.path.exists(old_st):
        if not os.path.exists(new_st): pc(folder); shutil.move(old_st, new_st)
        else: shutil.move(old_st, os.path.join(pc(folder, WORK), 'profclip.json (old layout)'))
    old_out = os.path.join(folder, 'profclip_out')
    if os.path.isdir(old_out):
        w = pc(folder, WORK)
        for f in os.listdir(old_out):
            if not os.path.exists(os.path.join(w, f)): shutil.move(os.path.join(old_out, f), os.path.join(w, f))
        shutil.rmtree(old_out, ignore_errors=True)
    old_cards, new_cards = os.path.join(folder, PC, 'כרטיסים'), os.path.join(folder, PC, CARDS)   # renamed in 0.9.11
    if os.path.isdir(old_cards) and not os.path.exists(new_cards):
        os.rename(old_cards, new_cards)
        plan = os.path.join(new_cards, 'plan.json')
        if os.path.exists(plan):
            t = open(plan, encoding='utf-8').read(); open(plan, 'w', encoding='utf-8').write(t.replace(f'{PC}/כרטיסים/', f'{PC}/{CARDS}/'))
    olds = sorted([f for f in os.listdir(folder) if f.startswith(OUT_NAME) and f.lower().endswith('.mp4')], key=natural)
    for f in olds:
        v = pc(folder, VERSIONS)
        if not os.path.exists(os.path.join(v, f)): shutil.move(os.path.join(folder, f), os.path.join(v, f))


def settings_path(folder): return os.path.join(pc(folder), SETTINGS)


# what ProfClip 0.1 and 0.2 wrote into every folder's settings by themselves (not anyone's choice)
OLD_LOOKS = [{"dark": "#0F1F3D", "accent": "#E8743B", "cream": "#F6F1E7", "background": "dekanat", "logo": "", "logo_corner": "tr", "logo_size": 0.11},
             {"dark": "#000000", "accent": "#00C0F3", "cream": "#F6F1E7", "background": "black"}]


def drop_old_look(user):
    """Settings from before 0.4 (no "style" in them): clear the values that are only an older version's defaults, so an
    old folder gets today's Dekanat look; whatever the lecturer did change stays."""
    th = user.get('theme')
    if 'style' in user or not isinstance(th, dict): return user
    return dict(user, theme={k: v for k, v in th.items() if not any(k in o and o[k] == v for o in OLD_LOOKS)})


def load_settings(folder, found=None):
    p = settings_path(folder)
    st = json.loads(json.dumps(DEFAULTS))
    if os.path.exists(p):
        user = json.load(open(p, encoding='utf-8'))
        user = drop_old_look(user)
        for k, v in user.items():
            if k == 'theme' and isinstance(v, dict): st['theme'].update(v)
            else: st[k] = v
    else:                                                    # first run: fill from what the folder has
        r = (found or scan(folder))['references']
        if r['logo']: st['theme']['logo'] = os.path.relpath(r['logo'], folder)
        if r['background']: st['theme']['background'] = os.path.relpath(r['background'], folder)
        for k in ('intro_video', 'outro_video', 'music'):
            if r[k]: st[k] = os.path.relpath(r[k], folder)
        json.dump(st, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    return st


def absp(folder, p): return '' if not p else (p if os.path.isabs(p) else os.path.join(folder, p))


def probe_dur(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path],
                       capture_output=True, text=True)
    try: return float(r.stdout.strip())
    except Exception: return 0.0


def split_screen(found, st, folder):
    """vMix pair: move the screen recording(s) out of the lecturer's videos into found['screen']."""
    import screen
    found['screen'], found['screen_note'] = [], ''
    want = st.get('screen_video') or ''
    if str(want).lower() in ('none', 'no', 'false', 'off', '0'): return found
    if want:
        p = absp(folder, want)
        if not os.path.isfile(p): found['screen_note'] = f'screen_video not found: {want}'; return found
        found['videos'] = [v for v in found['videos'] if os.path.normcase(os.path.abspath(v)) != os.path.normcase(os.path.abspath(p))]
        found['screen'] = [p]; found['screen_note'] = 'screen recording (from settings): ' + os.path.basename(p)
        return found
    out = pc(folder, WORK)
    lec, scr, note = screen.find_pair(found['videos'], os.path.join(out, 'screen_pair.json'))
    if scr: found['videos'], found['screen'], found['screen_note'] = lec, scr, note
    return found


def screen_source(found, out, src, st, say=None):
    """The screen recording joined like the lecturer's videos, and its sync offset (cached per pair)."""
    import screen
    if not found.get('screen'): return None
    p = joined_source(dict(videos=found['screen']), out, 'screen_joined') if len(found['screen']) > 1 else found['screen'][0]
    if st.get('screen_offset') not in (None, ''):
        return dict(path=p, offset=float(st['screen_offset']), sure=True, manual=True)
    cache = os.path.join(out, 'screen_sync.json'); sig = f'{os.path.basename(src)}:{os.path.getsize(src)}|{os.path.basename(p)}:{os.path.getsize(p)}'
    if os.path.exists(cache):
        c = json.load(open(cache, encoding='utf-8'))
        if c.get('sig') == sig: return dict(path=p, offset=c['offset'], sure=c['sure'])
    if say: say('sync', 0, 'lining up the screen recording with the lecturer')
    off, sure = screen.sync_offset(src, p)
    json.dump(dict(sig=sig, offset=off, sure=sure), open(cache, 'w', encoding='utf-8'))
    return dict(path=p, offset=off, sure=sure)


def joined_source(found, out, name='joined'):
    """One source file. Several videos (a second take file, say) are joined in name order; the take logic then keeps
    the last take of anything said twice."""
    v = found['videos']
    if not v: raise SystemExit('No video found in the folder.')
    if len(v) == 1: return v[0]
    sig = '|'.join(f'{os.path.basename(p)}:{os.path.getsize(p)}' for p in v)
    dst = os.path.join(out, name + '.mp4'); meta = os.path.join(out, name + '.txt')
    if os.path.exists(dst) and os.path.exists(meta) and open(meta, encoding='utf-8').read() == sig: return dst
    lst = os.path.join(out, name + '_list.txt')
    with open(lst, 'w', encoding='utf-8') as f:
        f.write(''.join("file '%s'\n" % p.replace('\\', '/').replace("'", "'\\''") for p in v))
    r = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', dst],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode:                                          # different formats: re-encode once
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-c:v', 'libx264', '-crf', '16',
                        '-preset', 'veryfast', '-c:a', 'pcm_s16le', dst.replace('.mp4', '.mov')], check=True)
        dst = dst.replace('.mp4', '.mov')
    os.remove(lst); open(meta, 'w', encoding='utf-8').write(sig)
    return dst


# ---------- placing the lecturer's material ----------
def _stems(t):
    import match
    return match.stems(t)


def find_phrase(cues, phrase, end=False, score=False):
    """Source time (score=True: and how well it fits, 0-1) where a phrase starts (or, end=True, the end of the transcript line where it ends). Fuzzy: the
    transcript wording may differ a little and the phrase may run across two lines. None if not found."""
    import takes
    want = takes.words(phrase)
    if not want: return (None, 0) if score else None
    best = (0, None)
    for i in range(len(cues)):
        span = [i] + ([i + 1] if i + 1 < len(cues) else [])
        for k in (1, 2):                                     # one transcript line, or two joined
            if k > len(span): continue
            idx = span[:k]; ws, owner = [], []
            for q in idx:
                w = takes.words(cues[q][2]); ws += w; owner += [(q, j, len(w)) for j in range(len(w))]
            sm = difflib.SequenceMatcher(None, ws, want, autojunk=False)
            blocks = [bl for bl in sm.get_matching_blocks() if bl.size]
            hit = sum(bl.size for bl in blocks) / len(want)
            if not blocks or hit <= best[0] + 1e-9: continue
            w0 = blocks[0].a if not end else blocks[-1].a + blocks[-1].size - 1
            q, j, n = owner[min(w0, len(owner) - 1)]
            a, b_, _ = cues[q]
            t = b_ if end else min(a + j / max(1, n) * (b_ - a), b_ - .2)
            best = (hit, t)
    t = best[1] if best[0] >= .6 else None
    return (t, best[0]) if score else t


def spoken_time(edl, phrase):
    """(edited time, None) of words the lecturer says, or (None, why not). Words said twice are taken where they stayed in
    the film. Words that were only in a part that was cut have no place: the moment after the cut talks of something else."""
    cues, segs = edl.get('cues') or [], edl['segs']
    def stays(a, b): return sum(max(0.0, min(b, s['b']) - max(a, s['a'])) for s in segs) >= .5 * (b - a)
    t, fit = find_phrase(cues, phrase, score=True)
    if t is None: return None, f'no place found: "{phrase}"'
    end = lambda t: min([c[1] for c in cues if c[0] <= t < c[1]] + [t + 3])
    if not stays(t, end(t)):
        t2, fit2 = find_phrase([c for c in cues if stays(c[0], c[1])], phrase, score=True)
        if t2 is None or fit2 < fit - .1 or not stays(t2, end(t2)): return None, f'said in a part that is not in the film: "{phrase}"'
        t = t2
    return src_to_edit(segs, t), None


def parse_time(v):
    if isinstance(v, (int, float)): return float(v)
    m = re.fullmatch(r'\s*(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)\s*', str(v))
    if m: return (int(m.group(1) or 0) * 3600) + int(m.group(2)) * 60 + float(m.group(3))
    try: return float(v)
    except Exception: return None


def src_to_edit(segs, t):
    acc = 0.0
    for sg in segs:
        if t < sg['a']: return acc                           # inside a cut: the next kept moment
        if t <= sg['b']: return acc + t - sg['a']
        acc += sg['b'] - sg['a']
    return acc


def opening_length(edl, st, folder):
    """Seconds before the lecture starts in the finished video (the lecturer's intro video, or our title card)."""
    iv = absp(folder, st.get('intro_video'))
    if iv and os.path.isfile(iv): return probe_dur(iv)
    return 5.0 if edl.get('title') and edl.get('intro', True) else 0.0


CARD_GAP, SLIDE_FIRST = 12.0, 8.0                            # with slides: seconds between two cards; a new slide alone on screen
MAX_WAIT = 8.0                                               # seconds a card may come after its words

def place_inserts(edl, st, found, folder, report, extra=()):
    segs = edl['segs']; total = sum(s['b'] - s['a'] for s in segs)
    opening = opening_length(edl, st, folder)
    items = [dict(x) for x in st.get('inserts') or []] + [dict(x) for x in extra]
    used = {os.path.normcase(os.path.abspath(absp(folder, x.get('file', '')))) for x in items}
    if st.get('auto_inserts', True):                         # material not placed by hand: match its file name to the speech
        for m in found['media']:
            if os.path.normcase(os.path.abspath(m)) in used: continue
            name = re.sub(r'[_\-.]+', ' ', os.path.splitext(os.path.basename(m))[0])
            items.append(dict(file=m, at=name, auto=True))
    placed, skipped = [], []
    for x in items:
        f = absp(folder, x.get('file', ''))
        if not os.path.isfile(f): skipped.append(dict(file=x.get('file'), why='file not found')); continue
        kind = 'image' if f.lower().endswith(IMAGE) else 'video'
        at = x.get('at')
        t = parse_time(at) if at is not None else None; why = 'no place found'
        if t is not None: t = max(0.0, t - opening)            # a time is read off the finished video
        if t is None and isinstance(at, str): t, why = spoken_time(edl, at)
        if t is None:
            skipped.append(dict(file=os.path.relpath(f, folder), card=x.get('card'), why='no place found for the file name' if x.get('auto') else why))
            continue
        if kind == 'image': d = float(x.get('seconds') or 6)
        else:
            avail = max(.5, probe_dur(f) - float(x.get('from', 0)))
            d = min(float(x.get('seconds') or min(avail, 12)), avail)
        credit = x.get('credit') or archive_credit(f)
        t0 = max(0.0, min(t, total - d - .2)); placed.append(dict(file=f, kind=kind, t0=t0, t1=t0 + d, **{k: x[k] for k in ('from', 'lecturer', 'card', 'bg') if k in x}, timed=parse_time(at) is not None,
                                                                  **({'credit': credit} if credit else {})))
    wait, placed = sorted(placed, key=lambda z: z['t0']), []
    new = [s['start'] for s in edl.get('slides') or [] if not s.get('empty')]
    for q in wait:                                           # never overlap: the later one waits, but not until the talk has moved on
        p = placed[-1] if placed else None
        if new and q.get('card') and not q.pop('timed', False):  # a card hides the slide: not a new one, and not card after card
            t = max(q['t0'], p['t1'] + CARD_GAP if p and p.get('card') else 0.0); d = q['t1'] - q['t0']
            for s in new:
                if s <= t < s + SLIDE_FIRST and s > 0: t = s + SLIDE_FIRST
                if t < s < t + d:
                    if s - t >= 5: d = s - t
                    else: t = s + SLIDE_FIRST
                elif 0 < s - (t + d) < 3: t = s - d                 # no second of the old slide between the card and the new one
            if t - q['t0'] > MAX_WAIT:
                skipped.append(dict(file=os.path.relpath(q['file'], folder), card=q['card'], why='the slide needs the screen when this is said (a new slide, or another card just before)')); continue
            q['t0'], q['t1'] = t, t + d
        q.pop('timed', None)
        if p and q['t0'] < p['t1'] + .5:
            gap = 0.0 if p.get('lecturer') and q.get('lecturer') else .5  # card after card: straight on, no flash between
            d = q['t1'] - q['t0']; late = p['t1'] + gap - q['t0']
            if late > MAX_WAIT:
                skipped.append(dict(file=os.path.relpath(q['file'], folder), card=q.get('card'),
                                    why=f"another card or picture is on screen for {late:.0f} s more when this is said: {p.get('card') or os.path.basename(p['file'])}")); continue
            q['t0'] = p['t1'] + gap; q['t1'] = q['t0'] + d
        placed.append(q)
    for p in placed:                                         # past the end: shorten it, and say so if nothing is left
        p['t1'] = min(p['t1'], total)
        if p['t1'] - p['t0'] < 1.5: skipped.append(dict(file=os.path.relpath(p['file'], folder), card=p.get('card'), why='no room left before the end'))
    placed = [p for p in placed if p['t1'] - p['t0'] >= 1.5]
    edl['inserts'] = placed
    report['inserts'] = [dict(file=os.path.relpath(p['file'], folder), card=p.get('card'), at=round(p['t0'] + opening, 1),
                              seconds=round(p['t1'] - p['t0'], 1), **({'credit': p['credit']} if p.get('credit') else {})) for p in placed]
    report['credits'] = [p['credit'] for p in placed if p.get('credit')]
    report['not_placed'] = skipped


def archive_credit(f):
    """The credit line saved beside a picture fetched from the archive (picture.jpg -> picture.jpg.json)."""
    try: return json.load(open(f + '.json', encoding='utf-8')).get('credit') or ''
    except Exception: return ''


def edit_time(edl, st, folder, at):
    """'at' (words the lecturer says, or a time in the finished video) -> seconds on the edited timeline, or None."""
    t = parse_time(at) if at is not None else None
    if t is not None: return max(0.0, t - opening_length(edl, st, folder))
    if isinstance(at, str):
        return spoken_time(edl, at)[0]
    return None


def place_forced_shots(edl, st, folder, report):
    """'force_shots': [{"at": words or time, "shot": "closeup", "seconds": 6}] -> edl['forced_shots'] (edited time)."""
    import compose
    out, bad = [], []
    for x in st.get('force_shots') or []:
        name = x.get('shot')
        if name not in compose.TALK_SHOTS and name not in compose.SLIDE_SHOTS: bad.append(dict(x, why='unknown shot')); continue
        t = edit_time(edl, st, folder, x.get('at'))
        if t is None: bad.append(dict(x, why='no place found')); continue
        area = x.get('area')
        if area and not (isinstance(area, list) and len(area) == 4 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in area) and min(area[2:]) > 0):
            bad.append(dict(x, why='area must be [x, y, width, height], parts of the slide from 0 to 1')); continue
        out.append(dict(t0=t, t1=t + float(x.get('seconds') or (10 if name == 'zoom' else 6)), shot=name, **({'area': area} if area and name == 'zoom' else {})))
    edl['forced_shots'] = out
    if bad: report['force_shots_not_placed'] = bad


def build_theme(st, folder, report, say=lambda *a: None):
    """The look of this video: the university's style, then the folder's own theme values on top; the university logo
    (fixed on every video), the course / faculty line and the name tag."""
    import brand
    b = brand.load(st.get('university') or 'tau')
    theme = dict(brand.style_theme(b, st.get('style')))
    for k, v in (st.get('theme') or {}).items():
        if v not in ('', None): theme[k] = v
    bg = theme.get('background') or 'clean'
    theme['background'] = (os.path.join(ASSETS, 'background_black.jpg') if bg == 'black' else 'dekanat' if bg == 'light'
                           else bg if bg in ('dekanat', 'city', 'clean') else absp(folder, bg))
    if b and b.get('font'): theme['font'] = b['font']
    lg = theme.get('logo') or ''
    if lg == 'dekanat': theme['logo'] = dekanat_logo(folder)      # white on dark, black on light: by what is behind it
    elif lg and lg != 'none': theme['logo'] = absp(folder, lg)
    else: theme['logo'] = ''
    ul = (st.get('theme') or {}).get('university_logo', 'auto')
    if ul == 'auto' and b:
        lang = theme.get('logo_language') or 'he'
        files = brand.logo_files(b, lang)
        if not files:
            say('edit', 0, 'downloading the university logo'); brand.fetch_logos(b, (lang,)); files = brand.logo_files(b, lang)
        if not files: report.setdefault('warnings', []).append('university logo not found and could not be downloaded: run brand.py logos, or put it in references/ and set theme.university_logo')
        theme['university_logo'] = files
    elif ul and ul != 'auto': theme['university_logo'] = absp(folder, ul)
    else: theme['university_logo'] = ''
    theme['card_line'] = ' | '.join(x for x in (st.get('faculty'), st.get('course')) if x)
    if st.get('name_tag', True) and st.get('lecturer'):
        theme['name_tag'] = dict(name=st['lecturer'], line2=st.get('course') or st.get('faculty') or '')
    theme['caption_size'] = st.get('caption_size', 1.0)
    return theme


def resolve_removals(cues, st):
    """'remove' entries -> source ranges. {"from": "phrase", "to": "phrase"} or {"from": "mm:ss", "to": "mm:ss"} (source)."""
    out = []
    for r in st.get('remove') or []:
        a = find_phrase(cues, r['from']) if isinstance(r.get('from'), str) and parse_time(r['from']) is None else parse_time(r.get('from'))
        b = find_phrase(cues, r['to'], end=True) if isinstance(r.get('to'), str) and parse_time(r['to']) is None else parse_time(r.get('to'))
        if a is not None and b is not None and b > a: out.append([a, b])
    return out


# ---------- the designed layer: theme, cards, the finished file ----------
def plan_path(folder): return os.path.join(pc(folder, CARDS), 'plan.json')


def load_plan(folder):
    import cards
    p = plan_path(folder)
    if not os.path.exists(p): return [], []
    try: plan = json.load(open(p, encoding='utf-8'))
    except Exception as e: return [], [f'plan.json cannot be read: {e}']
    cs = plan.get('cards', plan) if isinstance(plan, dict) else plan
    cs = [c for c in cs if not c.get('off')]
    return cs, cards.check_plan(cs, folder)


def dekanat_logo(folder):
    """The Dekanat logo: the white file in assets/, and a black copy of it (made once) for light backgrounds."""
    from PIL import Image
    white = os.path.join(ASSETS, 'logo_dekanat_white.png'); black = os.path.join(pc(folder, WORK), 'logo_dekanat_black.png')
    if not os.path.exists(black):
        im = Image.open(white).convert('RGBA'); a = im.getchannel('A')
        im = Image.new('RGBA', im.size, (0, 0, 0, 255)); im.putalpha(a); im.save(black)
    return {'on_dark': white, 'on_light': black}


def card_paper(folder, theme):
    """The background picture of light cards: the same one the lecturer stands on, so shots and cards match. None: the
    black cards (only with a dark background)."""
    import compose
    from PIL import Image
    th = compose.theme_of(dict(theme=theme)); bg = str(th.get('background') or 'clean')
    if os.path.isfile(bg):
        if sum(Image.open(bg).convert('L').resize((1, 1)).getdata()) < 120: return None
        th['background'] = 'clean'                           # a light picture is too busy under text: plain paper
    return compose.background(os.path.join(pc(folder, WORK), 'paper_light.png'), 1920, 1080, th)


def draw_cards(folder, st, say=None, theme=None):
    """Draws the plan's cards and the designed opening / closing (only what is new or changed). {id: video}."""
    import cards
    cs, problems = load_plan(folder)
    if problems: raise SystemExit('The card plan has problems:\n' + '\n'.join(problems))
    want_open = st.get('designed_opening', True) and bool(st.get('title'))
    if not cs and not want_open: return {}
    acc = (theme or {}).get('accent')
    acc = ('#%02X%02X%02X' % tuple(acc)) if isinstance(acc, (list, tuple)) else (acc or None)
    paper = card_paper(folder, theme or {})
    made = cards.render(cs, pc(folder, CARDS), folder, st.get('title', ''), st.get('subtitle', ''), accent=acc, paper=paper,
                        logo=dekanat_logo(folder)['on_light' if paper else 'on_dark'],
                        intro=want_open and not st.get('intro_video'), outro=want_open and not st.get('outro_video'), say=say)
    made['_plan'] = cs; made['_paper'] = paper or ''
    return made


def card_inserts(folder, made):
    out = []
    for c in made.get('_plan', []):
        out.append(dict(file=made[c['id']], at=c['at'], seconds=float(c.get('seconds') or 9), card=c['id'], bg=made.get('_paper', ''),
                        lecturer=dict(LECTURER_BESIDE_CARD)))
    return out


def final_name(st):
    t = re.sub(r'[\\/:*?"<>|]+', ' ', st.get('title') or '').strip()
    return f'{t} - {FINAL}.mp4' if t else f'{FINAL}.mp4'


def publish(folder, st, video):
    """The finished lecture goes next to the footage; the one it replaces moves to ProfClip/גרסאות קודמות."""
    vers = pc(folder, VERSIONS)
    for f in [f for f in os.listdir(folder) if FINAL in f and f.lower().endswith('.mp4')]:
        stem = os.path.splitext(f)[0]; n = 1
        while os.path.exists(os.path.join(vers, f'{stem} v{n}.mp4')): n += 1
        try: os.rename(os.path.join(folder, f), os.path.join(vers, f'{stem} v{n}.mp4'))
        except OSError: print(f'{f} is open in a player and stays where it is')     # Windows: the new film gets another name
    final = os.path.join(folder, final_name(st)); stem, n = os.path.splitext(final)[0], 2
    while os.path.exists(final): final = f'{stem} ({n}).mp4'; n += 1
    shutil.move(video, final)                              # the render folder keeps only its edit list
    return final


def cmd_cards(folder):
    """Draw the cards and save a still of each (ProfClip/עבודה/card_stills) for Claude to look at."""
    folder = os.path.abspath(folder); migrate(folder); found = scan(folder); st = load_settings(folder, found)
    import engine
    split_screen(found, st, folder)
    if found['videos']: engine.set_fps(found['videos'][0])
    made = draw_cards(folder, st, lambda s, f, m: m and print(f'[{s}] {m}', flush=True), build_theme(st, folder, {}))
    sd = pc(folder, WORK, 'card_stills'); stills = {}
    for cid, v in made.items():
        if cid.startswith('_'): continue
        d = probe_dur(v); png = os.path.join(sd, f'{cid}.jpg')
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', f'{max(0, d - 1.2):.2f}', '-i', v, '-frames:v', '1',
                        '-vf', 'scale=960:-2', png], check=False)
        stills[cid] = png
    print(json.dumps(dict(cards=[c['id'] for c in made.get('_plan', [])], stills=stills), ensure_ascii=False, indent=1))


# ---------- commands ----------
def other_copies():
    """ProfClip copies of another version on this computer: [{path, version}]. Two versions side by side is how a tester
    ends up with the wrong one."""
    import glob
    home = os.path.join(os.path.expanduser('~'), '.claude'); me = os.path.realpath(HERE); out = []
    for pat in ('skills/profclip/scripts/project.py', 'skills/synced/*/profclip/scripts/project.py', 'plugins/**/profclip/scripts/project.py'):
        for p in glob.glob(os.path.join(home, pat), recursive=True):
            if os.path.realpath(os.path.dirname(p)) == me: continue
            try: m = re.search(r"^VERSION = '([^']+)'", open(p, encoding='utf-8').read(), re.M)
            except Exception: continue
            v = m.group(1) if m else 'before 0.4'
            if v != VERSION: out.append(dict(path=os.path.dirname(os.path.dirname(p)), version=v))
    return out


def cmd_check():
    """Is this computer ready? Prints JSON: ok + what is missing and how to fix it."""
    import importlib, platform
    miss, info = [], {}
    for mod, pkg in [('numpy', 'numpy'), ('cv2', 'opencv-python-headless'), ('PIL', 'pillow'), ('pptx', 'python-pptx'),
                     ('sherpa_onnx', 'sherpa-onnx'), ('fitz', 'pymupdf')]:
        try: importlib.import_module(mod)
        except Exception: miss.append(dict(what=f'python package {pkg}', fix=f'{sys.executable} -m pip install {pkg}'))
    for tool in ('ffmpeg', 'ffprobe'):
        if not shutil.which(tool): miss.append(dict(what=tool, fix='run the setup script for this computer (setup/)'))
    if shutil.which('ffmpeg'):
        f = subprocess.run(['ffmpeg', '-hide_banner', '-filters'], capture_output=True, text=True).stdout
        if ' subtitles ' not in f: miss.append(dict(what='ffmpeg without libass (captions)', fix='install a full ffmpeg build'))
    try:
        importlib.import_module('playwright')
        info['cards_browser'] = 'Edge or Chrome on the computer, else Playwright Chromium'
    except Exception:
        miss.append(dict(what='python package playwright (draws the content cards)',
                         fix=f'{sys.executable} -m pip install playwright  (and, without Edge/Chrome: {sys.executable} -m playwright install chromium)'))
    import run, asr
    if not (asr.is_hebrew(run.MODEL) or asr.is_whisper(run.MODEL)):
        miss.append(dict(what='transcription model (about 75 MB)', fix=f'"{sys.executable}" "{os.path.join(HERE, "asr.py")}" --install'))
    import engine
    try: lo = bool(engine.find_soffice())
    except Exception: lo = False
    info['slides_from_pptx'] = 'PowerPoint (LibreOffice as backup)' if sys.platform == 'win32' else ('LibreOffice' if lo else 'none: ask for the slides as PDF')
    info['platform'] = platform.platform(); info['python'] = sys.version.split()[0]; info['model'] = run.MODEL
    print(json.dumps(dict(profclip=VERSION, ok=not miss, missing=miss, other_copies=other_copies(), info=info), ensure_ascii=False, indent=1))


def cmd_hello(folder=None):
    """ProfClip's start card: a branded picture (Dekanat look and logos) to show the lecturer, so they know ProfClip is
    the one working. Prints JSON with the picture's path and the sign-off lines to use."""
    from PIL import Image, ImageDraw
    import brand
    W, H = 1600, 900
    im = Image.new('RGB', (W, H), 'white'); d = ImageDraw.Draw(im); acc = (102, 191, 241)
    st, title, who = {}, '', ''
    if folder and os.path.isdir(folder):
        try: st = load_settings(os.path.abspath(folder)); title, who = st.get('title') or '', st.get('lecturer') or ''
        except Exception: st = {}
    import engine
    rtl = (lambda t: t) if engine._has_raqm() else engine._visual
    def put(t, y, size, weight='Bold', fill=(0, 0, 0)):
        f = brand.font(size, weight); t = rtl(t); w = d.textlength(t, font=f); d.text(((W - w) / 2, y), t, font=f, fill=fill)
    lg = os.path.join(ASSETS, 'logo_dekanat_white.png')
    if os.path.exists(lg):
        L = Image.open(lg).convert('RGBA'); s = 150 / L.height; L = L.resize((int(L.width * s), 150))
        im.paste(Image.new('RGB', L.size), ((W - L.width) // 2, 120), L)
    try:
        b = brand.load('tau'); u = (brand.logo_files(b, 'he') or {}).get('on_light')
        if u and os.path.exists(u):
            U = Image.open(u).convert('RGBA'); s = 70 / U.height; U = U.resize((int(U.width * s), 70)); im.paste(U, (W - U.width - 50, 40), U)
    except Exception: pass
    put('ProfClip', 330, 150)
    d.rectangle(((W - 260) / 2, 520, (W + 260) / 2, 530), fill=acc)
    put('עורך ההרצאות של הדקנט לחדשנות בהוראה ובלמידה', 565, 46, 'SemiBold')
    if title: put(title + (f' · {who}' if who else ''), 650, 40, 'Regular', (90, 90, 90))
    put('מותקן ועובד במחשב הזה', 715, 40, 'Bold', (30, 158, 90))
    put(f'גרסה \u200e{VERSION}', 800, 28, 'Regular', (120, 120, 120))
    out = pc(os.path.abspath(folder), WORK) if folder and os.path.isdir(folder) and (title or os.path.isdir(os.path.join(folder, PC))) else \
        os.path.join(os.path.expanduser('~'), 'ProfClip')
    os.makedirs(out, exist_ok=True); p = os.path.join(out, 'ProfClip.png'); im.save(p)
    if st.get('status_window', True): window.hello(VERSION, title)
    print(json.dumps(dict(profclip=VERSION, card=p, header=f'🎬 עורך ההרצאות של הדקנט · **ProfClip {VERSION}**',
                          step='🎬 ... · ProfClip', signoff=f'נערך עם ProfClip {VERSION} · הדקנט לחדשנות בהוראה ובלמידה, אוניברסיטת תל אביב'),
                     ensure_ascii=False, indent=1))


def film_line(film):
    """The first line of the closing message: a link that plays the film in the Claude app (Code mode opens a link to a video in its
    browser pane), and the whole path as text. Relative to the folder the conversation works in: on Windows a link that
    begins with a drive letter may not open."""
    link = film
    try:
        rel = os.path.relpath(film)
        if not rel.startswith('..'): link = rel
    except ValueError: pass                                   # another drive
    link = link.replace(os.sep, '/')
    for c, code in (('%', '%25'), (' ', '%20'), ('(', '%28'), (')', '%29')): link = link.replace(c, code)
    return f'▶ [לצפייה בסרטון המוכן]({link})\n\nהמיקום במחשב:\n```\n{film}\n```'


def cmd_show(folder):
    """The finished film in its folder, opened on the computer's screen."""
    folder = os.path.abspath(folder)
    films = sorted((os.path.join(folder, f) for f in os.listdir(folder) if FINAL in f and f.lower().endswith('.mp4')), key=os.path.getmtime)
    if not films: raise SystemExit('No finished film in this folder yet.')
    window.reveal(films[-1]); print(json.dumps(dict(folder=folder, film=films[-1], film_line=film_line(films[-1])), ensure_ascii=False))


def cmd_wait():
    s = window.wait(); k = s.get('kind'); quiet = window.silent(s); line = ''
    if k == 'work' and not quiet:
        line = f"🎬 {s.get('head')}" + (f" · {s['frac']:.0%}" if s.get('frac') else '')
        if s.get('left') is not None: line += ' · נשארו ' + ('' if 'דקה' in minutes(s['left']) else 'בערך ') + minutes(s['left']) + ' בשלב הזה'
        line += ' · ProfClip'
    print(json.dumps(dict(state='silent' if quiet else k, line=line, file=s.get('file') or ''), ensure_ascii=False))


def cmd_status(folder):
    folder = os.path.abspath(folder); migrate(folder)
    found = scan(folder); st = load_settings(folder, found); split_screen(found, st, folder)
    out = pc(folder, WORK); last = os.path.join(out, 'last.json')
    cards, problems = load_plan(folder)
    res = dict(found=found, settings=st, transcript=os.path.exists(os.path.join(out, 'cues.json')),
               plan=dict(path=os.path.join(PC, CARDS, 'plan.json'), cards=len(cards), problems=problems),
               last_result=json.load(open(last, encoding='utf-8')) if os.path.exists(last) else None)
    print(json.dumps(res, ensure_ascii=False, indent=1))


def framing(src, st, out):
    """How the lecturer will be framed, before any long step: measures their place and draws each lecturer shot at three
    moments, the one with the head at its highest first. Returns dict(sure, person, picture, shots)."""
    import engine, compose, numpy as np, cv2
    info = engine.probe(src); bars = engine.detect_bars(src, info)
    green, key, person, _ = engine.green_stats(src, info, bars)
    if not green: return dict(green=False)
    asked = engine.asked_person(st); person = asked or person
    engine.adjust_key(key, st.get('key'))                     # the same key adjustments as the edit (clear_around, lo, hi)
    if asked: key['waist'] = engine._asked_waist(st, asked); key['waist_asked'] = 'waist' in st
    edl = dict(source=src, info=info, key=key, person=person, garbage=key['garbage'] + [list(g) for g in st.get('garbage') or []],
               segs=[dict(a=0, b=info['dur'], flip=False)], shots_cfg=dict(style=st.get('shot_style') or 'varied',
               allowed=st.get('shots') or [], max_upscale=float(st.get('max_upscale') or 1.6)), theme=dict(background='clean'))
    W, H = 640, 360; wd = pc(st['_folder'], WORK, 'framing'); th = compose.theme_of(edl)
    assets = dict(blueprint=compose.background(os.path.join(wd, 'bg.png'), W, H, th), theme=th, W=W, H=H, wd=wd)
    names = list(dict.fromkeys(compose.shot_menu(edl, False)[0])); rows = []
    for t in (key['head_t'], info['dur'] * .3, info['dur'] * .7):
        row = []
        for n in names:
            p = os.path.join(wd, 'shot.mp4'); t0 = min(t, info['dur'] - 1)
            compose.render_shot(edl, (t0, t0 + 1 / compose.FPS, 'talk', None, n), p, W, H, assets, 23, 'veryfast')
            row.append(engine.frame_at(p, 0))
        rows.append(np.hstack(row))
    pic = os.path.join(out, 'framing.jpg')
    cv2.imencode('.jpg', np.vstack(rows))[1].tofile(pic); shutil.rmtree(wd, ignore_errors=True)
    return dict(green=True, sure=bool(asked or (person and key['sure'])), person=[round(float(v), 3) for v in person] if person else None,
                picture=pic, shots=names)


def cmd_framing(folder):
    folder = os.path.abspath(folder); migrate(folder); found = scan(folder); out = pc(folder, WORK)
    st = load_settings(folder, found); split_screen(found, st, folder)
    if not found['videos']: raise SystemExit('No video found in the folder.')
    import engine
    src = found['videos'][0]; engine.set_fps(src)
    print(json.dumps(framing(src, dict(st, _folder=folder), out), ensure_ascii=False, indent=1))


STAGES = dict(transcript='מתמלל', sync='מסנכרן את המצגת', cards='מעצב גרפיקות', slides='מאתר את השקפים', edit='בוחר חיתוכים וצילומים',
              render='מפיק את הסרט', done='סיום')


def minutes(sec):
    return 'פחות מדקה' if sec < 60 else 'בערך דקה' if sec < 90 else f'{sec / 60:.0f} דקות' if sec < 5400 else f'{sec / 3600:.1f} שעות'


class Progress:
    """progress.log: a line at least once a minute as long as ProfClip works, with how much is done, how long it took and
    how long is left in this stage. A log that stands still on 80% looks like a program that died."""
    EVERY, QUIET = 20, 60                                    # seconds: between two lines of numbers; the longest silence

    def __init__(self, out):
        import threading
        self.f = open(os.path.join(out, 'progress.log'), 'w', encoding='utf-8')
        self.seen = []                                        # (time, part done): how fast it goes now
        self.lock = threading.Lock(); self.stage = None; self.frac = self.shown = 0.0; self.t0 = self.last = time.time(); self.stop = threading.Event()
        threading.Thread(target=self._beat, daemon=True).start()

    def _write(self, line):
        print(line, flush=True); self.f.write(time.strftime('%H:%M:%S ') + line + '\n'); self.f.flush(); self.last = time.time()

    def line(self):
        t = time.time() - self.t0; s = f'[{self.stage}] {STAGES.get(self.stage, self.stage)} · {self.frac:.0%} · עברו {minutes(t)}'
        sec = self.left()
        if sec is not None: left = minutes(sec); s += ' · נשארו ' + ('' if 'דקה' in left else 'בערך ') + left
        return s

    def left(self):
        """Seconds left in this stage; None while it is too early to tell."""
        now = time.time(); t = now - self.t0
        if not (self.frac >= .03 and t >= 20 and self.frac < 1): return None
        sec = t * (1 - self.frac) / self.frac
        old = next((x for x in reversed(self.seen) if now - x[0] >= 40), None)      # a slower step has begun: by its own speed
        return max(sec, (now - old[0]) * (1 - self.frac) / max(self.frac - old[1], 1e-3)) if old else sec

    def _beat(self):
        while not self.stop.wait(5):
            with self.lock:
                if self.stage and time.time() - self.last >= self.QUIET: self._write(self.line() + ' · עדיין עובד')

    def __call__(self, stage, frac, msg=''):
        with self.lock:
            new = stage != self.stage
            if new: self.stage, self.t0, self.frac, self.seen = stage, time.time(), 0.0, []
            self.frac = max(self.frac, min(1.0, frac))
            if not self.seen or time.time() - self.seen[-1][0] >= 5: self.seen.append((time.time(), self.frac))
            if new or time.time() - self.shown >= 2:
                left = self.left(); self.shown = time.time()
                window.put(head=STAGES.get(stage, stage), frac=round(self.frac, 3), left=None if left is None else round(left), started=int(self.t0))
            if msg: self._write(f'[{stage}] {msg}')
            elif time.time() - self.last >= self.EVERY: self._write(self.line())

    def close(self): self.stop.set(); self.f.close()


def leave_room(st):
    """The long steps run below the lecturer's own programs and leave one processor free, so the computer (and Claude's
    window) keeps answering. Everything started from here inherits it. "full_speed": true turns it off."""
    if st.get('full_speed'): return
    n = os.cpu_count() or 1
    try:
        if sys.platform == 'win32':
            import ctypes
            k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p
            k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]; k.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            me = k.GetCurrentProcess(); k.SetPriorityClass(me, 0x4000)       # below normal
            if 4 <= n <= 64: k.SetProcessAffinityMask(me, (1 << n) - 2)
        else:
            os.nice(5)
            if n >= 4 and hasattr(os, 'sched_setaffinity'): os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[1:])
    except Exception as ex: print('leave_room:', ex)          # nice to have: never a reason to stop


def cmd_cuts(folder):
    """Before the edit: what sounds like a repeat, for the lecturer to decide. Nothing of it is cut until it is approved."""
    import engine, takes
    folder = os.path.abspath(folder); migrate(folder); found = scan(folder); st = load_settings(folder, found); out = pc(folder, WORK)
    p = os.path.join(out, 'cues.json')
    if not os.path.exists(p): raise SystemExit('No transcript yet: run transcript first.')
    split_screen(found, st, folder); leave_room(st)
    cues = json.load(open(p, encoding='utf-8')); src = joined_source(found, out)
    try: audio = takes.Audio(*engine.load_audio(src))
    except Exception: audio = None
    cuts = takes.select_cuts(cues, engine.silences(src, noise=-30, dur=.12), audio=audio)
    ok, no = st.get('approve_cuts') or [], st.get('keep_cuts') or []
    res = dict(to_ask=[c for c in cuts if not c['sure'] and c['id'] not in ok and c['id'] not in no],
               approved=[c for c in cuts if not c['sure'] and takes.applies(c, ok, no)],
               cut_without_asking=[c for c in cuts if c['sure'] and takes.applies(c, ok, no)], kept=[c['id'] for c in cuts if c['id'] in no])
    json.dump(res, open(os.path.join(out, 'cuts.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))


def cmd_slides(folder):
    """Every slide as a picture with what is said on it, to choose where a zoom to a part of it helps ('force_shots')."""
    import engine, screen, zoom, match
    folder = os.path.abspath(folder); migrate(folder); found = scan(folder); st = load_settings(folder, found); out = pc(folder, WORK)
    split_screen(found, st, folder); leave_room(st); src = joined_source(found, out); engine.set_fps(src)
    p = os.path.join(out, 'cues.json'); cues = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else []
    sd = pc(folder, WORK, 'slides'); scr = screen_source(found, out, src, st); slides = []
    if scr:
        starts = screen.find_slides(scr['path'], os.path.join(out, 'screen_slides.json')); end = probe_dur(scr['path'])
        for i, s in enumerate(starts):
            e = starts[i + 1] if i + 1 < len(starts) else end
            slides.append(dict(png=screen.grab(scr['path'], max(s, e - 1), os.path.join(sd, f'{i + 1:02d}.png')), span=(s - scr['offset'], e - scr['offset'])))
    elif found['deck']:
        deck = absp(folder, found['deck']); pics = engine.slides_from_file(deck, sd); slides = [dict(png=p, span=None) for p in pics]
        if cues:
            plan = match.assign(cues, match.deck_texts(deck))
            for (k, a), nxt in zip(plan, plan[1:] + [(0, cues[-1][1])]):
                if not slides[k]['span']: slides[k]['span'] = (a, nxt[1])
    if slides: zoom.measure(slides)
    for i, s in enumerate(slides):
        a, b = s.pop('span') or (None, None); s.update(slide=i + 1); s.pop('clear')
        if a is not None: s.update(start=f'{int(max(0, a) // 60)}:{max(0, a) % 60:04.1f}', seconds=round(b - a), said=' '.join(t for x, y, t in cues if a <= (x + y) / 2 < b)[:900])
    print(json.dumps(dict(slides=slides), ensure_ascii=False, indent=1))


def cmd_transcript(folder):
    import run
    folder = os.path.abspath(folder); migrate(folder)
    found = scan(folder); out = pc(folder, WORK); st = load_settings(folder, found)
    split_screen(found, st, folder); leave_room(st)
    src = joined_source(found, out)
    say = Progress(out); cues = run.transcript(src, out, say=say); say.close()
    for a, b, t in cues: print(f'{int(a // 60):02d}:{a % 60:05.2f}  {t}')


def cmd_edit(folder, preview=False):
    import run, compose, engine, update
    folder = os.path.abspath(folder); migrate(folder); found = scan(folder); st = load_settings(folder, found)
    out = pc(folder, WORK)
    say = Progress(out); leave_room(st)
    report = dict(profclip=VERSION, git_check=update.last_check(), started=time.strftime('%Y-%m-%d %H:%M'))
    split_screen(found, st, folder)
    if found['screen_note']: say('edit', 0, found['screen_note'])
    import greencheck
    gc = os.path.join(out, 'green_check.json')
    was_green = json.load(open(gc, encoding='utf-8')).get('green', True) if os.path.exists(gc) else True
    if was_green and not greencheck.approved(st) and not preview:
        say.close()
        raise SystemExit('The green screen was not approved for these settings. Run: project.py green FOLDER --auto, show the '
                         'lecturer the picture, adjust, and project.py green FOLDER --approve. ("green_check": false skips it.)')
    src = joined_source(found, out)
    scr = screen_source(found, out, src, st, say)
    if scr:
        report['screen'] = dict(file=os.path.basename(scr['path']), offset=scr['offset'], sure=scr['sure'], manual=bool(scr.get('manual')))
        say('sync', 1, f"screen recording offset {scr['offset']:+.2f}s" + ('' if scr['sure'] else ' (not sure: check the sync)'))
        if found['deck']: report['deck_not_used'] = os.path.basename(found['deck'])
    if len(found['videos']) > 1: say('edit', 0, f"joined {len(found['videos'])} videos: " + ', '.join(os.path.basename(v) for v in found['videos']))
    compose.LOUDNESS = (float(st.get('loudness', -16)), -1.5, 11); compose.STAMP = engine.STAMP = f'ProfClip {VERSION}'
    engine.set_fps(src, st.get('fps'))
    theme = build_theme(st, folder, report, say)
    made = draw_cards(folder, st, say, theme) if st.get('cards', True) else {}
    intro_v, outro_v = absp(folder, st.get('intro_video')), absp(folder, st.get('outro_video'))
    if st.get('designed_opening', True):                  # our designed opening / closing, unless the lecturer has their own
        intro_v = intro_v or made.get('intro', ''); outro_v = outro_v or made.get('outro', '')
    def customize(edl):
        edl['theme'] = theme; edl['captions'] = bool(st.get('captions')) and bool(edl.get('cues'))
        edl['shots_cfg'] = dict(style=st.get('shot_style') or 'varied', allowed=st.get('shots') or [], slides=st.get('slides') or 'most',
                                max_upscale=float(st.get('max_upscale') or 1.6))
        place_inserts(edl, dict(st, intro_video=intro_v), found, folder, report, extra=card_inserts(folder, made))
        place_forced_shots(edl, dict(st, intro_video=intro_v), folder, report)
    cues_path = os.path.join(out, 'cues.json')
    ov = dict(approve_cuts=st.get('approve_cuts') or [], keep_cuts=st.get('keep_cuts') or [], garbage=st.get('garbage') or [])
    if st.get('key'): ov['key'] = st['key']                      # green / blue screen adjustments
    if st.get('person'): ov['person'] = st['person']             # the lecturer's place, set by hand
    if st.get('remove') and os.path.exists(cues_path):
        ov['extra_cuts'] = resolve_removals(json.load(open(cues_path, encoding='utf-8')), st)
    rdir = run.pipeline(src, absp(folder, found['deck']) or None, st.get('title', ''), st.get('lecturer', ''),
                        music=absp(folder, st.get('music')) or None, intro_video=intro_v or None,
                        outro_video=outro_v or None, preview=bool(preview or st.get('preview')),
                        out=out, say=say, customize=customize, overrides=ov, screen=scr)
    final = publish(folder, st, os.path.join(rdir, '16x9.mp4'))
    edl = json.load(open(os.path.join(rdir, 'edl.json'), encoding='utf-8'))
    report.update(output=final, render_folder=rdir, duration=round(probe_dur(final), 1), notes=edl.get('notes'),
                  cuts=[dict(c, said=c['said'][:160], again=c['again'][:160]) for c in edl.get('all_cuts', []) if c['applied']],
                  not_cut=[dict(id=c['id'], said=c['said'][:160], again=c['again'][:160], sure=c['sure']) for c in edl.get('all_cuts', []) if not c['applied']],
                  asked_removals=ov.get('extra_cuts', []),
                  slides=[dict(slide=s['index'], at=round(s['start'], 1), **{k: s[k] for k in ('busy', 'empty') if s.get(k)}) for s in edl.get('slides') or []],
                  slides_share=edl.get('slides_share'), mid_sentence=edl.get('mid_sentence'),
                  voice={k: v for k, v in (edl.get('voice') or {}).items() if k != 'profile'},
                  captions=edl.get('captions'), finished=time.strftime('%Y-%m-%d %H:%M'),
                  style=st.get('style'), shot_style=st.get('shot_style'),
                  shots=shot_summary(edl.get('shot_plan') or [], opening_length(edl, st, folder)))
    noise = film_times(edl, (edl.get('voice') or {}).get('noise') or [], opening_length(edl, st, folder))
    if noise: report['mic_noise_left'] = noise
    import pedagogy
    ch = pedagogy.write_chapters(folder, out, edl, st, opening_length(edl, st, folder))
    if ch: report['chapters'] = ch
    json.dump(report, open(os.path.join(out, 'last.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    say('done', 1, 'saved ' + os.path.basename(final)); say.close(); window.done(final)
    print(json.dumps(dict(report, film_line=film_line(final)), ensure_ascii=False, indent=1))


def film_times(edl, times, opening):
    """Moments of the recording (s) as times in the finished film; those that were cut out are left out."""
    out, at = [], opening
    for s in edl['segs']:
        out += [f'{int((at + t - s["a"]) // 60)}:{int((at + t - s["a"]) % 60):02d}' for t in times if s['a'] <= t < s['b']]
        at += s['b'] - s['a']
    return out


def shot_summary(plan, opening):
    """How much of the video each shot type takes, and the list of shots with times as the lecturer sees them."""
    use = {}
    plan = [dict(p, shot=p['shot'].rstrip('*')) for p in plan]
    for p in plan: use[p['shot']] = round(use.get(p['shot'], 0) + p['t1'] - p['t0'], 1)
    return dict(seconds_by_shot=use, count=len(plan),
                list=[f"{int((p['t0'] + opening) // 60)}:{(p['t0'] + opening) % 60:04.1f} {p['shot']}" + (f" (slide {p['slide']})" if p.get('slide') else '')
                      for p in plan])


def cmd_styles(folder):
    import brand
    st = load_settings(folder); b = brand.load(st.get('university') or 'tau')
    if not b: raise SystemExit('no brand for ' + str(st.get('university')))
    ids = brand.suggest(b, st.get('faculty', ''), st.get('course', ''))
    print(json.dumps(dict(current=st.get('style'), university=b['name'], rules=b.get('rules'),
                          styles=[dict(id=i, **b['styles'][i]) for i in ids],
                          shot_styles=list(__import__('compose').SHOT_STYLES)), ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    if len(sys.argv) > 1 and sys.argv[1] == 'archive':          # python project.py archive search|fetch ...
        import archive; sys.argv = [sys.argv[0]] + sys.argv[2:]; return archive.main()
    if len(sys.argv) > 1 and sys.argv[1] == 'app':             # python project.py app [FOLDER]: the ProfClip app
        import app; return app.main(sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith('--') else None,
                                    no_window='--no-window' in sys.argv)
    if len(sys.argv) > 1 and sys.argv[1] == 'waiting': return window.waiting(' '.join(sys.argv[2:]), VERSION)
    ap.add_argument('command', choices=['hello', 'check', 'status', 'transcript', 'cuts', 'slides', 'cards', 'edit', 'styles', 'plan', 'qa', 'framing', 'green', 'wait', 'show'])
    ap.add_argument('folder', nargs='?', default='.')
    ap.add_argument('--preview', action='store_true', help='quick half-size render to check the edit')
    ap.add_argument('--auto', action='store_true', help='green: try the usual key adjustments and keep the cleanest')
    ap.add_argument('--approve', action='store_true', help='green: the lecturer approved the green-screen picture')
    a = ap.parse_args()
    if a.command == 'hello': cmd_hello(a.folder if len(sys.argv) > 2 else None)
    elif a.command == 'check': cmd_check()
    elif a.command == 'wait': cmd_wait()
    elif a.command == 'show': cmd_show(a.folder)
    elif a.command == 'status': cmd_status(a.folder)
    elif a.command == 'styles': cmd_styles(a.folder)
    else:
        try: st = json.load(open(os.path.join(a.folder, PC, SETTINGS), encoding='utf-8'))
        except Exception: st = {}
        with window.working(DOING[a.command], VERSION, st.get('title') or '', open_it=a.command in ('transcript', 'edit'), off=st.get('status_window') is False):
            run_step(a)


# what the window says from the first moment of a command; the long ones then give their own stage
DOING = dict(transcript='מתמלל', framing='בודק איך המרצה נראה בתמונה', green='בודק את הגרין', cuts='מחפש משפטים שנאמרו פעמיים', slides='מאתר את השקפים',
             cards='מעצב גרפיקות', plan='מכין את תוכנית ההוראה', qa='בודק את הסרט', edit='מכין את העריכה')


def run_step(a):
    if a.command == 'transcript': cmd_transcript(a.folder)
    elif a.command == 'framing': cmd_framing(a.folder)
    elif a.command == 'green': import greencheck; greencheck.cmd(a.folder, a.auto, a.approve)
    elif a.command == 'cuts': cmd_cuts(a.folder)
    elif a.command == 'slides': cmd_slides(a.folder)
    elif a.command == 'cards': cmd_cards(a.folder)
    elif a.command == 'plan': import pedagogy; pedagogy.cmd_plan(a.folder)
    elif a.command == 'qa': import pedagogy; pedagogy.cmd_qa(a.folder)
    else: cmd_edit(a.folder, a.preview)


if __name__ == '__main__': main()
