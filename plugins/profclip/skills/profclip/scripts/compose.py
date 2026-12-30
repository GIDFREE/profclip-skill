"""Shot-based 16:9 composition for green-screen lectures, modelled on the studio's professional edit.

Every real cut (retake, trimmed pause) is hidden by changing shot - never by zooming in place. The shots:
  lecturer alone   full (head to feet), american (to the knees), medium (to the waist), closeup (head and chest),
                   keyed over the background of the chosen style
  with the slide   corner  - slide full frame, lecturer in a small window in an empty corner
                   third   - slide in two thirds of the frame, lecturer (medium) in the other third
                   side    - slide as a screen beside the lecturer, who stands next to it (american)
                   inside  - slide full frame, lecturer keyed straight onto it in an empty side column
  the slide alone  zoom    - its content (or a part of it asked for by hand) over the whole frame, to read the details
Which shots are used, and how they rotate, comes from the settings ('shot_style', 'shots'); a moment can be given a
shot by hand ('force_shots'). The lecturer is keyed from the whole green plate, so hands and arms are never cropped by
the key. Each shot is rendered as its own clip (video only); the audio is cut once and mixed over the joined picture.
"""
import os, math, random, shutil, subprocess, json
import numpy as np

FPS = 25                                                 # replaced by the footage's own rate, see engine.set_fps
TALK_MAX, SLIDE_MAX, MIN_SHOT = 22.0, 45.0, 3.0      # seconds; split long shots at a natural pause
HEADROOM = .10                                         # space above the head, fraction of frame height
REF_H = 1080
STAMP = 'ProfClip'          # set by project.py to 'ProfClip <version>'; written into the video's comment tag                                           # framings are worked out for full HD, so a preview looks the same
# lecturer-alone framings. full, american: the share of the lecturer that is seen, from the top of the head down.
# medium: down to the waist, wherever that is in this recording; near, closeup: a part of that
TALK_SHOTS = {'full': 1.0, 'american': .72, 'medium': 'waist', 'near': .84, 'closeup': .58}
SLIDE_SHOTS = ('corner', 'third', 'side', 'inside', 'zoom')
# the rotation of each style (an entry may repeat to make it more frequent); the first lecturer shot opens the video
SHOT_STYLES = {
    'classic': dict(talk=['full', 'american'], slide=['side']),
    'varied': dict(talk=['medium', 'full', 'closeup', 'american', 'medium', 'near'], slide=['side']),
    'dynamic': dict(talk=['medium', 'american', 'near', 'full'], slide=['side', 'inside', 'side', 'third']),
    'calm': dict(talk=['full', 'american'], slide=['side']),
}
LECTURER_IN = dict(third='medium', side='medium', inside='medium')   # framing of the lecturer in the slide layouts
PAPER = (244, 244, 241)
# Dekanat look by default (navy, orange, cream); a lecturer's brand overrides it through profclip.json
THEME = dict(dark=(15, 31, 61), accent=(232, 116, 59), cream=(246, 241, 231), background='dekanat')


def hexrgb(c, default):
    try:
        if isinstance(c, (list, tuple)) and len(c) == 3: return tuple(int(v) for v in c)
        c = c.strip().lstrip('#'); return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except Exception: return default


def theme_of(edl):
    t = dict(THEME); t.update({k: v for k, v in (edl.get('theme') or {}).items() if v not in (None, '')})
    for k in ('dark', 'accent', 'cream'): t[k] = hexrgb(t[k], THEME[k])
    return t


def background(path, W, H, theme):
    """Background of the lecturer-alone shot: 'dekanat' (cream with a faint grid in the dark colour, like the service's
    own look), 'clean' (the same without the grid), 'city' (light street plan), or a picture file (scaled to cover)."""
    bg = theme.get('background') or 'dekanat'
    if bg == 'city': return blueprint(path, W, H)
    if bg not in ('dekanat', 'clean') and os.path.isfile(str(bg)):
        from PIL import Image
        im = Image.open(bg).convert('RGB'); r = max(W / im.width, H / im.height)
        im = im.resize((round(im.width * r), round(im.height * r)), Image.LANCZOS)
        x, y = (im.width - W) // 2, (im.height - H) // 2; im.crop((x, y, x + W, y + H)).save(path); return path
    import cv2
    cream = np.array(theme['cream'][::-1], np.float32); dark = np.array(theme['dark'][::-1], np.float32)
    img = np.ones((H, W, 3), np.float32) * cream
    step = max(24, int(W / 53)); ink = np.zeros((H, W), np.float32)
    if bg != 'clean': ink[:, ::step] = .07; ink[::step, :] = .07      # 'clean': the plain light background, no grid
    yy, xx = np.mgrid[0:H, 0:W]; vign = 1 - .06 * (((xx - W / 2) / W) ** 2 + ((yy - H / 2) / H) ** 2) * 4
    img = (img * (1 - ink[..., None]) + dark * ink[..., None]) * vign[..., None]
    ok, buf = cv2.imencode('.png', img.clip(0, 255).astype(np.uint8))
    with open(path, 'wb') as f: f.write(buf.tobytes())
    return path

LOUDNESS = (-16, -1.5, 11)                                 # LUFS, dBTP, LU: online video
# after voice.py has removed the room tone: presence + air to open the chest-worn lav (no de-esser: it closed the mic),
# a gentle expander between words, light compression
VOICE_FX = 'highpass=f=80,equalizer=f=4500:t=q:w=0.9:g=2,highshelf=f=9000:g=3.5,agate=threshold=0.01:ratio=2:range=0.32:attack=8:release=300:knee=6,acompressor=threshold=-22dB:ratio=2.5:attack=10:release=180'


def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode: raise RuntimeError('ffmpeg failed:\n' + r.stderr[-1500:])
    return r


# ---------- timeline ----------
def _cuts(edl):
    out, acc = [], 0.0
    for i, (a, b) in enumerate(merge_segs(edl['segs'])):
        if i: out.append(acc)
        acc += b - a
    return out


def merge_segs(segs):
    """Join segments that are contiguous in the source; what is left between them is a real cut."""
    out = []
    for s in segs:
        if out and abs(s['a'] - out[-1][1]) < 1e-3: out[-1][1] = s['b']
        else: out.append([s['a'], s['b']])
    return out


def talk_framing(edl, name, top=HEADROOM):
    """Plate height / frame height that shows the lecturer as the named framing (full, american, medium, closeup).
    Never enlarges the studio video by more than max_upscale (softness): a close-up from a small video gets wider.
    A shot asked for by hand (name ends with '*') may enlarge up to 2.4x: the lecturer chose it, softer is accepted."""
    forced = name.endswith('*'); name = name.rstrip('*')
    px, py, pw, ph = edl.get('person') or (.35, .06, .3, .9); k = edl.get('key')
    w = k.get('waist') if isinstance(k, dict) else None
    w = min(1.0, max(.3, (float(w) - py) / ph)) if w else .52           # the waist, as a share of the lecturer
    cut = float(k.get('cut', 1.0)) if isinstance(k, dict) else 1.0
    if py + ph < .97 * cut and not (isinstance(k, dict) and k.get('waist_asked')):
        w = min(w, .55)        # the whole lecturer is seen (standing or seated): the belt is never lower than this. The
                               # measure from the head's width overshoots with long hair or a hand at the head
    if w > .85 and reach_floor(edl, top): w = 1.0                       # filmed from about the waist: the whole of it
    v = {'medium': w, 'near': w * TALK_SHOTS['near'], 'closeup': w * TALK_SHOTS['closeup']}.get(name) or max(w, TALK_SHOTS.get(name, .72))
    f = (1 - top - (.03 if v >= 1 and w < .97 else 0)) / max(.15, ph * v)
    up = float((edl.get('shots_cfg') or {}).get('max_upscale', 1.6))
    cap = (max(up, 2.4) if forced else up) * edl['info']['h'] / REF_H
    return round(max(.5, min(f, max(1.0, cap)), reach_floor(edl, top)), 3)


def reach_floor(edl, top):
    """The smallest plate scale at which a lecturer filmed cut off by the bottom of the studio picture (waist, knees)
    still reaches the bottom of the frame. Smaller, they would float in the air, plain to see on a white background."""
    px, py, pw, ph = edl.get('person') or (.35, .06, .3, .9)
    k = edl.get('key'); cut = float(k.get('cut', 1.0)) if isinstance(k, dict) else 1.0     # where the screen ends below
    return (1 - top) / max(.2, cut - py) * 1.01 if py + ph > .97 * cut else 0.0


def shot_menu(edl, has_slides):
    """(talk rotation, slide rotation, notes) for this video, from 'shot_style' and the allowed 'shots'.
    Lecturer framings that come out (almost) the same size are one framing: they could not hide a cut."""
    cfg = edl.get('shots_cfg') or {}; notes = []
    style = SHOT_STYLES.get(cfg.get('style') or 'varied') or SHOT_STYLES['varied']
    talk, slide = list(style['talk']), list(style['slide'])
    allowed = [s for s in (cfg.get('allowed') or []) if s in TALK_SHOTS or s in SLIDE_SHOTS]
    if allowed:
        t2 = [s for s in talk if s in allowed] or [s for s in allowed if s in TALK_SHOTS]
        s2 = [s for s in slide if s in allowed] or [s for s in allowed if s in SLIDE_SHOTS and s != 'zoom']
        talk = t2 or ['american']; slide = s2 or ['corner']
    size = {n: talk_framing(edl, n) for n in TALK_SHOTS}
    seen, keep = {}, []
    for n in talk:                                          # one name per distinct size
        same = next((m for m in seen if abs(size[m] - size[n]) / size[m] < .12), None)
        if same and same != n: notes.append(f'{n} looks like {same} at this video size (more enlargement would blur it)'); n = same
        seen.setdefault(n, True); keep.append(n)
    talk = keep
    has_cuts = len(merge_segs(edl.get('segs') or [])) > 1
    if len(set(talk)) < 2 and not has_slides and has_cuts and not allowed:   # a cut needs a second framing, unless shots were limited
        extra = next((n for n in ('full', 'american', 'medium', 'near')
                     if all(abs(size[n] - size[m]) / size[m] >= .12 for m in talk)), None)
        extra = extra or 'closeup*'                          # lecturer small in the picture: a softer close-up beats a jump cut
        talk.append(extra); notes.append(f'added the {extra} framing: without slides a cut needs two framings')
    if edl.get('screen'): slide = [s for s in slide if s in ('side', 'corner')] or ['side']      # a moving screen recording plays in these two
    def dedupe(r): return [x for i, x in enumerate(r) if x != r[i - 1]] or r[:1]     # all the same: one is left, never none
    return dedupe(talk), dedupe(slide), notes


class _Rot:
    def __init__(self, items): self.items, self.i = items, -1
    def next(self, avoid=None):
        for _ in range(len(self.items)):
            self.i = (self.i + 1) % len(self.items)
            if self.items[self.i] != avoid: break
        return self.items[self.i]


def plan_shots(edl):
    """[(t0, t1, kind, slide_i, shot)] on the edited timeline; kind is 'talk' or 'slide', shot the framing or layout.
    Rules: a real cut always changes shot; a new slide is always shown; a shot that runs too long is split at a pause;
    a shot asked for by hand ('force_shots') runs from its moment to its length or the next cut."""
    runs = merge_segs(edl['segs'])
    cuts, acc, src_of = [], 0.0, []
    for i, (a, b) in enumerate(runs):
        if i: cuts.append(round(acc, 3))
        src_of.append((acc, acc + b - a, a)); acc += b - a
    total = round(acc, 3)
    def to_edit(t):
        for e0, e1, a in src_of:
            if a <= t <= a + (e1 - e0): return e0 + t - a
        return None
    cues = edl.get('cues') or []                         # a real pause: silence after the words (a cue that was only split
    gaps = [c[1] + .12 for k, c in enumerate(cues)         # for length runs on into the next one, mid-sentence)
            if k + 1 >= len(cues) or cues[k + 1][0] - c[1] >= .3]
    pauses = sorted({round(x, 3) for x in (to_edit(g) for g in gaps) if x is not None})
    # slide changes snap to a nearby cut, so the new slide hides the cut instead of making a flash shot beside it
    starts = []
    for sl in edl.get('slides') or []:
        t = sl['start']; near = [c for c in cuts if abs(c - t) <= 1.5]
        starts.append(round(min(near, key=lambda c: abs(c - t)) if near and t > 0 else t, 3))
    has_slides = bool(starts)
    talk, slide, notes = shot_menu(edl, has_slides)
    edl.setdefault('notes', []).extend(n for n in notes if n not in edl.get('notes', []))
    rot = dict(talk=_Rot(talk), slide=_Rot(slide)); cfg = edl.get('shots_cfg') or {}; allowed = cfg.get('allowed') or []
    def slide_at(t):
        k = 0
        for i, st in enumerate(starts):
            if st <= t + 1e-3: k = i
        return k
    def nxt(kind, fr):
        if has_slides: return ('slide', rot['slide'].next()) if kind == 'talk' else ('talk', rot['talk'].next())
        return 'talk', rot['talk'].next(avoid=fr)
    first = next((p for p in pauses if p >= 8), None) if has_slides else None
    if first and any(abs(first - st) < MIN_SHOT for st in starts[1:]): first = None   # the next slide comes anyway
    cutset, startset = set(cuts), set(starts[1:]) if has_slides else set()
    bounds = sorted(set(cuts) | startset | ({round(first, 3)} if first else set()) | {total})
    kind = 'talk'                                            # open on the lecturer, like the reference edit
    fr = 'full' if 'full' in talk else talk[0]
    while rot['talk'].items[(rot['talk'].i + 1) % len(talk)] == fr and len(set(talk)) > 1: rot['talk'].next()
    shots, t0 = [], 0.0
    for e in bounds:
        if e <= t0 + 1e-3: continue
        while True:                                          # split a long shot at the first pause past its limit
            lim = TALK_MAX if (kind == 'talk' or not has_slides) else SLIDE_MAX
            p = next((p for p in pauses if t0 + lim <= p < e - MIN_SHOT), None)
            if p is None: break
            shots.append([t0, p, kind, slide_at(t0) if has_slides else None, fr]); t0 = p
            kind, fr = nxt(kind, fr)
        shots.append([t0, e, kind, slide_at(t0) if has_slides else None, fr]); t0 = e
        if e >= total: break
        prev = (kind, fr)
        if e in cutset: kind, fr = nxt(kind, fr)             # a cut: always change shot
        if (e in startset or (first and abs(e - first) < 1e-3)) and kind != 'slide':
            kind, fr = 'slide', rot['slide'].next()          # a new slide is shown
        if e in cutset and (kind, fr) == prev and len(slide) > 1: fr = rot['slide'].next(avoid=fr)
    if has_slides and cfg.get('slides') != 'less' and ('zoom' in allowed or not allowed):
        import zoom                                          # the slide is on screen most of the time
        if any('box' not in s for s in edl['slides']): zoom.measure(edl['slides'])
        edl['slides_most'] = True; edl['pauses'] = pauses
        shots = zoom.plan(edl, total, cuts, pauses, starts, _Rot(talk), _Rot(slide))
    shots = force_shots(shots, edl.get('forced_shots') or [], cutset, slide_at if has_slides else None, total, pauses)
    shots = fix_jumps(shots, cutset, rot)
    edl['pauses'] = pauses
    if pauses: shots = between_sentences(shots, cutset, pauses, edl)
    merged = []                                              # same shot on both sides of a non-cut boundary: one shot
    for x in shots:
        if merged and x[2:] == merged[-1][2:] and round(x[0], 3) not in cutset: merged[-1][1] = x[1]
        else: merged.append(x)
    return [tuple(x) for x in merged], total


def between_sentences(shots, cutset, pauses, edl, reach=3.0, least=1.2):
    """A change of shot never lands in the middle of a sentence: each change that is not a real cut moves to the nearest
    pause within reach seconds, if both shots still last at least `least` seconds. A real cut stays where it is (the change
    of shot is what hides it). Changes that found no pause are counted in the notes."""
    out = [list(x) for x in shots]; left = 0
    for i in range(1, len(out)):
        b = out[i][0]
        if any(abs(b - c) < .02 for c in cutset) or any(abs(b - p) < .05 for p in pauses): continue
        lo, hi = out[i - 1][0] + least, out[i][1] - least
        near = sorted((p for p in pauses if lo <= p <= hi and abs(p - b) <= reach), key=lambda p: abs(p - b))
        if near: out[i - 1][1] = out[i][0] = near[0]
        else: left += 1
    if left:
        edl.setdefault('notes', []).append(f'{left} changes of shot found no pause nearby and stay inside a sentence')
    edl['mid_sentence'] = left
    return out


def force_shots(shots, forced, cutset, slide_at, total, pauses=()):
    """Lay the shots asked for by hand over the plan. A forced shot stops at the next real cut, so the cut is still
    hidden by a change of shot. It starts and ends between sentences: at the nearest pause (2.5 seconds at most)."""
    def at_pause(t, lo, hi):
        near = sorted((p for p in pauses if lo <= p <= hi and abs(p - t) <= 2.5), key=lambda p: abs(p - t))
        return near[0] if near else t
    for f_i, f in sorted(enumerate(forced), key=lambda x: x[1]['t0']):
        name = f['shot']; a = max(0.0, float(f['t0'])); b = min(total, float(f['t1']))
        a = at_pause(a, 0.0, b - 1.5); b = at_pause(b, a + 2.0, total)
        if name != 'zoom': b = min([b] + [c for c in cutset if a + .5 < c < b])      # (the lecturer is not seen in a zoom)
        nc = min([c for c in cutset if c >= b - 1e-3] + [total])
        if nc - b < 1.0: b = nc                              # no flash of the old shot before the next cut
        if b - a < 1.0: continue
        if name in SLIDE_SHOTS and slide_at is None: continue   # no slides in this video
        kind = 'talk' if name in TALK_SHOTS else 'slide'
        for x in shots:                                      # what is left of a shot after it would only flash
            if x[0] < b < x[1] and x[1] - b < 1.0: b = x[1]
        out = []
        for x in shots:
            if x[1] <= a or x[0] >= b: out.append(x); continue
            if x[0] < a: out.append([x[0], a] + x[2:])
            if x[1] > b: out.append([b, x[1]] + x[2:])
        out.append([a, b, kind, slide_at(a) if slide_at else None, name + '*' if kind == 'talk' else f'zoom:{f_i}' if f.get('area') else name])
        shots = sorted(out, key=lambda x: x[0])
    return shots


def fix_jumps(shots, cutset, rot):
    """Two equal shots on both sides of a real cut would be a jump cut: change the second one."""
    for i in range(1, len(shots)):
        if round(shots[i][0], 3) in cutset and shots[i][2:] == shots[i - 1][2:] and not str(shots[i][4]).startswith('zoom'):
            r = rot[shots[i][2]]
            shots[i][4] = r.next(avoid=shots[i][4])
            if shots[i][2] == 'talk' and shots[i][4] == shots[i - 1][4]: shots[i][4] = 'near'       # one framing only
            if shots[i][2:] == shots[i - 1][2:] and shots[i][2] == 'slide':     # one slide layout only: to the lecturer
                shots[i][2], shots[i][4] = 'talk', rot['talk'].next()
    return shots


def inserts_at_pauses(inserts, pauses, total, reach=2.5):
    """A card or picture comes in, and goes, between sentences: each moves, keeping its length, to the nearest pause
    within reach seconds of where its words are; the opening and closing stay put."""
    for x in inserts or []:
        if x.get('t0', 0) < .5 or x.get('t1', 0) > total - .5 or x.get('fixed'): continue
        near = sorted((p for p in pauses if abs(p - x['t0']) <= reach and p + (x['t1'] - x['t0']) <= total), key=lambda p: abs(p - x['t0']))
        if near and abs(near[0] - x['t0']) > .05:
            d = near[0] - x['t0']; x['t0'] = round(x['t0'] + d, 3); x['t1'] = round(x['t1'] + d, 3)
        # and goes back to the lecturer between sentences too: its end moves to a pause, rather earlier (a card video
        # runs only about a second past its slot) and never shorter than 3 seconds
        end = sorted((p for p in pauses if x['t0'] + 3 <= p <= total and -reach - 1 <= p - x['t1'] <= 1.0),
                     key=lambda p: abs(p - x['t1']) + (.5 if p > x['t1'] else 0))
        if end and abs(end[0] - x['t1']) > .05: x['t1'] = round(end[0], 3)


def insert_edges_mid_sentence(inserts, pauses, cutset, total):
    """How many starts and ends of cards and pictures fall inside a sentence (not at a pause or a cut)."""
    n = 0
    for x in inserts or []:
        for t in (x.get('t0', 0), x.get('t1', 0)):
            if .5 < t < total - .5 and not any(abs(t - p) < .3 for p in pauses) and not any(abs(t - c) < .05 for c in cutset): n += 1
    return n


def add_inserts(shots, inserts):
    """Lay the lecturer's own material (videos, pictures) over the shot plan: full frame for its length, the lecture's
    sound carries on underneath. A cut inside an insert is hidden by it."""
    if not inserts: return shots
    out = []
    ins = sorted((max(0.0, x['t0']), x['t1'], i) for i, x in enumerate(inserts))
    for t0, t1, kind, si, fr in shots:
        pieces = [(t0, t1)]
        for a, b, _ in ins:
            nxt = []
            for x, y in pieces:
                if b <= x or a >= y: nxt.append((x, y)); continue
                if a > x: nxt.append((x, a))
                if b < y: nxt.append((b, y))
            pieces = nxt
        out += [(x, y, kind, si, fr) for x, y in pieces if y - x > .04]
    for a, b, i in ins: out.append((a, b, 'media', i, None))
    out = sorted(out)
    for k, x in enumerate(out):                              # a flash of a shot beside an insert: the insert covers it
        if x[2] == 'media' or x[1] - x[0] >= .8: continue
        if any(out[j] and out[j][2] == 'media' and inserts[out[j][3]].get('lecturer') for j in (k - 1, k + 1) if 0 <= j < len(out)):
            continue                                         # beside a card: absorb_slivers decides (card length)
        if k and out[k - 1][2] == 'media':
            m = out[k - 1]; out[k - 1] = (m[0], x[1]) + m[2:]; inserts[m[3]]['t1'] = x[1]; out[k] = None
        elif k + 1 < len(out) and out[k + 1][2] == 'media':
            m = out[k + 1]; out[k + 1] = (x[0], m[1]) + m[2:]; inserts[m[3]]['t0'] = x[0]; out[k] = None
    out = [x for x in out if x]
    for k in range(len(out) - 1, 0, -1):                    # never a flash: anything shorter than half a second joins
        x = out[k]                                           # the shot before it
        if x[1] - x[0] < .5:
            m = out[k - 1]; out[k - 1] = (m[0], x[1]) + tuple(m[2:])
            if m[2] == 'media': inserts[m[3]]['t1'] = x[1]
            del out[k]
    return out


def absorb_slivers(edl, shots, max_len=1.2, spare=.95):
    """A sliver of lecturer between a card and the next shot reads as a flash: the card takes it over instead
    (each card video runs about a second past its slot)."""
    out = list(shots)
    def card(s): return s[2] == 'media' and (edl['inserts'][s[3]] or {}).get('lecturer')
    i = 0
    while i < len(out):
        s = out[i]
        if s[2] in ('talk', 'slide') and s[1] - s[0] < max_len:
            p = out[i - 1] if i else None; n = out[i + 1] if i + 1 < len(out) else None
            if p and card(p) and abs(p[1] - s[0]) < 1e-3 and s[1] - edl['inserts'][p[3]]['t0'] <= edl['inserts'][p[3]]['t1'] - edl['inserts'][p[3]]['t0'] + spare:
                out[i - 1] = (p[0], s[1], 'media', p[3], None); del out[i]; continue
            if n and card(n) and abs(n[0] - s[1]) < 1e-3 and n[1] - s[0] <= edl['inserts'][n[3]]['t1'] - edl['inserts'][n[3]]['t0'] + spare:
                ins = edl['inserts'][n[3]]; ins['t0'] = s[0]
                out[i + 1] = (s[0], n[1], 'media', n[3], None); del out[i]; continue
        i += 1
    return out


def split_cards(edl, shots):
    """Cards keep the lecturer on screen, so a card that runs over a real cut is split there (lip sync), and the card
    picks up where it was."""
    ends, acc = [], 0.0
    for a, b in merge_segs(edl['segs']): acc += b - a; ends.append(round(acc, 3))
    out = []
    for t0, t1, kind, si, fr in shots:
        ins = edl['inserts'][si] if kind == 'media' else None
        if not (ins and ins.get('lecturer')): out.append((t0, t1, kind, si, fr)); continue
        pts = [t0] + [e for e in ends if t0 + 1e-3 < e < t1 - 1e-3] + [t1]
        out += [(x, y, 'card', si, x - ins['t0']) for x, y in zip(pts, pts[1:]) if y - x > .04]
    return out




def edit_to_src(edl, t0, t1):
    acc = 0.0
    for a, b in merge_segs(edl['segs']):
        d = b - a
        if t0 < acc + d - 1e-3:                    # float edges: a shot starting at a join belongs to the NEXT run
            t0 = max(t0, acc); return a + (t0 - acc), a + (min(t1, acc + d) - acc)
        acc += d
    raise ValueError(t0)


# ---------- artwork ----------
def blueprint(path, W, H, seed=7):
    """Light, quiet city-plan background (street grids of several districts, a few avenues). Drawn with OpenCV,
    so nothing extra has to be installed on Windows."""
    import cv2
    rnd = random.Random(seed); k = W / 1920
    ink = np.zeros((H, W), np.float32)                       # how much "line" each pixel gets
    def lines(layer, pts, width):
        for p0, p1 in pts:
            cv2.line(layer, (int(p0[0]), int(p0[1])), (int(p1[0]), int(p1[1])), 1.0, max(1, int(round(width))), cv2.LINE_AA)
    R = max(W, H) * 2
    for _ in range(9):                                       # districts, each with its own street grid
        rx, ry = rnd.uniform(-.2, 1) * W, rnd.uniform(-.2, 1) * H
        rw, rh = rnd.uniform(.35, .7) * W, rnd.uniform(.35, .7) * H
        ang, step = rnd.uniform(-.5, .5), rnd.uniform(28, 52) * k
        ca, sa = math.cos(ang), math.sin(ang); layer = np.zeros_like(ink); segs = []
        x = -R
        while x < R:
            segs.append(((rx + x * ca + R * sa, ry + x * sa - R * ca), (rx + x * ca - R * sa, ry + x * sa + R * ca))); x += step * rnd.uniform(.7, 1.3)
        y = -R
        while y < R:
            segs.append(((rx - R * ca - y * sa, ry - R * sa + y * ca), (rx + R * ca - y * sa, ry + R * sa + y * ca))); y += step * rnd.uniform(.6, 1.4)
        lines(layer, segs, 1.1 * k)
        mask = np.zeros_like(ink); cv2.rectangle(mask, (int(rx), int(ry)), (int(rx + rw), int(ry + rh)), 1.0, -1)
        ink = np.maximum(ink, layer * mask * .28)
    av = np.zeros_like(ink)                                  # a few straight avenues across the districts
    for _ in range(4):
        x0, y0, ang = rnd.uniform(0, W), rnd.uniform(0, H), rnd.uniform(0, math.pi)
        lines(av, [((x0 - math.cos(ang) * R, y0 - math.sin(ang) * R), (x0 + math.cos(ang) * R, y0 + math.sin(ang) * R))], rnd.uniform(3, 6) * k)
    ink = np.maximum(ink, av * .30)
    paper = np.array(PAPER[::-1], np.float32); line = np.array((158, 148, 140), np.float32)   # BGR
    img = paper * (1 - ink[..., None]) + line * ink[..., None]
    ok, buf = cv2.imencode('.png', cv2.GaussianBlur(img, (0, 0), .6 * k).clip(0, 255).astype(np.uint8))
    with open(path, 'wb') as f: f.write(buf.tobytes())      # cv2.imwrite fails silently on Windows paths with Hebrew
    return path


def fit_slide(png, out, W, H, trim=True):
    """Slide full frame. If its shape differs, the rest is filled with the slide's own edge colour."""
    from PIL import Image
    im = Image.open(png).convert('RGB')
    a = np.asarray(im)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]).reshape(-1, 3)
    bg = tuple(int(v) for v in np.median(edge, axis=0))
    # a slide that is mostly empty (one picture in the middle of a white page): show the content, not the page
    ys, xs = np.nonzero(np.abs(a.astype(int) - np.array(bg)).sum(2) > 40)
    if len(xs) and trim:
        x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
        if (x1 - x0) * (y1 - y0) < .6 * im.width * im.height:
            m = int(.03 * max(im.width, im.height))
            im = im.crop((max(0, x0 - m), max(0, y0 - m), min(im.width, x1 + m), min(im.height, y1 + m)))
    r = min(W / im.width, H / im.height); nw, nh = round(im.width * r), round(im.height * r)
    canvas = Image.new('RGB', (W, H), bg); canvas.paste(im.resize((nw, nh), Image.LANCZOS), ((W - nw) // 2, (H - nh) // 2))
    canvas.save(out)
    return out, canvas


def accent(canvas):
    """The slide's strongest colour (its title bar, say), for the lecturer window background."""
    a = np.asarray(canvas.resize((160, 90))).reshape(-1, 3).astype(int)
    mx, mn = a.max(1), a.min(1); sat = (mx - mn) / np.maximum(mx, 1)
    cand = a[(sat > .45) & (mx > 90)]
    if len(cand) < 30: return None
    q = (cand // 32) * 32 + 16
    vals, cnt = np.unique(q, axis=0, return_counts=True)
    return tuple(int(v) for v in vals[cnt.argmax()])


def film_accent(paths, fallback):
    """One colour for the lecturer's window in the whole film: the accent that most slides share (their design), not the
    strongest colour of a picture that is on one of them."""
    from PIL import Image
    got = [a for a in (accent(Image.open(p).convert('RGB')) for p in paths) if a]
    near = lambda a, b: sum(abs(x - y) for x, y in zip(a, b)) <= 80
    if not got: return tuple(fallback)
    best = max(got, key=lambda a: sum(near(a, b) for b in got))
    return best if sum(near(best, b) for b in got) >= max(1, .4 * len(paths)) else tuple(fallback)


def ink(canvas, box):
    """Share of pixels in box that differ from the slide's background: text, pictures, lines."""
    a = np.asarray(canvas).astype(int); x0, y0, x1, y1 = box
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]).reshape(-1, 3); bg = np.median(edge, axis=0)
    reg = a[y0:y1, x0:x1].reshape(-1, 3)
    return float((np.abs(reg - bg).sum(1) > 60).mean())


def slide_layout(png, out, W, H, tw, th, blueprint_png, fallback_accent=(15, 42, 68), logos=(), cap_band=0.0, movie=None, backing=None):
    """Background picture for a slide shot, with the lecturer window's backing already painted in.
    1) The slide full frame when a corner is truly empty (the template leaves room) for the window, and the logo's corner
       and the caption band (when there are captions) are empty too.
    2) Otherwise the whole slide, smaller, on the background, with a free column for the window (and the logo) and room
       for the captions underneath: nothing on the slide is ever covered.
    logos: [(corner, w, h)] of the logo overlays (the university's first).
    movie: pictures from along the slide when it is a screen recording that plays here: what is empty must be empty in all of
    them. rect in the answer is where it plays; box, a colour for the window's backing when the window lies on top of it."""
    from PIL import Image, ImageDraw, ImageFilter
    path, canvas = fit_slide(png, out, W, H, trim=not movie)
    views = [canvas] + [fit_slide(p, out, W, H, trim=False)[1] for p in movie or [] if p != png]
    ink = lambda _, box: max(globals()['ink'](v, box) for v in views)
    m = int(H * .035); e = m // 2                                # the window sits a little in from the edge (its frame shows)
    corners = {'tl': (e, e), 'tr': (W - tw - e, e), 'bl': (e, H - th - e), 'br': (W - tw - e, H - th - e)}
    for lg in logos: corners.pop(lg[0], None)
    logo = logos[0] if logos else None
    free = {k: ink(canvas, (x, y, x + tw, y + th)) for k, (x, y) in corners.items()}
    order = [k for k in ['bl', 'br', 'tl', 'tr'] if k in corners]       # bottom left first: the logos are on top
    if cap_band: order = [k for k in order if k[0] == 't'] + [k for k in order if k[0] == 'b']
    best = min(order, key=lambda k: (free[k] > .004, order.index(k)))
    ok = free[best] <= .004 and not (cap_band and best[0] == 'b')
    if ok and cap_band: ok = ink(canvas, (0, int(H * (1 - cap_band)), W, H)) <= .004
    for c, lw, lh in logos:
        if not ok: break
        lx = W - lw - m if c[1] == 'r' else m; ly = m if c[0] == 't' else H - lh - m
        ok = ink(canvas, (lx, ly, lx + lw, ly + lh)) <= .004
    bp = Image.open(blueprint_png).convert('RGB').resize((W, H))
    if ok:
        tx, ty = corners[best]; img = canvas
        a = Image.open(png); r = min(W / a.width, H / a.height); nw, nh = int(a.width * r) // 2 * 2, int(a.height * r) // 2 * 2
        x, y = (W - nw) // 2, (H - nh) // 2
    else:
        col_right = False                                      # the free column on the left, the window at its bottom
        top = m + max([lh + m for c, lw, lh in logos if c[0] == 't' and (c[1] == 'r') != col_right] + [0])
        aw, ah = W - tw - 3 * m, H - top - m - int(H * cap_band)
        im = Image.open(png).convert('RGB'); r = min(aw / im.width, ah / im.height)
        nw, nh = int(im.width * r) // 2 * 2, int(im.height * r) // 2 * 2
        x = m if col_right else W - m - nw; y = top + (ah - nh) // 2
        img = bp.copy()
        sh = Image.new('L', (W, H), 0); ImageDraw.Draw(sh).rectangle((x + 4, y + 8, x + nw + 4, y + nh + 8), fill=110)
        img.paste(Image.new('RGB', (W, H), (60, 60, 60)), (0, 0), sh.filter(ImageFilter.GaussianBlur(10)))
        img.paste(im.resize((nw, nh), Image.LANCZOS), (x, y))
        tx = W - m - tw if col_right else m; ty = y + nh - th          # bottom-left, level with the slide's bottom edge
        for c, lw, lh in logos:
            if c[0] == 't' and (c[1] == 'r') == col_right: ty = max(ty, m + lh + m)   # never under a logo
    # window backing: the film's (else the slide's) accent colour, unless that is the colour right behind it -> background
    col = backing or accent(canvas) or fallback_accent
    behind = np.median(np.asarray(img).astype(int)[ty:ty + th, tx:tx + tw].reshape(-1, 3), axis=0)
    img = img.copy()
    same = np.abs(np.array(col) - behind).sum() < 120
    if same: img.paste(bp.crop((tx, ty, tx + tw, ty + th)), (tx, ty))
    else: img.paste(Image.new('RGB', (tw, th), col), (tx, ty))
    fw = max(3, int(H * .005))                                   # a thin frame in the theme's accent colour
    ImageDraw.Draw(img).rectangle((tx - fw, ty - fw, tx + tw + fw - 1, ty + th + fw - 1), outline=tuple(fallback_accent), width=fw)
    img.save(path)
    hx = lambda c: '0x%02x%02x%02x' % tuple(int(v) for v in c)
    back = np.median(np.asarray(img).astype(int)[ty:ty + th, tx:tx + tw].reshape(-1, 3), axis=0) if same else col
    return dict(png=path, tx=tx, ty=ty, rect=(x, y, nw, nh), box=hx(back) if ok else None, frame=(fw, hx(fallback_accent)))


BELOW = .06                                               # how much lower the head is than the slide's top: room for the arms

def slide_side(edl, png, out, W, H, bg_png, logos=(), cap_band=0.0):
    """'side': the slide as a screen with a soft shadow and the lecturer standing beside it, from the waist up: the top of
    the head a little under the top of the slide, the body down to the bottom of the frame. The slide is as large as the
    lecturer's width leaves room for, and has the same place for all the slides of a film. The answer's rect is where the
    slide lies (a screen recording plays there)."""
    from PIL import Image, ImageDraw, ImageFilter
    m = int(H * .035); edge = int(H * .024); im = Image.open(png).convert('RGB')      # edge: beside the slide and under it
    left = max([lh + m for c, w_, lh in logos if c == 'tl'] + [0]); right = max([lh + m for c, w_, lh in logos if c == 'tr'] + [0])
    low = max([lh + m for c, w_, lh in logos if c[0] == 'b'] + [int(H * cap_band)])
    top, floor = m + max(left, right), H - edge - low
    px, py, pw, ph = edl.get('person') or (.35, .06, .3, .9); info = edl['info']
    y, nw, nh = top, int(W * .6), 0
    for _ in range(3):                                       # the slide's height sets the lecturer's size, and that the slide's width
        f = side_framing(edl, y + BELOW * H, H); col = min(.29, max(.22, pw * f * H * info['w'] / info['h'] / W + .03)) * W
        r = min((W - col - edge) / im.width, (floor - top) / im.height); nw, nh = int(im.width * r) // 2 * 2, int(im.height * r) // 2 * 2
        y = (top + (floor - top - nh) // 2) // 2 * 2
    x = (W - edge - nw) // 2 * 2
    img = Image.open(bg_png).convert('RGB').resize((W, H))
    sh = Image.new('L', (W, H), 0); ImageDraw.Draw(sh).rectangle((x + 4, y + 10, x + nw + 4, y + nh + 10), fill=110)
    img.paste(Image.new('RGB', (W, H), (50, 50, 50)), (0, 0), sh.filter(ImageFilter.GaussianBlur(H * .013)))
    img.paste(im.resize((nw, nh), Image.LANCZOS), (x, y)); img.save(out)
    return dict(png=out, mode='free', f=f, cx=x / 2, top=y + BELOW * H, clip=None, rect=(x, y, nw, nh))


def side_framing(edl, y, H):
    """Plate scale of the lecturer beside a slide whose top is at y: from there to the bottom of the frame, waist up."""
    return round(talk_framing(edl, 'medium', y / H), 3)


def slide_beside(png, out, W, H, name, bg_png, logos=(), cap_band=0.0, theme=None):
    """'third': the slide in two thirds of the frame (on its own edge colour, a thin accent line between), the lecturer's
    third shows the background.
    The lecturer is on the university logo's side, so the logo sits in the headroom above them, never on the slide."""
    from PIL import Image, ImageDraw
    m = int(H * .035); side = logos[0][0][1] if logos else 'r'
    share = 1 / 3
    lw_ = int(W * share)
    reg = (W - lw_, W) if side == 'r' else (0, lw_)                       # lecturer
    sx0, sx1 = (0, W - lw_) if side == 'r' else (lw_, W)                  # slide area
    top = m + max([lh + m for c, w_, lh in logos if c[0] == 't' and c[1] != side] + [0])
    bot = m + max([lh + m for c, w_, lh in logos if c[0] == 'b' and c[1] != side] + [int(H * cap_band)])
    img = Image.open(bg_png).convert('RGB').resize((W, H))
    im = Image.open(png).convert('RGB')
    a = np.asarray(im); edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]).reshape(-1, 3)
    panel = tuple(int(v) for v in np.median(edge, axis=0))
    img.paste(Image.new('RGB', (sx1 - sx0, H), panel), (sx0, 0))
    aw, ah = sx1 - sx0 - 2 * m, H - top - bot
    r = min(aw / im.width, ah / im.height); nw, nh = int(im.width * r), int(im.height * r)
    x = sx0 + (sx1 - sx0 - nw) // 2; y = top + (ah - nh) // 2
    img.paste(im.resize((nw, nh), Image.LANCZOS), (x, y))
    acc = (theme or {}).get('accent') or (232, 116, 59)
    lx = sx1 - 3 if side == 'r' else sx0
    ImageDraw.Draw(img).rectangle((lx, 0, lx + 5, H), fill=tuple(acc))
    img.save(out)
    head = HEADROOM * H
    for c, w_, lh in logos:                                               # keep the head under the logo above it
        if c[0] == 't' and c[1] == side: head = max(head, m + lh + m * .6)
    return dict(png=out, mode='free', framing=LECTURER_IN[name], cx=(reg[0] + reg[1]) / 2, top=head, clip=reg)


def slide_inside(png, out, W, H, bg_png, logos=(), cap_band=0.0, theme=None):
    """The slide full frame and the lecturer keyed straight onto it, in a side column the slide leaves empty. A slide
    with no empty column gets the 'side' layout instead (nothing on a slide is ever covered)."""
    path, canvas = fit_slide(png, out, W, H)
    side_pref = logos[0][0][1] if logos else 'r'
    cw = int(W * .33)                                     # the lecturer takes about a third of the screen
    for side in (side_pref, 'l' if side_pref == 'r' else 'r'):
        x0 = W - cw if side == 'r' else 0
        if ink(canvas, (x0, int(H * .08), x0 + cw, H)) > .008: continue
        m = int(H * .035); head = HEADROOM * H
        for c, w_, lh in logos:
            if c[0] == 't' and c[1] == side: head = max(head, m + lh + m * .6)
        return dict(png=path, mode='free', framing=LECTURER_IN['inside'], cx=x0 + cw / 2, top=head, clip=(x0, x0 + cw))
    return None


def lecturer_out(edl, w, h):
    """The end of the lecturer's chain: size and colours, back to those of the film."""
    import engine
    return f"scale={w}:{h}:flags=lanczos+accurate_rnd:{engine.to709(edl['info'].get('space'))},format=yuva420p,{engine.AS709}"


def still_in():
    """[0:v], a drawn background, in the film's colours -> [b0]."""
    import engine
    return f'[0:v]scale={engine.to709()},format=yuv420p,{engine.AS709}[b0];'


CARD_EDGE = .43                                          # a card's text never starts left of this (cards.py .panel)

def card_edge(item):
    """Where this card's text really starts (fraction of the width): a short one leaves the lecturer more room."""
    import engine
    if 'edge' not in item:
        f = os.path.abspath(item['file']); last = engine.probe(f)['dur'] - 1.2
        empty, full = engine.frame_at(f, 0, '480:-2'), engine.frame_at(f, max(.5, last), '480:-2')
        x = np.nonzero((np.abs(full.astype(np.int16) - empty).max(2) > 40).sum(0) >= 2)[0]
        item['edge'] = round(min(.60, max(CARD_EDGE, x[0] / 480 - .01)), 3) if len(x) else CARD_EDGE
    return item['edge']


def lecturer_masks(edl, a, b, quick=False, most=24, rate=2):
    """Where the lecturer is seen during a-b, twice a second: small pictures, True = lecturer. People sway and step aside,
    so their usual place is not enough."""
    import engine
    k = edl.get('key'); info = edl['info']
    if not isinstance(k, dict): return []
    w = 480; h = int(w * info['h'] / info['w']) // 2 * 2; n = min(most, max(4, int((b - a) * rate)))
    r = subprocess.run(['ffmpeg', '-v', 'error'] + (['-skip_frame', 'nokey'] if quick else []) + ['-ss', f'{a:.3f}', '-t', f'{b - a:.3f}',
                        '-i', os.path.abspath(edl['source']), '-vf', ('' if quick else f'fps={n / (b - a):.4f},') + f'scale={w}:{h}',
                        *(['-fps_mode', 'passthrough'] if quick else []), '-an', '-pix_fmt', 'bgr24', '-f', 'rawvideo', '-'], capture_output=True)
    fr = np.frombuffer(r.stdout, np.uint8); fr = fr[:len(fr) // (w * h * 3) * w * h * 3].reshape(-1, h, w, 3)
    out = []
    for im in fr:
        m = engine._screen_diff(im, k.get('screen', 'green')) < (k['lo'] + k['hi']) / 2
        for gx, gy, gw, gh in edl.get('garbage') or []:
            m[int(gy * h):int(math.ceil((gy + gh) * h)), int(gx * w):int(math.ceil((gx + gw) * w))] = False
        out.append(m)
    return out


def centred(edl, a, b):
    """The edit list with the lecturer's place during a-b: they stand aside for minutes on end, and a frame centred on
    their usual place leaves them at its edge. Only key pictures are read, so it takes no time."""
    p = edl.get('person')
    if not p: return edl
    masks = lecturer_masks(edl, a, b, quick=True); r = reach(edl, masks, 1.0) if masks else None
    if not r: return edl
    px, py, pw, ph = p; mid = []
    for m in masks:                                          # the middle of the head in each picture
        h, w = m.shape; x = np.nonzero(m[max(0, int((py - .02) * h)):int((py + .12 * ph) * h)].sum(0) >= 3)[0]
        if len(x): mid.append((x[0] + x[-1] + 1) / 2 / w)
    c = (min(mid) + max(mid)) / 2
    return dict(edl, person=(max(px - .2, min(px + .2, c - pw / 2)), py, pw, ph))


def reach(edl, masks, f):
    """(left of the head, left and right edge of all that is seen at plate scale f, hands and elbows too), the farthest in
    any of the masks, as parts of the plate's width. None: nobody there."""
    py, ph = (edl.get('person') or (0, .06, 0, .9))[1::2]; left, body_l, right = [], [], []
    for m in masks:
        h, w = m.shape
        y0 = max(0, int((py - .02) * h)); y1 = min(h, int((py + (1 - HEADROOM) / f) * h)); yh = int((py + .12 * ph) * h)
        head = np.nonzero(m[y0:yh].sum(0) >= 3)[0]; body = np.nonzero(m[y0:y1].sum(0) >= 3)[0]
        if len(head) and len(body): left.append(head[0] / w); body_l.append(body[0] / w); right.append((body[-1] + 1) / w)
    return (min(left), min(body_l), max(right)) if left else None


def beside_card(edl, a, b, W, H, f, cx, edge=CARD_EDGE):
    """(plate scale, centre x) of the lecturer beside a card: as asked, but moved left, and smaller only if that is not
    enough, so that nothing of them reaches the card's text in any moment of the shot and the head stays whole."""
    masks = lecturer_masks(edl, a, b); info = edl['info']
    px, py, pw, ph = edl.get('person') or (.35, .06, .3, .9); c = px + pw / 2
    edge, room = (edge - .015) * W, .02 * W; low = max(reach_floor(edl, HEADROOM), .8)
    plate = lambda f: H * f * info['w'] / info['h']
    r = reach(edl, masks, f)
    if not r: return f, cx * W
    while (r[2] - r[0]) * plate(f) > edge - room and f > low:  # smaller shows more of them, elbows and hands: measured again
        f = max(low, f - .05); r = reach(edl, masks, f)
    head, left, right = r
    cx = max(cx * W, W * .008 + (c - left) * plate(f))          # the arm on the far side whole too, when there is room
    return f, max(min(cx, edge - (right - c) * plate(f)), room + (c - head) * plate(f))


def beside_slide(edl, a, b, W, H, f, top, right, text):
    """(plate scale, top of the head, [(seconds into the shot, centre x)]) of the lecturer beside a slide that starts at
    x = right and whose own text starts at x = text. What is seen of them, arms too, is kept in the middle of that space.
    People step aside while they talk: the picture follows with a slow move, on an empty background where nobody sees it,
    and only for a real step. A hand may pass in front of the slide's empty edge, never its text. In a shot with gestures
    too wide for the space the lecturer is a little smaller and lower."""
    info = edl['info']; px, py, pw, ph = edl.get('person') or (.35, .06, .3, .9); mid = px + pw / 2; got = []
    masks = lecturer_masks(edl, a, b, most=180, rate=4)
    for j, m in enumerate(masks):
        h, w = m.shape; y0, y1 = max(0, int((py - .02) * h)), min(h, int((py + (H - top) / (H * f)) * h))
        x = np.nonzero(m[y0:y1].sum(0) >= 4)[0]
        if len(x): got.append(((j + .5) * (b - a) / len(masks), x[0] / w, (x[-1] + 1) / w))
    if not got: return f, top, [(0.0, right / 2)]
    limit, edge = text - W * .012, W * .008                   # nothing of the lecturer outside these two
    around = lambda t: [g for g in got if t - .3 <= g[0] <= t + 2] or got[-1:]
    wide = [max(g[2] for g in q) - np.percentile([g[1] for g in q], 25) for q in (around(g[0]) for g in got)]
    need = float(np.percentile(wide, 75)) * H * f * info['w'] / info['h']
    if need > limit - edge:
        f, was = max(f * .93, f * (limit - edge) / need), f
        if reach_floor(edl, top / H) > f: top = H - (H - top) * f / was            # filmed to the waist: down to the frame's bottom
    pw_ = H * f * info['w'] / info['h']
    def place(part):                                          # the best place for these moments together
        l, r = np.percentile([g[1] for g in part], 25), np.median([g[2] for g in part])
        gap = max(edge, (right - (r - l) * pw_) / 2)          # the same room on both sides
        return float(min(gap + (mid - l) * pw_, limit - (max(g[2] for g in part) - mid) * pw_))
    path = [(0.0, place(around(0)))]
    for t, l, r in got[1:]:
        here = path[-1][1]; best = place(around(t))
        over = here + (r - mid) * pw_ > limit
        cut = here - (mid - l) * pw_ < 0 and best > here + .012 * W
        if over or ((cut or abs(best - here) > .03 * W) and t - path[-1][0] > 2 * STEP and b - a - t > STEP):
            path.append((max(0.0, t - STEP - .2), best))
    return f, top, path


STEP = 1.2                                                # seconds of the slow move that follows the lecturer

def follow(path, x):
    """The overlay's x (an ffmpeg expression) for a path of beside_slide: x is the place that belongs to its first point."""
    out = str(int(x))
    for (_, p), (t, q) in zip(path, path[1:]):
        out += f"{q - p:+.1f}*(1-cos(PI*clip((t-{t:.2f})/{STEP},0,1)))/2"
    return f"'{out}'"


def place_person(edl, f, cx_out, top_out, W, H, clip=None):
    """ffmpeg chain [1:v] -> [p] and the overlay position that puts the keyed lecturer at plate scale f (plate height /
    frame height), the centre of the lecturer at x = cx_out and the top of the head at y = top_out. clip=(x0, x1) keeps
    the lecturer inside that strip of the frame."""
    info = edl['info']; sw, sh = info['w'], info['h']
    px, py, pw, ph = edl.get('person') or (.35, .06, .3, .9)
    f = max(f, reach_floor(edl, top_out / H))
    ph_ = int(H * f) // 2 * 2; pw_ = int(ph_ * sw / sh) // 2 * 2
    x = int(cx_out - (px + pw / 2) * pw_); y = int(top_out - py * ph_)
    crop = ''
    if clip:
        a = max(0.0, (clip[0] - x) / pw_); b = min(1.0, (clip[1] - x) / pw_)
        if b - a < .999:
            cx_ = int(a * sw) // 2 * 2; cw = max(2, int((b - a) * sw) // 2 * 2)
            crop = f'crop={cw}:{sh}:{cx_}:0,'
            x += int(round(cx_ / sw * pw_)); pw_ = max(2, int(round(cw / sw * pw_)) // 2 * 2)
    chain = f'[1:v]fps={FPS},{garbage_chain(edl)}{crop}{key_chain(edl)},{lecturer_out(edl, pw_, ph_)}[p]'
    return chain, x, y


def talk_background(assets, f, W, H):
    """The background for a lecturer-alone framing: the closer the framing, the more the background is enlarged and
    softened, as a real camera would see it."""
    z = round(min(1.45, max(1.0, 1 + .28 * (f - 1))), 2)
    key = f'bg{z}'
    if key in assets: return assets[key]
    if z <= 1.0: assets[key] = assets['blueprint']; return assets[key]
    from PIL import Image, ImageFilter
    im = Image.open(assets['blueprint']).convert('RGB')
    cw, ch = int(W / z), int(H / z); x, y = (W - cw) // 2, (H - ch) // 2
    im = im.crop((x, y, x + cw, y + ch)).resize((W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(float(1.2 * (z - 1) * W / 960)))
    p = assets['blueprint'].replace('.png', f'_z{z}.png'); im.save(p); assets[key] = p
    return p


def edl_screen(assets): return bool(assets.get('screen'))


def slide_asset(assets, si, layout):
    """The background picture (and where the lecturer goes) of slide si in a layout; made once, when first needed."""
    k = (si, layout)
    if k in assets['layouts']: return assets['layouts'][k]
    s = assets['slide_src'][si]; W, H = assets['W'], assets['H']; wd = assets['wd']
    out = os.path.join(wd, f'slide{si:02d}_{layout}_{W}x{H}.png')
    if 'backing' not in assets: assets['backing'] = film_accent([x['png'] for x in assets['slide_src']], assets['theme']['accent'])
    if layout == 'corner' and edl_screen(assets):
        # vMix: the screen recording moves, the layout is fixed
        r = slide_layout(s['png'], out, W, H, assets['tw'], assets['th'], assets['blueprint'], assets['theme']['accent'],
                         assets['logos'], assets['cap_band'], movie=s.get('frames') or [s['png']], backing=assets['backing']); r['mode'] = 'window'
    elif layout == 'corner':
        r = slide_layout(s['png'], out, W, H, assets['tw'], assets['th'], assets['blueprint'], assets['theme']['accent'],
                         assets['logos'], assets['cap_band'], backing=assets['backing']); r['mode'] = 'window'
    elif layout == 'inside':
        r = slide_inside(s['png'], out, W, H, assets['blueprint'], assets['logos'], assets['cap_band'], assets['theme']) or slide_asset(assets, si, 'side')
    elif layout == 'side':
        r = slide_side(assets['edl'], s['png'], out, W, H, assets['blueprint'], assets['logos'], assets['cap_band'])
    else:
        r = slide_beside(s['png'], out, W, H, layout, assets['blueprint'], assets['logos'], assets['cap_band'], assets['theme'])
    assets['layouts'][k] = r
    return r


# ---------- shots ----------
def key_chain(edl):
    """Colour-difference key for the green or blue screen that engine.green_stats measured, clean enough for a white
    background. Used once per filtergraph: it continues a chain and leaves one open.
    alpha: from the screen channel minus the stronger of the other two (key soft: their average), 1 below lo, 0 above hi,
    soft between (hair, a moving hand).
    Video keeps the colour at half the size of the picture, so the raw edge is a staircase with the screen mixed into it:
    the colour is enlarged smoothly, the edge evened out and drawn in by about a pixel, where the lecturer is clean.
    Spill: the screen channel is held to the average of the other two, which takes the coloured rim off hair and
    skin; a lecturer dressed near the screen colour (spill over 12) keeps their own colour, up to the stronger one."""
    key = edl['key']
    if isinstance(key, str):                                 # an edit list from before 0.5: the screen colour only
        d = int(key[4:6], 16) - max(int(key[2:4], 16), int(key[6:8], 16)); key = dict(screen='green', lo=.15 * d, hi=.75 * d, spill=7)
    lo, hi, sp = float(key['lo']), float(key['hi']), float(key.get('spill', 7))
    sc, o1, o2 = ('g', 'r', 'b') if key.get('screen', 'green') == 'green' else ('b', 'r', 'g')
    over = 'lighten'
    if key.get('soft') and sp <= 12: (lo, hi), over = key['soft'], 'average'
    hold, plus = ('average', 0) if sp <= 12 else ('lighten', sp)
    sigma = max(.8, min(1.2, 1.5 * float((edl.get('info') or {}).get('h', REF_H)) / REF_H))   # 3 at 4K widened the hair
    pl = dict(r='[kr2]', g='[kg2]', b='[kb2]'); pl[sc] = '[ksd]'
    return ('scale=sws_flags=lanczos+accurate_rnd+full_chroma_int+full_chroma_inp,format=gbrp,extractplanes=r+g+b[kr][kg][kb];'
            + ''.join(f'[k{x}]split[k{x}1][k{x}2];' for x in 'rgb')
            + f'[k{o1}1]split[kp1][kp2];[k{o2}1]split[kq1][kq2];'
            f'[kp1][kq1]blend=all_mode={over}[kmx];[kp2][kq2]blend=all_mode={hold},'
            f"lut=c0='min(val+{plus},255)'[khd];"
            f"[k{sc}1][kmx]blend=all_mode=subtract,lut=c0='clip(255-(val-{lo})*255/{hi - lo:.3f},0,255)',"
            f"gblur=sigma={sigma:.2f},lut=c0='clip((val-130)*255/120,0,255)'[ka];"
            f'[k{sc}2][khd]blend=all_mode=darken[ksd];'
            f'{pl["g"]}{pl["b"]}{pl["r"]}[ka]mergeplanes=map0s=0:map1s=1:map2s=2:map3s=3:format=gbrap')


def credit_png(text, path, W, H, theme):
    """Small credit line for a picture from an archive (author, licence, source), as the licence asks."""
    from PIL import Image, ImageDraw
    import brand, engine
    f = brand.font(H * .022, 'Regular', theme)
    raqm = engine._has_raqm(); kw = dict(direction='rtl', language='he') if raqm and engine.has_hebrew(text) else {}
    t = text if raqm or not engine.has_hebrew(text) else engine._visual(text)
    probe = ImageDraw.Draw(Image.new('RGBA', (8, 8)))
    tw = int(probe.textlength(t, font=f, **kw)); pad = int(H * .010)
    im = Image.new('RGBA', (tw + 2 * pad, int(H * .022 * 1.45) + 2 * pad), (0, 0, 0, 150))
    ImageDraw.Draw(im).text((pad, pad), t, font=f, fill=(255, 255, 255, 235), **kw)
    im.save(path); return path


def render_media(item, t0, t1, path, W, H, crf, preset, theme=None):
    """A picture or a video of the lecturer's, full frame on a blurred copy of itself (no black bars), no sound.
    A picture from an archive carries its credit line in the bottom corner."""
    nfr = max(1, round(t1 * FPS) - round(t0 * FPS))
    f = os.path.abspath(item['file'])
    import engine
    space = 'rgb' if item.get('kind') == 'image' else engine.probe(f)['space']
    fit = (f'scale={engine.to709(space)},format=yuv420p,{engine.AS709},split[b][f];[b]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:3,eq=brightness=-0.06[bb];'
           f'[f]scale={W}:{H}:force_original_aspect_ratio=decrease[ff];[bb][ff]overlay=(W-w)/2:(H-h)/2')
    if item.get('kind') == 'image':
        cmd = ['ffmpeg', '-v', 'error', '-y', '-loop', '1', '-framerate', str(FPS), '-i', f]
    else:
        cmd = ['ffmpeg', '-v', 'error', '-y', '-ss', f"{float(item.get('from', 0)):.3f}", '-stream_loop', '-1', '-i', f]
    fc = f'[0:v]fps={FPS},{fit}'
    if item.get('credit'):
        cp = credit_png(item['credit'], path.replace('.mp4', '_credit.png'), W, H, theme)
        cmd += ['-i', cp]; m = int(H * .03)
        fc += f'[m];[m][1:v]overlay={m}:H-h-{m}'
    fc += ',format=yuv420p,setsar=1[v]'
    _run(cmd + ['-filter_complex', fc, '-map', '[v]', '-frames:v', str(nfr), '-an', '-c:v', 'libx264',
                '-preset', preset, '-crf', str(crf), *engine.COLOUR, '-r', str(FPS),
                '-video_track_timescale', '120000', path])
    return path


def _seek(t):
    """Where to open a recording so that the picture nearest to t comes first, right at the start of the shot. Opened
    between two pictures, the first one lands a frame late, and the shot began with one frame without the lecturer."""
    return f'{max(0.0, (round(t * FPS) - .25) / FPS):.4f}'


def hold_slide(slides, si, s0, dur, near=2.5):
    """(where to open the screen recording, filter that holds its picture). A shot of slide si shows only that slide: a
    shot starts or ends on a cut of the lecturer, a little before or after the recording changes, and the slide next to it
    would flash. The slide's own first (last) picture is held for that moment; everything else stays in sync."""
    one = 1 / FPS; lead = max(0.0, -s0); tail = 0.0
    cs = slides[si].get('at_screen') or 0; ce = slides[si + 1].get('at_screen') if si + 1 < len(slides) else None
    early = cs + one - s0
    if cs and 0 < early < min(near, dur - .2): lead = early
    late = s0 + dur - (ce - one) if ce else 0
    if 0 < late < min(near, dur - lead - .2): tail = late
    f = f'trim=duration={dur - lead - tail:.3f},tpad=start_duration={lead:.3f}:start_mode=clone:stop_duration={tail + 1:.3f}:stop_mode=clone,'
    return max(0.0, s0 + lead), f if lead or tail else ''


def render_shot(edl, shot, path, W, H, assets, crf, preset):
    """One shot as its own clip (video only). Returns (path, the picture behind the logo corners, or None = a photo or
    a dark card: the white logo)."""
    t0, t1, kind, si, fr = shot
    if kind == 'media': return render_media(edl['inserts'][si], t0, t1, path, W, H, crf, preset, assets.get('theme')), None
    import engine
    a, b = edit_to_src(edl, t0, t1)
    if abs((b - a) - (t1 - t0)) > .01: raise RuntimeError(f'shot {t0:.2f}-{t1:.2f} does not map to one source range: lip sync would break')
    nfr = max(1, round(t1 * FPS) - round(t0 * FPS))
    info = edl['info']; sw, sh = info['w'], info['h']
    px, py, pw, ph = edl.get('person') or (.35, .06, .3, .9)
    cx = px + pw / 2
    gb = garbage_chain(edl)
    src = os.path.abspath(edl['source'])
    common = ['-filter_complex', None, '-map', '[v]', '-frames:v', str(nfr), '-an', '-c:v', 'libx264', '-preset', preset,
              '-crf', str(crf), *engine.COLOUR, '-r', str(FPS), '-video_track_timescale', '120000', path]
    if kind == 'card':                                       # designed card behind, the lecturer beside it
        item = edl['inserts'][si]; lect = item.get('lecturer') or {}
        top = max([HEADROOM * H] + [H * .035 + lh + H * .025 for c_, _, lh in assets['logos'] if c_ == 'tl'])     # the head under the logo
        f, cx_out = beside_card(edl, a, b, W, H, float(lect.get('h') or talk_framing(edl, 'medium', top / H)), float(lect.get('cx', .24)), card_edge(item))
        chain, x, y = place_person(edl, f, cx_out, top, W, H, clip=(0, card_edge(item) * W))      # whatever was missed ends before the text
        # cards drawn before 0.8.1 are full range: read by their own tags, so they need no redrawing
        common[1] = f'[0:v]fps={FPS},scale={W}:{H}:{engine.to709("card")},setsar=1,format=yuv420p,{engine.AS709}[bg];' + chain + f';[bg][p]overlay={x}:{y}:format=auto,format=yuv420p[v]'
        _run(['ffmpeg', '-v', 'error', '-y', '-ss', _seek(float(fr)), '-i', os.path.abspath(item['file']),
              '-ss', _seek(a), '-i', src] + common)
        return path, item.get('bg') or None                 # light cards: the black logos
    if kind == 'slide' and str(fr).startswith('zoom'):
        import zoom
        at, hold = 0.0, ''
        if edl.get('screen'): at, hold = hold_slide(edl['slides'], si, a + float(edl['screen'].get('offset', 0)), b - a)
        return zoom.render(edl, shot, path, W, H, assets, crf, preset, at, hold)
    edl = centred(edl, a, b); px = edl['person'][0] if edl.get('person') else px; cx = px + pw / 2
    lay = slide_asset(assets, si, fr.rstrip('*') if fr.rstrip('*') in SLIDE_SHOTS else 'side') if kind == 'slide' else None
    if kind == 'talk':
        f = talk_framing(edl, fr)
        chain, x, y = place_person(edl, f, W / 2, H * HEADROOM, W, H)
        fc = still_in() + chain + f';[b0][p]overlay={x}:{y}:format=auto,format=yuv420p[v]'
        bg = talk_background(assets, f, W, H)
    elif lay['mode'] == 'free':
        f = lay.get('f') or talk_framing(edl, lay['framing'])
        path_x, top = None, lay['top']
        if lay.get('rect'):
            text = lay['rect'][0] + lay['rect'][2] * max(.02, (edl['slides'][si].get('box') or [.05])[0])
            f, top, path_x = beside_slide(edl, a, b, W, H, f, top, lay['rect'][0], text)
        chain, x, y = place_person(edl, f, path_x[0][1] if path_x else lay['cx'], top, W, H, lay['clip'])
        moves = bool(path_x) and len(path_x) > 1             # then by single pixels: twice the colour's detail
        fc = still_in() + chain + f';[b0][p]overlay={follow(path_x, x) if moves else x}:{y}:format={"yuv444" if moves else "auto"},format=yuv420p[v]'
        bg = lay['png']
    else:
        tw, th = lay.get('tw', assets['tw']), lay.get('th', assets['th'])
        # waist up in the window: from just above the head down to the waist, the lecturer centred
        ch = int(min(sh, (ph * .55 + .06) * sh)) // 2 * 2; cw = int(min(sw, ch * tw / th)) // 2 * 2; ch = int(cw * th / tw) // 2 * 2
        cxp = int(min(max(cx * sw - cw / 2, 0), sw - cw)); cyp = int(min(max(py * sh - .05 * sh, 0), sh - ch))
        fc = (still_in() + f'[1:v]fps={FPS},{gb}crop={cw}:{ch}:{cxp}:{cyp},{key_chain(edl)},{lecturer_out(edl, tw, th)}[p];'
              f'[b0][p]overlay={lay["tx"]}:{lay["ty"]}:format=auto,format=yuv420p[v]')
        bg = lay['png']
    extra = []
    if kind == 'slide' and edl.get('screen') and lay.get('rect'):   # vMix: the screen recording itself, in sync with the lecturer
        scr = edl['screen']; rx, ry, rw, rh = lay['rect']; box = ''
        s0 = a + float(scr.get('offset', 0))
        s0, hold = hold_slide(edl['slides'], si, s0, b - a)
        extra = ['-ss', _seek(s0), '-i', os.path.abspath(scr['path'])]
        if lay.get('box'):                                   # a window that lies on the slide itself
            fw, fc_ = lay['frame']
            box = (f",drawbox=x={lay['tx'] - fw}:y={lay['ty'] - fw}:w={tw + 2 * fw}:h={th + 2 * fw}:color={fc_}:t=fill"
                   f",drawbox=x={lay['tx']}:y={lay['ty']}:w={tw}:h={th}:color={lay['box']}:t=fill")
        fc = fc.replace('[b0][p]', '[b][p]').replace(still_in(), still_in() +
              f"[2:v]fps={FPS},{hold}scale={rw}:{rh}:flags=lanczos:{engine.to709(scr.get('space'))},setsar=1,format=yuv420p,{engine.AS709}[s];"
              f'[b0][s]overlay={rx}:{ry}{box}[b];')
    common[1] = fc
    _run(['ffmpeg', '-v', 'error', '-y', '-loop', '1', '-framerate', str(FPS), '-i', bg, '-ss', _seek(a), '-i', src] + extra + common)
    return path, bg


def screen_colour(edl):
    k = edl['key']; return k['colour'] if isinstance(k, dict) else k


def garbage_chain(edl):
    """The studio set beside the green screen (walls, floor) painted key-green before keying, so it disappears."""
    return ''.join(f'drawbox=x=iw*{gx}:y=ih*{gy}:w=iw*{gw}:h=ih*{gh}:color={screen_colour(edl)}:t=fill,'
                   for gx, gy, gw, gh in (edl.get('garbage') or []))


# ---------- logos, name tag ----------
def logo_specs(theme, W, H):
    """[(corner, w, h, {'on_light': file, 'on_dark': file})]: the university logo first (fixed on every video), then the
    course / faculty / lecturer logo. Two logos never share a corner. At least 100 px wide at full size (brand book)."""
    from PIL import Image
    out = []
    def add(files, corner, size):
        files = {k: v for k, v in files.items() if v and os.path.isfile(v)}
        if not files: return
        im = Image.open(next(iter(files.values())))
        lw = max(int(W * float(size)), int(100 * W / 1920)) // 2 * 2
        if any(c == corner for c, *_ in out): corner = corner[0] + ('l' if corner[1] == 'r' else 'r')
        out.append((corner, lw, int(lw * im.height / im.width) // 2 * 2, files))
    u = theme.get('university_logo')
    if isinstance(u, dict): add(u, theme.get('university_logo_corner') or 'tr', theme.get('university_logo_size') or .12)
    elif isinstance(u, str) and u: add({'on_light': u}, theme.get('university_logo_corner') or 'tr', theme.get('university_logo_size') or .12)
    lg = theme.get('logo')
    if lg: add({'on_light': lg} if isinstance(lg, str) else lg, theme.get('logo_corner') or 'tl', theme.get('logo_size') or .11)
    if len(out) == 2 and u and not theme.get('university_logo_size_fixed'):
        # the university's circles appear in both logos (the Dekanat logo carries them too): the same size on screen
        (c0, w0, h0, f0), (c1, w1, h1, f1) = out
        e0, e1 = emblem_share(next(iter(f0.values()))), emblem_share(next(iter(f1.values())))
        if e0 and e1:
            w = max(int(w0 * (h1 * e1) / max(1, h0 * e0)), int(100 * W / 1920)) // 2 * 2
            out[0] = (c0, w, int(w * h0 / w0) // 2 * 2, f0)
    return out


def emblem_share(png):
    """The height of a logo's top row of marks (the university's circles) as a share of the whole logo, or None."""
    from PIL import Image
    try:
        a = np.asarray(Image.open(png).convert('RGBA'))[:, :, 3] > 40
        rows = np.where(a.any(1))[0]
        if not len(rows): return None
        gaps = np.where(np.diff(rows) > max(3, a.shape[0] // 100))[0]
        end = rows[gaps[0]] if len(gaps) else rows[-1]
        return (end - rows[0] + 1) / a.shape[0]
    except Exception: return None


def corner_is_dark(png, corner, lw, lh, W, H):
    """Is the picture dark (or a photo) behind a logo corner? Then the white logo goes there, else the black one."""
    from PIL import Image
    m = int(H * .035)
    im = Image.open(png).convert('L').resize((W, H))
    x = W - lw - m if corner[1] == 'r' else m; y = m if corner[0] == 't' else H - lh - m
    a = np.asarray(im.crop((x, y, x + lw, y + lh))).astype(float)
    return a.mean() < 120 or a.std() > 55


def name_tag_png(path, W, H, name, line2, theme):
    """Lower third: the lecturer's name and their course / faculty, on a solid dark bar with an accent edge."""
    from PIL import Image, ImageDraw
    import brand, engine
    f1 = brand.font(H * .040, 'Bold', theme); f2 = brand.font(H * .026, 'Regular', theme)
    raqm = engine._has_raqm()
    def prep(t): return t if raqm or not engine.has_hebrew(t) else engine._visual(t)
    def kw(t): return dict(direction='rtl', language='he') if raqm and engine.has_hebrew(t) else {}
    d0 = ImageDraw.Draw(Image.new('RGB', (8, 8)))
    w1 = d0.textlength(prep(name), font=f1, **kw(name)); w2 = d0.textlength(prep(line2), font=f2, **kw(line2)) if line2 else 0
    pad = int(H * .022); bw = int(max(w1, w2) + 2 * pad + 8); bh = int(H * (.040 * 1.35 + (.026 * 1.5 if line2 else 0))) + 2 * pad
    im = Image.new('RGBA', (bw, bh), tuple(theme['dark']) + (255,)); d = ImageDraw.Draw(im)
    d.rectangle((bw - 8, 0, bw, bh), fill=tuple(theme['accent']) + (255,))
    d.text((bw - 8 - pad - w1, pad - int(H * .006)), prep(name), font=f1, fill='white', **kw(name))
    if line2: d.text((bw - 8 - pad - w2, pad + int(H * .040 * 1.35)), prep(line2), font=f2, fill=(220, 225, 230), **kw(line2))
    im.save(path); return path


def _ranges(spans):
    out = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] < .05: out[-1][1] = max(out[-1][1], b)
        else: out.append([a, b])
    return out


def _enable(spans):
    return "'" + '+'.join(f'between(t,{a:.3f},{b:.3f})' for a, b in spans) + "'" if spans else "'0'"


def finish_picture(edl, vid, wd, W, H, crf, preset, log=print, logos=(), dark_spans=None, tag=None, progress=None):
    """Logos, the name tag and captions go over the whole joined picture in one extra pass. Each logo switches between
    its black and white version with what is behind it (dark_spans[i]: when logo i is over something dark)."""
    import engine
    theme = theme_of(edl); caps = engine.caption_events(edl)
    if not logos and not caps and not tag: return vid
    ins, chain, last, n = ['-i', os.path.abspath(vid)], [], '0:v', 1
    m = int(H * .035)
    for i, (corner, lw, lh, files) in enumerate(logos):
        x = f'W-w-{m}' if corner[1] == 'r' else str(m); y = str(m) if corner[0] == 't' else f'H-h-{m}'
        dark = _ranges((dark_spans or {}).get(i, []))
        light_f, dark_f = files.get('on_light') or files.get('on_dark'), files.get('on_dark') or files.get('on_light')
        uses = [(light_f, None)] if light_f == dark_f else [(light_f, 'not'), (dark_f, 'in')]
        for f, when in uses:
            ins += ['-loop', '1', '-framerate', str(FPS), '-i', os.path.abspath(f)]   # a still that keeps playing
            en = '' if when is None else (f":enable='not({_enable(dark)[1:-1]})'" if when == 'not' else f':enable={_enable(dark)}')
            chain.append(f'[{n}:v]scale={lw}:{lh}:{engine.to709()},format=yuva420p,{engine.AS709}[lg{n}];[{last}][lg{n}]overlay={x}:{y}:shortest=1{en}[l{n}]')   # (one frame vanished on newer ffmpeg)
            last = f'l{n}'; n += 1
    if tag:
        png, a, b = tag
        ins += ['-loop', '1', '-framerate', str(FPS), '-i', os.path.abspath(png)]
        cap = (.14 * float(theme.get('caption_size', 1.0)) * H) if caps else 0
        chain.append(f'[{n}:v]scale={engine.to709()},format=yuva420p,{engine.AS709},fade=t=in:st={a:.2f}:d=0.4:alpha=1,fade=t=out:st={b - .4:.2f}:d=0.4:alpha=1[nt];'
                     f"[{last}][nt]overlay=W-w-{int(W * .06)}:H-h-{int(H * .09 + cap)}:shortest=1:enable='between(t,{a:.2f},{b:.2f})'[t{n}]")
        last = f't{n}'; n += 1
    if caps:
        engine.write_ass(caps, os.path.join(wd, 'cap.ass'), W, H, '16x9')
        size = float(theme.get('caption_size', 1.0))
        if size != 1.0:
            t = open(os.path.join(wd, 'cap.ass'), encoding='utf-8').read()
            fs = int(H * .046); t = t.replace(f'Style: D,Arial,{fs},', f'Style: D,Arial,{int(fs * size)},')
            open(os.path.join(wd, 'cap.ass'), 'w', encoding='utf-8').write(t)
        chain.append(f'[{last}]subtitles=cap.ass[c]'); last = 'c'                 # relative path: Windows-safe
    out = os.path.join(wd, 'video_final.mp4')
    engine.run_progress(['ffmpeg', '-v', 'error', '-y'] + ins +
                        ['-filter_complex', ';'.join(chain), '-map', f'[{last}]', '-c:v', 'libx264', '-preset', preset, '-crf', str(crf),
                         *engine.COLOUR, '-r', str(FPS), *engine.TIMEBASE, out], edl['edited_duration'], progress or (lambda f: None), wd)
    log(' '.join(x for x in [f'{len(logos)} logo(s)' if logos else '', 'name tag' if tag else '', 'captions' if caps else ''] if x))
    return out


def shot_name(s):
    return s[2] if s[2] in ('media', 'card') else str(s[4]).rstrip('*').split(':')[0]


def render_main(edl, out, W=1920, H=1080, crf=21, preset='medium', workdir=None, progress=None, log=print):
    wd = workdir or os.path.join(os.path.dirname(os.path.abspath(out)), '_work'); os.makedirs(wd, exist_ok=True)
    shots, total = plan_shots(edl)
    inserts_at_pauses(edl.get('inserts'), edl.get('pauses') or [], total)
    edl['mid_sentence'] = edl.get('mid_sentence', 0) + insert_edges_mid_sentence(
        edl.get('inserts'), edl.get('pauses') or [], {round(c, 3) for c in _cuts(edl)}, total)
    shots = split_cards(edl, absorb_slivers(edl, add_inserts(shots, edl.get('inserts'))))
    import zoom
    ends = []
    for x, y in merge_segs(edl['segs']): ends.append(round((ends[-1] if ends else 0) + y - x, 3))
    shots = zoom.steady(shots, ends)
    if edl.get('slides_most'): shots = zoom.bring_back(shots, ends, edl['pauses'], _Rot(shot_menu(edl, True)[1]))
    edl['slides_share'] = zoom.share(shots, total) if edl.get('slides') else None
    shots = zoom.split(edl, shots, ends); edl['drift'] = zoom.drifts(shots)
    th_ = theme_of(edl)
    import engine
    logos = logo_specs(th_, W, H)
    assets = dict(edl=edl, blueprint=background(os.path.join(wd, f'background_{W}x{H}.png'), W, H, th_), theme=th_, W=W, H=H, wd=wd,
                  layouts={}, slide_src=edl.get('slides') or [], logos=[l[:3] for l in logos], screen=edl.get('screen'),
                  cap_band=.14 * float(th_.get('caption_size', 1.0)) if engine.caption_events(edl) else 0.0)
    assets['tw'], assets['th'] = int(W * .16) // 2 * 2, int(H * .25) // 2 * 2      # the corner window: waist up
    log(f'{len(shots)} shots: ' + ', '.join(f"{shot_name(s)}{'' if s[3] is None or s[2] != 'slide' else '/' + str(s[3] + 1)}@{s[0]:.0f}" for s in shots))
    if edl.get('inserts'): log('inserts: ' + ', '.join(f"{os.path.basename(x['file'])}@{x['t0']:.0f}s" for x in edl['inserts']))
    clips, dark_spans = [], {}
    step = (lambda a, b: lambda f: progress(a + (b - a) * f)) if progress else (lambda a, b: lambda f: None)
    # shares of the time: the shots, the logos over the whole film, the sound. By seconds of film, not by shots: they differ
    # in length tenfold, and the time left is worked out from this
    for i, sh in enumerate(shots):
        step(0, .58)(sh[0] / total)
        sp = os.path.join(wd, f'shot{i:03d}.mp4')
        if os.environ.get('PROFCLIP_REUSE_SHOTS') == '1' and os.path.exists(sp):     # testing only
            clips.append(sp); bgp = None
        else:
            clip, bgp = render_shot(edl, sh, sp, W, H, assets, crf - 5 if crf < 24 else crf, preset); clips.append(clip)   # an in-between copy: kept close to lossless
        for k, (corner, lw, lh, files) in enumerate(logos):                       # media: a photo -> the white logo
            if bgp is None or corner_is_dark(bgp, corner, lw, lh, W, H): dark_spans.setdefault(k, []).append((sh[0], sh[1]))
    edl['shot_plan'] = [dict(t0=round(s[0], 2), t1=round(s[1], 2), kind=s[2], shot=shot_name(s), forced=isinstance(s[4], str) and s[4].endswith('*'),
                             slide=None if s[2] != 'slide' else s[3] + 1) for s in shots]
    tag = None
    nt = th_.get('name_tag')
    if nt and nt.get('name'):
        first = next((s for s in shots if s[2] == 'talk' and s[1] - s[0] >= 4), None)
        if first:
            tag = (name_tag_png(os.path.join(wd, 'name_tag.png'), W, H, nt['name'], nt.get('line2', ''), th_),
                   first[0] + .8, min(first[1] - .3, first[0] + 6.5))
    lst = os.path.join(wd, 'shots.txt')
    with open(lst, 'w', encoding='utf-8') as f:
        f.write(''.join("file '%s'\n" % os.path.abspath(c).replace('\\', '/').replace("'", "'\\''") for c in clips))
    vid = os.path.join(wd, 'video.mp4')
    _run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', vid])
    vid = finish_picture(edl, vid, wd, W, H, crf, preset, log, logos, dark_spans, tag, step(.58, .94))
    # audio: the clean mono voice, cut to the kept ranges with 30 ms fades at every join, cleaned, then set to
    # the target loudness in two passes (measure, then one linear gain: no pumping)
    import engine; voice = engine.voice_track(edl, wd, log)      # one clean mono voice from lav + boom
    runs = merge_segs(edl['segs']); n = len(runs)
    fc = [f'[0:a]asplit={n}' + ''.join(f'[a{i}]' for i in range(n)) if n > 1 else '[0:a]anull[a0]']
    for i, (a, b) in enumerate(runs):
        fc.append(f'[a{i}]atrim={a}:{b},asetpts=PTS-STARTPTS,afade=t=in:d=0.03,afade=t=out:st={max(0, b - a - .03)}:d=0.03[t{i}]')
    fc.append(''.join(f'[t{i}]' for i in range(n)) + f'concat=n={n}:v=0:a=1,{VOICE_FX},'
              'pan=stereo|c0=c0|c1=c0[aout]')  # loudness is measured on the stereo the viewer hears
    clean = os.path.join(wd, 'voice_edit.wav')
    engine.run_progress(['ffmpeg', '-v', 'error', '-y', '-i', voice, '-filter_complex', ';'.join(fc), '-map', '[aout]', '-c:a', 'pcm_s16le', clean], total, step(.95, .97))
    I, TP, LRA = LOUDNESS
    r = engine.run_progress(['ffmpeg', '-hide_banner', '-i', clean, '-af', f'loudnorm=I={I}:TP={TP}:LRA={LRA}:print_format=json',
                             '-f', 'null', '-'], total, step(.97, .985))
    m = json.loads(r[r.rindex('{'):r.rindex('}') + 1])
    ln = (f"loudnorm=I={I}:TP={TP}:LRA={LRA}:linear=true:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}")
    engine.run_progress(['ffmpeg', '-v', 'error', '-y', '-i', vid, '-i', clean, '-filter_complex',
          f'[1:a]{ln},aresample=48000[aout]',
          '-map', '0:v', '-map', '[aout]', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
          '-t', f'{total:.3f}', '-metadata', f'comment={STAMP}', '-metadata', 'encoder=ProfClip',
          '-movflags', '+faststart', out], total, step(.985, .995))
    log(f"audio: {m['input_i']} LUFS -> {I} LUFS, true peak {TP} dBTP")
    if progress: progress(1.0)
    return out, shots
