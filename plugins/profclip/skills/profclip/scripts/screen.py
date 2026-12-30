"""Studio recordings made in vMix: the lecturer on green and a capture of the presentation screen, recorded at the same
time as two files (e.g. "MultiCorder3 - Output 1 - ... .mp4" and "MultiCorder4 - Output 2 - ... .mp4").

Instead of slide pictures from a PDF, the screen recording itself is shown in the slide shots, in sync with the lecturer:
  find_pair    which top-level video is the lecturer (green) and which is the screen capture
  sync_offset  how far the screen recording is ahead of / behind the lecturer, from their shared audio
  find_slides  where the screen changes to a new slide (animations and videos inside a slide do not count)
Only numpy, OpenCV, Pillow and ffmpeg are needed.
"""
import os, json, subprocess, datetime
import numpy as np

FF, FP = 'ffmpeg', 'ffprobe'
SR = 8000                     # sync analysis rate
SCAN_FPS = 2                  # slide-change scan rate
SW, SH = 160, 90              # slide-change scan size


def _dur(p):
    r = subprocess.run([FP, '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', p], capture_output=True, text=True)
    try: return float(r.stdout.strip())
    except Exception: return 0.0


def _start(p):
    """When the recording started, by its own tag (seconds since 1970), or None. vMix writes the same time into every file
    of one recording."""
    r = subprocess.run([FP, '-v', 'error', '-show_entries', 'format_tags=creation_time', '-of', 'csv=p=0', p], capture_output=True, text=True)
    try: return datetime.datetime.fromisoformat(r.stdout.strip().replace('Z', '+00:00')).timestamp()
    except ValueError: return None


def _motion(p, dur, n=12):
    """How much of the picture usually moves within about a second (0-1, the middle of n places). A screen recording stands
    still between slide changes; a recording of the slides together with the lecturer never does."""
    import engine
    out = []
    for k in range(n):
        t = dur * (k + .5) / n
        a, *later = [engine.frame_at(p, min(t + s, dur - .2), '320:-2') for s in (0, .5, 1.3)]     # two gaps: a nod may return
        d = [float((np.abs(a.astype(np.int16) - b).max(2) > 24).mean()) for b in later if a is not None and b is not None]
        if d: out.append(max(d))
    return float(np.median(out)) if out else 1.0


def _has_audio(p):
    r = subprocess.run([FP, '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=index', '-of', 'csv=p=0', p],
                       capture_output=True, text=True)
    return bool(r.stdout.strip())


# ---------- which file is which ----------
def find_pair(videos, cache=None):
    """Split the folder's videos into the lecturer's and the screen recordings.
    A screen recording is a video with no green screen whose length matches a green-screen video (within 3% or 10 s), and
    that started with it when both files say when they started. The studio also records the slides and the lecturer in one
    picture: when several files match, the stillest one is the slides, and the others are left out of the edit.
    Returns (lecturer_videos, screen_videos, note). screen_videos is empty when there is no such pair."""
    if len(videos) < 2: return videos, [], ''
    import engine
    sig = 'v2|' + '|'.join(f'{os.path.basename(v)}:{os.path.getsize(v)}' for v in videos)
    if cache and os.path.exists(cache):
        try:
            c = json.load(open(cache, encoding='utf-8'))
            if c.get('sig') == sig: return c['lecturer'], c['screen'], c.get('note', '')
        except Exception: pass
    info = []
    for v in videos:
        try:
            pi = engine.probe(v); g = engine.green_stats(v, pi)[0]
        except Exception: pi, g = dict(dur=_dur(v)), False
        info.append((v, pi['dur'], g, _start(v)))
    greens = [x for x in info if x[2]]; others = [x for x in info if not x[2]]
    lec, scr = [], []
    together = lambda x, y: x is None or y is None or abs(x - y) <= 60
    motion = {}
    for v, d, _, t in greens:
        m = [o for o in others if o[0] not in scr and abs(o[1] - d) <= max(10.0, .03 * d) and together(o[3], t)]
        if len(m) > 1:
            for o in m:
                if o[0] not in motion: motion[o[0]] = _motion(o[0], o[1])
            still = min(motion[o[0]] for o in m)               # about as still as the stillest: other parts of the lecture
            m = [o for o in m if motion[o[0]] <= 1.3 * still + .001]
        if m:
            o = min(m, key=lambda o: abs(o[1] - d)); lec.append(v); scr.append(o[0])
    if not scr: res = (videos, [], '')
    else:
        rest = [x[0] for x in info if x[0] not in lec and x[0] not in scr]
        note = 'screen recording: ' + ', '.join(os.path.basename(s) for s in scr)
        if rest: note += ' | not used: ' + ', '.join(os.path.basename(r) for r in rest)
        res = (lec, scr, note)
    if cache:
        json.dump(dict(sig=sig, lecturer=res[0], screen=res[1], note=res[2]), open(cache, 'w', encoding='utf-8'), ensure_ascii=False)
    return res


# ---------- sync ----------
def _pcm(path, t0, dur):
    r = subprocess.run([FF, '-v', 'error', '-ss', str(t0), '-t', str(dur), '-i', path, '-vn', '-ac', '1', '-ar', str(SR),
                        '-f', 's16le', '-'], capture_output=True)
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768


def _env(x):
    """Speech envelope at 100 Hz: robust to the two files having different mics or processing."""
    n = SR // 100; x = x[:len(x) // n * n].reshape(-1, n)
    e = np.log10((x ** 2).mean(1) + 1e-9)
    return e - e.mean()


def sync_offset(lecturer, screen):
    """Seconds to ADD to a time in the lecturer's video to get the same moment in the screen recording.
    Found by matching the speech in both files at three places; returns (offset, sure)."""
    if not _has_audio(screen): return 0.0, False
    D = min(_dur(lecturer), _dur(screen))
    found = []
    for frac in (.2, .5, .8):
        t = max(0.0, D * frac - 30)
        a = _env(_pcm(lecturer, t, 40))                       # 40 s of the lecturer
        b = _env(_pcm(screen, max(0.0, t - 30), 100))          # searched in +-30 s of the screen recording
        if len(a) < 500 or len(b) < len(a): continue
        N = 1 << int(np.ceil(np.log2(len(a) + len(b))))
        c = np.fft.irfft(np.fft.rfft(b, N) * np.conj(np.fft.rfft(a, N)), N)[:len(b) - len(a) + 1]
        na = np.sqrt((a ** 2).sum()); cs = np.concatenate([[0], np.cumsum(b ** 2)])
        nb = np.sqrt(cs[len(a):] - cs[:-len(a)] + 1e-9)[:len(c)]
        cc = c / (na * nb)
        k = int(np.argmax(cc))
        if cc[k] > .5: found.append((max(0.0, t - 30) + k / 100 - t, float(cc[k])))
    if not found: return 0.0, False
    offs = np.array([f[0] for f in found])
    sure = len(found) >= 2 and np.ptp(offs) < .1
    return round(float(np.median(offs)), 2), bool(sure)


# ---------- slide changes ----------
def _scan(screen):
    """Small grey frames of the whole screen recording, SCAN_FPS per second."""
    r = subprocess.run([FF, '-v', 'error', '-i', screen, '-vf', f'fps={SCAN_FPS},scale={SW}:{SH},format=gray', '-an',
                        '-f', 'rawvideo', '-'], capture_output=True)
    a = np.frombuffer(r.stdout, np.uint8)
    return a[:len(a) // (SW * SH) * SW * SH].reshape(-1, SH, SW)


def _change_time(screen, s, after):
    """The first moment that no longer shows the slide before, to the frame, near s (the scan is only good to half a
    second: a shot that opened on its time showed the old slide for a moment)."""
    import engine
    F = engine.FPS; t0 = max(0.0, s - .9)
    r = subprocess.run([FF, '-v', 'error', '-ss', f'{t0:.3f}', '-t', '1.8', '-i', screen, '-vf', f'fps={F},scale={SW}:{SH},format=gray',
                        '-an', '-f', 'rawvideo', '-'], capture_output=True)
    a = np.frombuffer(r.stdout, np.uint8); a = a[:len(a) // (SW * SH) * SW * SH].reshape(-1, SH, SW).astype(np.int16)
    if len(a) < 3: return s
    old = np.abs(a - a[0]).mean((1, 2)); lim = min(2.0, .3 * float(np.abs(after.astype(np.int16) - a[0]).mean()))
    k = int(np.nonzero(old <= lim)[0][-1]) + 1
    return t0 + k / F if k < len(a) else s


def find_slides(screen, cache=None, min_len=3.0):
    """Times (in the screen recording) where a new slide appears, starting with 0.
    A change counts when the picture changes clearly and the new picture then holds; motion inside a slide (a video,
    an animation) joins the slide it started in."""
    sig = f'v4|{os.path.basename(screen)}:{os.path.getsize(screen)}'      # v4: finer changes, to the frame; older results are not reused
    if cache and os.path.exists(cache):
        try:
            c = json.load(open(cache, encoding='utf-8'))
            if c.get('sig') == sig: return c['starts']
        except Exception: pass
    fr = _scan(screen)
    if len(fr) < 2: return [0.0]
    # change between neighbouring samples; one at a time, an hour of frames at once would need over half a GB
    def change(i):
        x = np.abs(fr[i + 1].astype(np.int16) - fr[i]); return x.mean(), (x > 16).mean()
    d = np.array([change(i) for i in range(len(fr) - 1)])
    # a clear change on the whole, or in 3% of the picture: a page with a few lines of text for another like it
    hits = np.nonzero((d[:, 0] > 4.0) | (d[:, 1] > .03))[0] + 1                          # index of the first frame after a change
    groups = []
    for h in hits:                                             # a run of changes (a transition, a video) is one event
        if groups and h - groups[-1][-1] <= 2 * SCAN_FPS: groups[-1].append(h)
        else: groups.append([h])
    starts, look = [0], [fr[min(len(fr) - 1, SCAN_FPS)]]      # look: how each slide looks once it has settled
    # the same picture, not just a similar one: two sparse slides of one template differ by only 4-6
    same = lambda x, y: np.abs(x.astype(np.int16) - y).mean() < 2.0
    for g in groups:
        s, e = g[0], g[-1]
        before = fr[max(0, s - 1)]; after = fr[min(len(fr) - 1, e + SCAN_FPS)]
        if same(after, before): continue                       # came back to the same picture (a cursor, a flash)
        if len(starts) > 1 and same(after, look[-2]):          # back to the slide before (a video or pop-up ended):
            starts.pop(); look.pop(); continue                 # the interlude belongs to that slide
        if (s - starts[-1]) / SCAN_FPS < min_len:              # clicked through quickly: the slide that stays wins
            if len(starts) > 1: starts[-1], look[-1] = int(s), after
            continue
        starts.append(int(s)); look.append(after)
    out = [0.0] + [round(_change_time(screen, i / SCAN_FPS, a), 3) for i, a in zip(starts[1:], look[1:])]
    if cache: json.dump(dict(sig=sig, starts=out), open(cache, 'w', encoding='utf-8'))
    return out


def grab(screen, t, path):
    """One full-size frame of the screen recording as a png (Hebrew-safe)."""
    subprocess.run([FF, '-v', 'error', '-y', '-ss', f'{max(0.0, t):.3f}', '-i', screen, '-frames:v', '1', path], check=True)
    return path


# ---------- into the edit ----------
def attach(edl, screen, offset, out, say=None):
    """Turn the screen recording into the edit's slides: edl['screen'] and edl['slides'] (edited-timeline starts).
    Slide pngs are frames of the recording (used for the layout and by the classic renderer)."""
    import engine
    starts = find_slides(screen, os.path.join(out, 'screen_slides.json'))
    segs = edl['segs']; edur = edl['edited_duration']
    def to_edit(t):                                            # lecturer source time -> edited time
        acc = 0.0
        for sg in segs:
            if t < sg['a']: return acc
            if t <= sg['b']: return acc + t - sg['a']
            acc += sg['b'] - sg['a']
        return acc
    sdur = _dur(screen); info = engine.probe(screen)
    plan = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else sdur
        plan.append((i, round(to_edit(s - offset), 3), s, e))
    clean = []                                                 # a slide that falls in a cut, or is too short: dropped
    for j, (i, st, s, e) in enumerate(plan):
        nxt = plan[j + 1][1] if j + 1 < len(plan) else edur
        if j == 0: st = 0.0
        if nxt - st >= 3.0 or j == len(plan) - 1:
            if clean and st <= clean[-1][1] + 1e-3: clean[-1] = (i, clean[-1][1], clean[-1][2], e)   # same edited moment
            else: clean.append((i, st, s, e))
    fdir = os.path.join(out, 'screen_frames'); os.makedirs(fdir, exist_ok=True)
    slides = []
    for j, (i, st, s, e) in enumerate(clean):
        end = clean[j + 1][1] if j + 1 < len(clean) else edur
        if end - st <= 0: continue
        pts = [min(s + 1.0, e - .1), (s + e) / 2, max(s, e - 1.0)]
        frames = [grab(screen, t, os.path.join(fdir, f's{i:03d}_{k}.png')) for k, t in enumerate(pts)]
        slides.append(dict(png=frames[1], frames=frames, start=st, end=end, index=i + 1, at_screen=round(s, 3)))
    edl['screen'] = dict(path=os.path.abspath(screen), offset=offset, w=info['w'], h=info['h'], space=info['space'])
    edl['slides'] = slides; edl['layout'] = 'slides'
    edl['notes'].append(f'screen recording in sync ({offset:+.2f}s), {len(starts)} slide changes found, {len(slides)} in the edit')
    if say: say('slides', 1.0, f'{len(slides)} slides from the screen recording')
    return edl
