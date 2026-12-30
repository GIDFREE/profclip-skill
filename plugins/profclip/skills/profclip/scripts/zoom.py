"""The presentation in the film: how much of the time it is on screen, and close views of it.

  measure   what is on every slide: where its content is, whether it is full of small text, whether it is empty
  plan      the shots of a lecture with slides: the slide is on screen most of the time, with the lecturer in a window or
            filling the frame alone; the lecturer alone opens the film and returns for a few seconds now and then
  steady    no shot that only flashes; bring_back: the lecturer is never away for long
  region    the part of the slide that fills the frame in a zoom
  render    a zoom shot: the slide or a part of it over the whole frame, no lecturer
Nothing of a slide is ever under a logo: the slide is moved down below them, on its own background.
"""
import math, os, subprocess
import numpy as np

# seconds; each ends at the next pause in the speech. The lecturer beside the slide is the usual picture; a slide full of
# information soon fills the frame, and for longer
WIN, WIN_BUSY, ZOOM, ZOOM_BUSY = 38.0, 11.0, 8.0, 18.0
TALK_EVERY, TALK_LEN = 60.0, 6.0                              # the lecturer alone: how often, for how long at least
LEAST = 2.5                                                   # a shorter shot between two others reads as a flash
AWAY = 32.0                                                   # the longest time without the lecturer in the picture
MAX_ZOOM = 2.4                                                # of the slide; a full HD recording gets soft beyond it
PAD = .13                                                     # room around the slide, its edge colours carried on
DRIFT, DRIFT_RATE = .08, .007                                 # a slide that fills the frame moves slowly nearer or away: how much, per second
MOVE = 1.2                                                    # seconds of the move from the slide to a part of it
MW, MH = 1280, 720
TEMPLATE = [None]                                             # what measure found to be on every slide


# ---------- what is on a slide ----------
def canvas(path):
    """The slide in a 16:9 frame on its own edge colour (PIL image)."""
    from PIL import Image
    im = Image.open(path).convert('RGB'); r = min(1920 / im.width, 1080 / im.height)
    if abs(im.width / im.height - 16 / 9) < .01: return im
    a = np.asarray(im); edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]).reshape(-1, 3)
    c = Image.new('RGB', (1920, 1080), tuple(int(v) for v in np.median(edge, axis=0)))
    nw, nh = round(im.width * r), round(im.height * r)
    c.paste(im.resize((nw, nh), Image.LANCZOS), ((1920 - nw) // 2, (1080 - nh) // 2)); return c


def _ink(path):
    """(grey picture, True where something is drawn): what stands out from its surroundings, not a gradient or a pale pattern."""
    import cv2
    g = cv2.cvtColor(np.asarray(canvas(path).resize((MW, MH))), cv2.COLOR_RGB2GRAY)
    return g, _stands_out(g)


def _stands_out(g):
    import cv2
    small = cv2.resize(g, (MW // 4, MH // 4), interpolation=cv2.INTER_AREA)
    base = cv2.resize(cv2.medianBlur(small, 31), (MW, MH))
    return (np.abs(g.astype(np.int16) - base) > 26) & ~_paper(g)


GRID = [None]


def _paper(g):
    """True on the slide's own background, a flat colour or a gradient. Between two dark pictures it stands out from what is
    around it, and the gap would count as drawn."""
    import cv2
    if GRID[0] is None:
        y, x = np.mgrid[-1:1:90j, -1:1:160j]; GRID[0] = np.stack([np.ones_like(x), x, y, x * y, x * x, y * y], -1).reshape(-1, 6)
    v = cv2.resize(g, (160, 90), interpolation=cv2.INTER_AREA).reshape(-1).astype(np.float32); G = GRID[0]
    n = np.bincount(v.astype(int) // 8, minlength=32); fit = np.full(len(v), n.argmax() * 8 + 4.0); ok = np.abs(v - fit) < 28
    for _ in range(4):
        if ok.sum() < .25 * len(v): return np.zeros(g.shape, bool)          # a photo over the whole slide: no background to speak of
        fit = G @ np.linalg.lstsq(G[ok], v[ok], rcond=None)[0]; ok = np.abs(v - fit) < 12
    return np.abs(g - cv2.resize(fit.reshape(90, 160).astype(np.float32), (g.shape[1], g.shape[0]))) < 14


def _blank(m):
    import cv2
    c = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 25), np.uint8))
    st = cv2.connectedComponentsWithStats(c)[2][1:]
    return bool(sum(int(x[4]) for x in st if x[4] >= 250) < .002 * MW * MH)


def empty_spells(edl):
    """slide['spells']: [[t0, t1]] (edited time) while a slide that has content stands empty in the screen recording: before
    its first line comes up, or after a title has gone."""
    import cv2, screen
    off = float(edl['screen'].get('offset', 0)); S = edl['slides']
    def edited(t):
        acc = 0.0
        for sg in edl['segs']:
            if t <= sg['b']: return acc + max(0.0, t - sg['a'])
            acc += sg['b'] - sg['a']
        return acc
    for i, s in enumerate(S):
        if not s.get('partly'): continue
        t0 = s['at_screen'] + .3; t1 = S[i + 1]['at_screen'] if i + 1 < len(S) else s['at_screen'] + s['end'] - s['start']
        step = 2; r = subprocess.run([screen.FF, '-v', 'error', '-ss', f'{t0:.3f}', '-t', f'{max(1.0, t1 - t0):.3f}', '-i', edl['screen']['path'], '-vf',
                                      f'fps={step},scale={MW}:{MH},format=gray', '-an', '-f', 'rawvideo', '-'], stdout=subprocess.PIPE)
        a = np.frombuffer(r.stdout, np.uint8); a = a[:len(a) // (MW * MH) * MW * MH].reshape(-1, MH, MW)
        e = [_blank(_stands_out(g) & ~TEMPLATE[0]) for g in a] + [False]; k = 0; got = []
        while k < len(a):
            n = k
            while e[n]: n += 1
            if n > k:
                x = edited((s['at_screen'] if k == 0 else t0 + k / step) - off); y = edited((t0 + n / step if n < len(a) else t1) - off)
                if y - x > LEAST: got.append([round(x, 3), round(y, 3)])
            k = n + 1
        s['spells'] = got


def measure(slides):
    """Adds to every slide: box (x0, y0, x1, y1: its content, parts of the slide, without the template's header and
    footer), busy (many small letters), empty (nothing but the template) and clear (the rows with
    nothing on them)."""
    import cv2
    got = []
    for s in slides:
        maps = [_ink(p) for p in dict.fromkeys(s.get('frames') or [s['png']])]
        got.append((np.any([m for _, m in maps], axis=0), maps[-1][1], maps[-1][0], [x for _, x in maps]))
    template = np.zeros((MH, MW), bool)
    if len(got) >= 4:                                         # the same drawing at the same place on most slides
        g = np.stack([x[2] for x in got[::max(1, len(got) // 24)]]); mid = np.median(g, axis=0)
        same = np.mean([cv2.absdiff(x, mid.astype(np.uint8)) < 20 for x in g], axis=0) >= .7
        drawn = np.mean([x[1] for x in got], axis=0) >= .6
        template = cv2.dilate((same & drawn).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        if len(got) < 12: template[int(.12 * MH):int(.9 * MH), int(.05 * MW):int(.95 * MW)] = False     # so few slides may share words, too
    TEMPLATE[0] = template
    for s, (m, last, _, each) in zip(slides, got):
        c = cv2.morphologyEx((m & ~template).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 25), np.uint8))
        k, _, st, _ = cv2.connectedComponentsWithStats(c)
        st = [x for x in st[1:] if x[4] >= 250]               # letters joined into words; dots and dust left out
        s['empty'] = bool(sum(int(x[4]) for x in st) < .002 * MW * MH)
        _, _, let, _ = cv2.connectedComponentsWithStats((last & ~template).astype(np.uint8))
        rows = np.nonzero(np.convolve(m.sum(1) >= 3, np.ones(7), 'same') == 0)[0]     # rows with nothing on them, some room around
        s['clear'] = [round(float(v) / MH, 3) for v in rows]
        s['partly'] = not s['empty'] and any(_blank(x & ~template) for x in each)    # empty for part of its time
        s['busy'] = int(((let[1:, 3] >= 5) & (let[1:, 3] <= 34) & (let[1:, 2] <= 60)).sum()) >= 120
        s['box'] = ([round(float(v), 3) for v in (min(x[0] for x in st) / MW, min(x[1] for x in st) / MH, max(x[0] + x[2] for x in st) / MW,
                                               max(x[1] + x[3] for x in st) / MH)] if st else [0, 0, 1, 1])
    return slides


# ---------- the plan ----------
def plan(edl, total, cuts, pauses, starts, talk, win):
    """[[t0, t1, kind, slide, shot]]. talk, win: the rotations of the lecturer's framings and of the layouts that show slide
    and lecturer. A cut is hidden as always: by a change of shot, or inside a zoom, where the lecturer is not seen."""
    slides = edl['slides']; out = []
    def pause(a, b): return next((p for p in pauses if a <= p <= b), None)
    def add(a, b, *x):
        if b - a > .04: out.append([a, b, *x])
    def alone(a, b, i):
        while a < b - .04:
            prev = out[-1][4] if out and out[-1][2] == 'talk' else None
            c = next((c for c in cuts if a + .04 < c < b), b)
            p = pause(a + 22, c - 3); e = p or c
            f = talk.next(avoid=prev)
            if f == prev and any(abs(c - a) < .01 for c in cuts): f = 'near'     # one framing only: a little nearer hides the cut
            add(a, e, 'talk', i, f); a = e
    def back(q, e, up):                                       # time for the lecturer alone, with no cut that would make it a flash
        return q - seen >= TALK_EVERY and q - up >= 20 and e - q >= 14 and not any(q + .04 < c < q + 4 for c in cuts)
    seen = 0.0                                                # the end of the last time the lecturer was alone
    first = pause(8, 20) or 10.0
    parts = []                                                # (start, end, slide, empty)
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else total; p = s
        for x, y in [[s, e]] if slides[i].get('empty') else slides[i].get('spells') or []:
            x, y = max(x, p), min(y, e)
            if y - x <= LEAST and not slides[i].get('empty'): continue
            if x - p < LEAST: x = p                           # no flash of the slide around it
            if e - y < LEAST: y = e
            if x > p: parts.append((p, x, i, False))
            parts.append((x, y, i, True)); p = y
        if e > p: parts.append((p, e, i, False))
    for s, e, i, empty in parts:
        p = s; sl = slides[i]
        if e - s <= .04: continue
        if empty: alone(s, e, i); seen = e; continue          # an empty slide says less than the lecturer
        if s < .04 and e > first + 3: alone(0, first, i); seen = p = first
        busy = sl.get('busy'); up = p
        mode = 'zoom' if out and out[-1][2] == 'slide' and out[-1][4] != 'zoom' and any(abs(c - p) < .01 for c in cuts) else 'win'
        while p < e - .04:
            if mode == 'win':
                c = next((c for c in cuts if p + .04 < c < e), None)
                if c and c - p < 3: mode = 'zoom'; continue           # too short to be a shot: the zoom covers the cut
                w = WIN_BUSY if busy else WIN
                q = pause(p + w, p + w + 12) or p + w + 12
                if c and c < q: q = c
                elif e - q < 5: q = c or e
                q = min(q, e); add(p, q, 'slide', i, win.next())
                mode = 'talk' if back(q, e, up) else 'zoom'
            elif mode == 'zoom':
                w = ZOOM_BUSY if busy else ZOOM
                q = pause(p + w, p + w + 10) or p + w + 10
                if e - q < 5: q = e
                q = min(q, e); add(p, q, 'slide', i, 'zoom')
                mode = 'talk' if back(q, e, up) else 'win'
            else:
                q = pause(p + TALK_LEN, p + 12) or p + 9
                q = min([q, e] + [c for c in cuts if p + 3 < c < q])
                alone(p, q, i); seen = q; mode = 'win'
            p = q
    if total >= 60:                                           # the last words are said by the lecturer, not over a slide
        t = pause(total - 14, total - 6) or total - 8
        for x in out:
            if x[0] < t < x[1] and t - x[0] < LEAST: t = x[0]
        i = max((x[3] for x in out if x[0] < t), default=0); out = [[x[0], min(x[1], t), *x[2:]] for x in out if x[0] < t - .04]
        alone(t, total, i)
    return out


def _plain(x): return x[2] == 'slide' and x[4] == 'zoom'


def _joined(shots):
    """Two zooms to the same slide, one after the other, are one shot."""
    out = []
    for x in shots:
        if out and _plain(x) and _plain(out[-1]) and x[3] == out[-1][3]: out[-1] = (out[-1][0], x[1], *x[2:])
        else: out.append(tuple(x))
    return out


def steady(shots, ends):
    """No flashes: a shot that is over at once gives its time to the shot before or after it, whichever can take it. A
    shot with the lecturer cannot run over a cut; a zoom can. Cards, pictures and shots asked for by hand stay."""
    out = _joined(shots); i = 0
    def cut(t): return any(abs(e - t) < .02 for e in ends)
    def takes(y, x, t):
        if y[2] not in ('talk', 'slide'): return False
        zoomed = str(y[4]).startswith('zoom')
        return (y[2] == 'talk' or y[3] == x[3]) and (zoomed or not cut(t) and not any(x[0] + .02 < e < x[1] - .02 for e in ends))
    while i < len(out):
        x = out[i]; p = out[i - 1] if i else None; n = out[i + 1] if i + 1 < len(out) else None
        if x[2] in ('talk', 'slide') and x[1] - x[0] < LEAST and not str(x[4]).endswith('*') and ':' not in str(x[4]):
            new = p and n and n[2] == 'slide' and p[2] == 'talk' and x[2] == 'slide'     # the slide is what comes next anyway: not later
            order = [(n, 1), (p, -1)] if new else [(p, -1), (n, 1)]
            for y, side in order:
                if y and takes(y, x, x[0] if side < 0 else x[1]):
                    out[i + side] = (y[0], x[1], *y[2:]) if side < 0 else (x[0], y[1], *y[2:])
                    del out[i]; i = max(0, i - 2); break
            else: i += 1
            continue
        i += 1
    return _joined(out)


def bring_back(shots, ends, pauses, layouts):
    """Where the slide alone would fill the frame for longer than AWAY, the lecturer's window comes back for a while. Zooms
    asked for by hand are not touched."""
    todo, out, seen = [tuple(x) for x in shots], [], 0.0
    while todo:
        x = todo.pop(0)
        if not (x[2] == 'slide' and str(x[4]).startswith('zoom')):
            out.append(x)
            if x[2] in ('talk', 'card') or x[2] == 'slide': seen = x[1]
            continue
        a, b = x[:2]; gone = b                                # until when the lecturer would be away
        for y in todo:
            if y[2] == 'slide' and str(y[4]).startswith('zoom') or y[2] == 'media': gone = y[1]
            else: break
        best = None
        if _plain(x) and gone - seen > AWAY:
            for t in sorted({a, *(v for v in [*ends, *pauses] if a + 4 <= v <= b - 6)}):
                if t < seen + 8 or t - a and t - a < 4: continue
                z = min([b] + [e for e in ends if e > t + .04])
                q = next((v for v in pauses if t + 9 <= v <= min(z, t + 20)), min(z, t + 16))
                if z - q < 4: q = z
                if b - q < 4 and z >= b - .02: q = b
                if q - t >= 6: best = (t, q); break
        if best is None: out.append(x); continue
        t, q = best
        if t - a > .04: out.append((a, t, *x[2:]))
        out.append((t, q, 'slide', x[3], layouts.next())); seen = q
        if b - q > .04: todo.insert(0, (q, b, *x[2:]))
    return out


def split(edl, shots, ends):
    """A zoom goes on over a cut, but every clip comes from one place in the recording: one clip on each side. A zoom to a
    part of the slide opens with a short move to it, a clip of its own ('>')."""
    out = []
    for t0, t1, kind, si, fr in shots:
        if kind != 'slide' or not str(fr).startswith('zoom'): out.append((t0, t1, kind, si, fr)); continue
        pts = [t0] + [e for e in ends if t0 + .04 < e < t1 - .04] + [t1]
        if ':' in fr and pts[1] - t0 > MOVE + .5: out.append((t0, t0 + MOVE, kind, si, fr + '>')); pts[0] = t0 + MOVE
        out += [(a, b, kind, si, fr) for a, b in zip(pts, pts[1:])]
    return out


def drifts(shots):
    """{start of a zoom clip: (from, to, seconds)}: the slow movement of a slide that fills the frame, 0 = its widest view,
    1 = its nearest. Clips of one zoom (it goes on over a cut) share one movement. Nearer and away take turns; after the
    move to a part of the slide it is always nearer."""
    out, i, turn = {}, 0, 0
    while i < len(shots):
        if shots[i][2] != 'slide' or not str(shots[i][4]).startswith('zoom'): i += 1; continue
        name = shots[i][4].rstrip('>'); j = i
        while j < len(shots) and shots[j][2] == 'slide' and shots[j][3] == shots[i][3] and str(shots[j][4]).rstrip('>') == name: j += 1
        clips = [s for s in shots[i:j] if not s[4].endswith('>')]
        for s in shots[i:j]:
            if s[4].endswith('>'): out[round(s[0], 3)] = (0.0, 0.0, clips[-1][1] - clips[0][0] if clips else 0.0)
        if clips:
            a, d = clips[0][0], clips[-1][1] - clips[0][0]; nearer = turn % 2 == 0 or len(clips) < j - i; turn += 1
            for s in clips:
                p, q = (s[0] - a) / d, (s[1] - a) / d
                out[round(s[0], 3)] = (p, q, d) if nearer else (1 - p, 1 - q, d)
        i = j
    return out


def slow_views(view, box, top, bottom, seconds):
    """(widest, nearest) view of the slow movement around a view: the content stays whole in both, and so in between, below
    the logos and off the frame's sides. The view does not go over the slide's edge if it was not there already; a slide
    with no room at all stays still."""
    x, y, k = view; more = min(DRIFT, DRIFT_RATE * seconds); x0, y0, x1, y1 = box
    lo_x, hi_x, lo_y, hi_y = min(0, x), max(1, x + k), min(0, y), max(1, y + k)
    side = min(.014, (x0 - x) / k, (x + k - x1) / k)          # (what the view itself leaves is always enough)
    up, down = min(top, (y0 - y) / k), min(bottom, (y + k - y1) / k)
    def at(f):
        n = k * f
        if n > min(hi_x - lo_x, hi_y - lo_y) + 1e-9: return None
        p = min(max(x + (k - n) / 2, lo_x), hi_x - n); q = min(max(y + (k - n) / 2, lo_y), hi_y - n)
        p = min(max(p, x1 - n * (1 - side)), x0 - n * side); q = min(max(q, y1 - n * (1 - down)), y0 - n * up)
        inside = lo_x - 1e-9 <= p <= hi_x - n + 1e-9 and lo_y - 1e-9 <= q <= hi_y - n + 1e-9
        whole = p + n * (1 - side) >= x1 - 1e-9 and q + n * (1 - down) >= y1 - 1e-9
        return (p, q, n) if inside and whole else None
    wide = near = (x, y, k)
    for i in range(1, 21):
        v = at(1 + more * i / 20)
        if not v: break
        wide = v
    for i in range(1, 21):
        if wide[2] / k * (1 + more * i / 20) > 1 + more: break
        v = at(1 / (1 + more * i / 20))
        if not v or v[2] < 1 / MAX_ZOOM: break
        near = v
    return (wide, near) if wide[2] > near[2] * 1.012 else ((x, y, k), (x, y, k))


def share(shots, total):
    """Part of the lecture in which the slide is on screen."""
    return round(sum(s[1] - s[0] for s in shots if s[2] == 'slide') / max(total, .1), 2)


# ---------- the picture ----------
def region(box, top, bottom=.04, side=.035, middle=False):
    """(x, y, k): the 16:9 part of the slide, k of its width, that shows box as large as it goes below the logos (top) and
    above the captions (bottom); x and y may start outside the slide. middle: in the middle of the frame, also beside the slide's edge."""
    x0, y0, x1, y1 = box; m = .012
    x0, y0, x1, y1 = max(0, x0 - m), max(0, y0 - m), min(1, x1 + m), min(1, y1 + m)
    k = max((x1 - x0) / (1 - 2 * side), (y1 - y0) / (1 - top - bottom), 1 / MAX_ZOOM); k = min(k, 1 + 2 * PAD)
    free = max(0.0, k * (1 - top - bottom) - (y1 - y0))
    y = y0 - k * top - free / 2; x = (x0 + x1) / 2 - k / 2
    y = max(-PAD, min(y, max(1 - k, y1 + k * bottom - k)))    # not below the slide's own bottom edge when it can be helped
    x = min(max(x, -PAD), 1 + PAD - k) if middle else min(max(x, 0), 1 - k) if k <= 1 else (1 - k) / 2
    return x, y, k


def whole_area(path, area):
    """area grown until no line, table or picture is cut at its edges: (x0, y0, x1, y1). The slide's design (a strip along
    an edge, a frame around the slide, what is on every slide) is not content and holds nothing up."""
    import cv2
    g, m = _ink(path); drawn = m
    if TEMPLATE[0] is not None: m = m & ~TEMPLATE[0]
    m = m.astype(np.uint8); _, lab, st, _ = cv2.connectedComponentsWithStats(m)
    for i, (x, y, w, h, n) in enumerate(st[1:], 1):
        edge = x < .02 * MW or y < .03 * MH or x + w > .98 * MW or y + h > .97 * MH
        strip = edge and (w > .3 * MW and h < .15 * MH or h > .4 * MH and w < .12 * MW)
        if strip or w > .7 * MW and h > .7 * MH and n < .15 * w * h: m[lab == i] = 0
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 23), np.uint8))      # letters joined into lines
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(m)[2][1:]:
        if w > .06 * MW and h > .08 * MH and w * h < .5 * MW * MH: m[y:y + h, x:x + w] = 1         # a picture, a chart: one piece
    x, y, w, h = area; b = [int(x * MW), int(y * MH), min(MW, int((x + w) * MW)), min(MH, int((y + h) * MH))]
    def ink(k, at):                                           # is something drawn across this edge, when it is there
        x0, y0, x1, y1 = b
        if k in (0, 2): c = max(0, min(MW - 1, at - (k == 2))); return m[y0:y1, max(0, c - 3):c + 4].any()
        c = max(0, min(MH - 1, at - (k == 3))); return m[max(0, c - 1):c + 2, x0:x1].any()
    lim = (0, 0, MW, MH); start = list(b); moved, turns = True, 0
    while moved:
        moved = False; turns += 1
        for k in range(4):
            if b[k] == lim[k] or not ink(k, b[k]): continue
            out = 1 if k > 1 else -1; size = (MW, MH)[k % 2]; at = b[k]
            while at != lim[k] and ink(k, at): at = max(0, at - 2) if out < 0 else min(size, at + 2)
            # far to go: something that only reaches into the area is left out, as long as most of the area stays
            if abs(at - start[k]) > .15 * size and turns < 8:
                far = b[(k + 2) % 4]; keep = far - out * -1 * .6 * abs(start[k] - start[(k + 2) % 4]); v = start[k]
                while (v - keep) * out > 0 and ink(k, v): v -= 2 * out
                if (v - keep) * out > 0: at = v
            if at != b[k]: b[k] = at; moved = True
    ys, xs = np.nonzero(m[b[1]:b[3], b[0]:b[2]])              # and only as large as what is drawn in it
    if len(xs) > 200:
        x0, y0 = b[0], b[1]; b = [x0 + int(xs.min()), y0 + int(ys.min()), x0 + int(xs.max()) + 1, y0 + int(ys.max()) + 1]; at = list(b)
        soft = g.astype(np.int16); paper = _paper(g); other = ~paper if paper.any() else drawn     # a coloured strip is no background
        for k in range(4):                                    # each edge on the cleanest line of the empty strip around it:
            step = 1 if k > 1 else -1; best = (1e9, at[k])    # that line is carried on over the rest of the frame
            for n in range(3, 40):
                e = at[k] + n * step; v = e - (k > 1)
                if not 0 <= v < (MW, MH)[k % 2]: break
                cut = slice(at[1], at[3]) if k % 2 == 0 else slice(at[0], at[2])
                line = drawn[cut, v] if k % 2 == 0 else drawn[v, cut]
                if line.any() or (other[cut, v] if k % 2 == 0 else other[v, cut]).mean() > .3: break
                line = soft[cut, v] if k % 2 == 0 else soft[v, cut]
                best = min(best, (int(np.abs(np.diff(line)).sum()) + abs(n - 12), e))
            b[k] = best[1]
    return tuple(float(v / w) for v, w in zip(b, (MW, MH, MW, MH)))


def background(path):
    """The slide's own background without anything on it, its decoration included (320x180 RGB): what is around a part of the
    slide that is shown alone. None when a photo fills the slide."""
    import cv2
    im = np.asarray(canvas(path).resize((MW, MH))); g, m = _ink(path); paper = _paper(g)
    if paper.mean() < .3: return None
    m = cv2.dilate(m.astype(np.uint8), np.ones((15, 15), np.uint8)) > 0; ok = cv2.resize((paper & ~m).astype(np.float32), (320, 180), interpolation=cv2.INTER_AREA)
    ok = np.where(ok > .95, 1, 0).astype(np.float32); a = cv2.resize(im, (320, 180), interpolation=cv2.INTER_AREA).astype(np.float32)
    out = np.full_like(a, a[ok > 0].mean(0)); w0 = np.zeros((180, 320), np.float32)
    for sigma in (90, 30, 12):                                # from far to near: close to what is there, smooth where nothing is
        w = cv2.GaussianBlur(ok, (0, 0), sigma); near = cv2.GaussianBlur(a * ok[..., None], (0, 0), sigma) / np.maximum(w, 1e-4)[..., None]
        t = np.clip(w * 4, 0, 1)[..., None]; out = out * (1 - t) + near * t
    return np.clip(out, 0, 255).astype(np.uint8)


def around(path, box, sw, sh, px, py, name):
    """(picture of the background, mask of the part) for the slide's canvas with its margins, as files; None: no background."""
    import cv2
    from PIL import Image
    b = background(path)
    if b is None: return None
    cw, ch = sw + 2 * px, sh + 2 * py
    full = np.pad(cv2.resize(b, (sw, sh), interpolation=cv2.INTER_CUBIC), ((py, py), (px, px), (0, 0)), 'edge')
    x0, y0, x1, y1 = [v * n + q for v, n, q in zip(box, (sw, sh, sw, sh), (px, py, px, py))]; soft = sw * .008
    ramp = lambda n, a, z: np.clip(np.minimum(np.arange(n) - a, z - np.arange(n)) / soft, 0, 1)
    mask = np.minimum(ramp(cw, x0, x1)[None, :], ramp(ch, y0, y1)[:, None]) * 255
    Image.fromarray(full).save(name + '_bg.png'); Image.fromarray(mask.astype(np.uint8)).save(name + '_mask.png')
    return name + '_bg.png', name + '_mask.png'


def render(edl, shot, path, W, H, assets, crf, preset, src_at, hold):
    """One zoom clip. src_at, hold: where the screen recording opens and the filter that holds its picture (compose.hold_slide)."""
    import compose, engine
    t0, t1, _, si, fr = shot; s = edl['slides'][si]; F = compose.FPS; n = max(1, round(t1 * F) - round(t0 * F))
    if 'box' not in s: measure(edl['slides'])
    m = .035; top = max([m + lh / H + .012 for c, lw, lh in assets['logos'] if c[0] == 't'] + [.05])
    bottom = max([m + lh / H + .012 for c, lw, lh in assets['logos'] if c[0] == 'b'] + [assets['cap_band'], .04])
    whole = region(s['box'], top, bottom); part = None
    if ':' in fr:
        box = whole_area((s.get('frames') or [s['png']])[-1], edl['forced_shots'][int(fr.rstrip('>').split(':')[1])]['area'])
        top_ = .04; part = region(box, top_, bottom, middle=True)                           # between the two logos, if it is narrow enough for that
        in_view = [(v - part[0]) / part[2] for v in (box[0], box[2])]; side = lambda c: max([m * H / W + lw / W + .012 for q, lw, lh in assets['logos'] if q == c] + [0])
        if in_view[0] < side('tl') or in_view[1] > 1 - side('tr'): part = region(box, top, bottom, middle=True); top_ = top
        size = lambda q: (q[2] - q[0]) * (q[3] - q[1])
        if part[2] > .85 * whole[2] and size(box) > .6 * size(s['box']): part = None     # it is the whole slide, or nearly
    x, y, k = part or whole
    d0, d1, long_ = (edl.get('drift') or {}).get(round(t0, 3)) or (1.0, 1.0, 0.0); (xw, yw, kw), (x, y, k) = slow_views((x, y, k), box if part else s['box'], top_ if part else top, bottom, long_)
    scr = edl.get('screen')
    if scr:
        sw, sh = scr['w'], scr['h']; inp = ['-ss', compose._seek(src_at), '-i', os.path.abspath(scr['path'])]; space = scr.get('space')
    else:
        png = os.path.join(assets['wd'], f'zoom{si:02d}.png'); im = canvas(s['png']); im = im.crop((0, 0, im.width // 2 * 2, im.height // 2 * 2)); im.save(png)
        sw, sh = im.size; inp = ['-loop', '1', '-framerate', str(F), '-i', png]; space, hold = 'rgb', ''
    even = lambda v: int(round(v / 2)) * 2
    px, py = even(sw * PAD), even(sh * PAD); cw, ch = sw + 2 * px, sh + 2 * py; move = bool(part) and fr.endswith('>')
    def kept(x0, y0, x1, y1):
        """Only this part of the slide, its edges carried on over the rest: nothing else is under a logo or cut at the side."""
        x0, y0 = min(even(sw * x0), sw - 16), min(even(sh * y0), sh - 16); x1, y1 = max(even(sw * x1), x0 + 16), max(even(sh * y1), y0 + 16)
        l, t, r, b = px + x0, py + y0, cw - px - min(x1, sw), ch - py - min(y1, sh)
        # fillborders refuses a border of over half the picture: a larger picture for a moment
        w2, h2 = max(cw, 2 * l, 2 * r), max(ch, 2 * t, 2 * b); dx, dy = (w2 - cw) if l > r else 0, (h2 - ch) if t > b else 0
        ox, oy = (w2 - cw - dx), (h2 - ch - dy)
        return (f'crop={cw - l - r}:{ch - t - b}:{x0}:{y0},pad={w2}:{h2}:{ox + l}:{oy + t},'
                f'fillborders=left={ox + l}:right={r + dx}:top={oy + t}:bottom={b + dy}:mode=smear,crop={cw}:{ch}:{ox}:{oy}')
    # what is above the view (the slide's header, a line of text) would end up under the logos: the empty background right
    # above the content is carried up over it
    row = max([v for v in s['clear'] if v <= s['box'][1]] + [0.0])
    alone = around((s.get('frames') or [s['png']])[-1], box, sw, sh, px, py, path.replace('.mp4', '')) if part else None
    if alone: inp += [v for q in alone for v in ('-loop', '1', '-framerate', str(F), '-i', q)]
    def only(src, out):                                       # the part of the slide, alone on the slide's own background
        if not alone: return f'{src}{kept(*box)}{out}'
        return (f"[1:v]scale={cw}:{ch}:{engine.to709('rgb')},format=yuv420p[g];[2:v]format=gray[k];"
                f'{src}pad={cw}:{ch}:{px}:{py},format=yuva420p[p0];[p0][k]alphamerge[p1];[g][p1]overlay=format=yuv420,format=yuv420p{out}')
    fc = f'[0:v]fps={F},{hold}scale={sw}:{sh}:{engine.to709(space)},format=yuv420p,'
    if move:                                                  # the rest of the slide fades while the view moves in
        fc += (f"split[a0][b0];[a0]{kept(0, row, 1, 1)}[a];{only('[b0]', '[b]')};"
               f"[a][b]blend=all_expr='A+(B-A)*clip((T/{(n - 1) / F:.4f}-.35)/.6,0,1)',")
    elif part: fc += f"null[b0];{only('[b0]', '[b]')};[b]"
    else: fc += kept(0, row, 1, 1) + ','
    if move:                                                  # eased from the slide to its part, drawn at twice the size: no steps
        x, y, k = xw, yw, kw                                   # the slow movement goes on from here
        x2, y2, k2 = whole; e = f'(1-cos(PI*min(1,on/{max(1, n - 1)})))/2'
        mix = lambda a, b: f'({a:.5f}+({b - a:.5f})*{e})'
        fc += (f"scale={2 * cw}:{2 * ch},zoompan=z='{cw / sw:.5f}/{mix(k2, k)}':x='({mix(x2, x)}*{sw}+{px})*2':y='({mix(y2, y)}*{sh}+{py})*2'"
               f':d=1:s={W}x{H}:fps={F},')
    else:
        fc += f'crop={even(kw * sw)}:{even(kw * sh)}:{even(xw * sw) + px}:{even(yw * sh) + py},'
        if kw > k and d0 != d1:                               # moved by parts of a pixel: no trembling
            e = f'((1-cos(PI*({d0:.5f}+({d1 - d0:.5f})*on/{n})))/2)'; ax, ay, less = (x - xw) / kw, (y - yw) / kw, 1 - k / kw
            left, up, right, down = f'W*{ax:.6f}*{e}', f'H*{ay:.6f}*{e}', f'W*(1-{less - ax:.6f}*{e})', f'H*(1-{less - ay:.6f}*{e})'
            fc += (f"scale={W}:{H}:flags=lanczos,perspective=x0='{left}':y0='{up}':x1='{right}':y1='{up}':x2='{left}':y2='{down}'"
                   f":x3='{right}':y3='{down}':interpolation=cubic:eval=frame,")
        else: fc += f'scale={W}:{H}:flags=lanczos,'
    fc += f'setsar=1,format=yuv420p,{engine.AS709}[v]'
    compose._run(['ffmpeg', '-v', 'error', '-y'] + inp + ['-filter_complex', fc, '-map', '[v]', '-frames:v', str(n), '-an', '-c:v', 'libx264',
                  '-preset', preset, '-crf', str(crf), *engine.COLOUR, '-r', str(F), *engine.TIMEBASE, path])
    still = path.replace('.mp4', '_bg.png')
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', path, '-frames:v', '1', still], check=True)
    return path, still
