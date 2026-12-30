#!/usr/bin/env python3
"""ProfClip engine: analyze -> EDL -> deterministic ffmpeg render."""
import json, subprocess, sys, os, re, argparse, shutil, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, cv2

FF = shutil.which('ffmpeg') or 'ffmpeg'
FP = shutil.which('ffprobe') or 'ffprobe'
STAMP = 'ProfClip'   # set by project.py to 'ProfClip <version>': the finished video's comment tag
ASPECTS = {'16x9': (1920, 1080), '9x16': (1080, 1920), '1x1': (1080, 1080)}
BLUE = '0x1ea0ee'

def run_progress(cmd, total, cb, cwd=None):
    """Run ffmpeg and report out_time/total through cb(fraction)."""
    cmd = cmd[:1] + ['-progress', 'pipe:1', '-nostats'] + cmd[1:]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', cwd=cwd)
    import threading; err = []
    t = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True); t.start()
    for line in p.stdout:
        if line.startswith('out_time_us='):
            try: cb(min(1.0, int(line.split('=')[1]) / 1e6 / max(total, .1)))
            except ValueError: pass
    p.wait()
    t.join(5)
    if p.returncode: raise RuntimeError('ffmpeg failed\n' + ''.join(err)[-1500:])
    return ''.join(err)

def run(cmd, **k):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', **k)
    if r.returncode: raise RuntimeError(' '.join(map(str, cmd))[:300] + '\n' + r.stderr[-1500:])
    return r

def probe(path):
    j = json.loads(run([FP, '-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', path]).stdout)
    v = next(s for s in j['streams'] if s['codec_type'] == 'video')
    return dict(w=int(v['width']), h=int(v['height']), dur=float(j['format']['duration']),
                fps=eval(v['r_frame_rate']) or 25, space=v.get('color_space'), has_audio=any(s['codec_type'] == 'audio' for s in j['streams']))

def frame_at(path, t, scale=None):
    vf = ['-vf', f'scale={scale}'] if scale else []
    p = tempfile.mktemp(suffix='.png')
    run([FF, '-v', 'error', '-y', '-ss', str(t), '-i', path, *vf, '-frames:v', '1', p])
    im = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR); os.remove(p); return im   # Hebrew-safe path

# ---------- analysis ----------
def detect_bars(path, info):
    """Remove letter/pillar boxing (phone clips sit in black bars)."""
    out = run([FF, '-hide_banner', '-ss', str(min(2, info['dur'] / 3)), '-i', path, '-t', '3', '-vf', 'cropdetect=24:2:0',
               '-f', 'null', '-'], ).stderr
    m = re.findall(r'crop=(\d+):(\d+):(\d+):(\d+)', out)
    if not m: return None
    if len(set(m)) > 1: m = [max(set(m), key=m.count)]
    w, h, x, y = map(int, m[-1])
    if w < 64 or h < 64: return None
    if w >= info['w'] - 8 and h >= info['h'] - 8: return None
    return dict(w=w & ~1, h=h & ~1, x=x, y=y)

def _screen_diff(im, screen, mean=False):
    """How much the screen channel stands out over the other two (BGR image): the colour-difference key signal. Over the
    stronger one, or (mean) over their average."""
    b, g, r = [im[..., i].astype(np.int16) for i in range(3)]
    if mean: return g - (r + b) / 2 if screen == 'green' else b - (r + g) / 2
    return g - np.maximum(r, b) if screen == 'green' else b - np.maximum(r, g)

def _rect_minus(r, k):
    """Parts of rectangle r (x0, y0, x1, y1) outside rectangle k."""
    x0, y0, x1, y1 = r; a0, b0, a1, b1 = k
    if a0 >= x1 or a1 <= x0 or b0 >= y1 or b1 <= y0: return [r]
    out = [(x0, y0, x1, b0), (x0, b1, x1, y1), (x0, max(y0, b0), a0, min(y1, b1)), (a1, max(y0, b0), x1, min(y1, b1))]
    return [o for o in out if o[2] - o[0] > 1 and o[3] - o[1] > 1]

def _faces(im, small=30):
    """Faces in a picture, as (x, y, w, h) in its pixels. small: the smallest face, as a part (1/small) of the width.
    OpenCV 5 no longer has this detector: no faces then, and everything works without them."""
    if not hasattr(cv2, 'CascadeClassifier'): return []
    xml = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'haarcascade_frontalface_default.xml')
    if not xml.isascii():                                          # OpenCV cannot open non-ASCII paths on Windows
        tmp = os.path.join(tempfile.gettempdir(), 'profclip_face.xml'); shutil.copyfile(xml, tmp); xml = tmp
    W = im.shape[1]
    f = cv2.CascadeClassifier(xml).detectMultiScale(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), 1.1, 5, minSize=(W // small, W // small))
    return [tuple(int(v) for v in r) for r in f]

def _waist(lab, top, bottom):
    """The lecturer's waist, in pixels from the top of the picture, from the width of their head: a head is about 1.35 as
    high as it is wide, and the belt is 3.3 heads down. lab: True = lecturer. A lecturer filmed from the waist up: the bottom."""
    head = 0
    for y in range(top, bottom):
        if head and y - top > 1.2 * head: break
        x = np.nonzero(lab[y])[0]
        if len(x): head = max(head, int(x[-1] - x[0] + 1))
    return int(min(bottom, max(top + .35 * (bottom - top), top + 4.45 * head)))

def _head_top(ims, masks, body, area):
    """The highest the lecturer's head gets, in pixels: (top, index of that sample, sure).
    The body holds still, the head does not: it is looked for in every sample by itself, over the middle of the body,
    and never taken from the average of the samples, which loses a head that moves. The faces are a second opinion.
    When the two disagree the higher one wins: a wider shot is safe, a cut head is not."""
    px, py, pw, ph = body; x0, y0, x1, y1 = area
    a, b = max(x0, int(px - .15 * pw)), min(x1, int(px + 1.15 * pw))
    tops, face_tops = [], []
    for n, (im, m) in enumerate(zip(ims, masks)):
        fg = np.zeros(m.shape, np.uint8); fg[y0:y1, a:b] = ~m[y0:y1, a:b]
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        k, lab, st, _ = cv2.connectedComponentsWithStats(fg)
        on_body = set(np.unique(lab[py:py + ph, px:px + pw])) - {0}
        for j in range(1, k):
            # a head apart from the body (a collar or a necklace that keys out); not the studio at the top of the screen
            if j in on_body or (st[j, 4] > .02 * pw * ph and st[j, 1] > y0 + 1 and st[j, 1] < py): tops.append((int(st[j, 1]), n))
        for fx, fy, fw, fh in _faces(im):
            if a <= fx + fw / 2 <= b and y0 <= fy + fh / 2 < py + .5 * ph: face_tops.append((max(0, int(fy - .3 * fh)), n))   # hair included
    top, n = min(tops) if tops else (py, 0)
    if len({n_ for _, n_ in face_tops}) >= 2 and min(face_tops)[0] < top - .02 * masks[0].shape[0]: top, n = min(face_tops)
    return min(top, py), n, bool(face_tops)

def _lecturer_part(ims, lab, st, n, area):
    """Which still part of the picture is the lecturer. Not simply the biggest: in a wide shot a dark wall beside the
    screen is bigger than a seated lecturer. The part with faces in it wins; without faces, a part that runs along the
    side of the screen area from top to bottom in one even colour (a wall, a flat) is passed over, and of the rest the
    biggest nearest the middle of the screen."""
    x0, y0, x1, y1 = area; cx = (x0 + x1) / 2
    faces = [0] * n
    for im in ims[::2]:
        for fx, fy, fw, fh in _faces(im):
            j = lab[min(lab.shape[0] - 1, fy + fh // 2), min(lab.shape[1] - 1, fx + fw // 2)]
            if j: faces[j] += 1
    if max(faces[1:]) >= 2: return int(np.argmax(faces))
    best, score = 1, -1.0
    for j in range(1, n):
        x, y, w, h, a = [int(v) for v in st[j]]
        if a < .01 * (x1 - x0) * (y1 - y0): continue
        side = (x <= x0 + 2 or x + w >= x1 - 2) and h > .85 * (y1 - y0)
        m = lab == j; pix = np.concatenate([im[m] for im in ims[:6]]) if m.any() else np.zeros((1, 3))
        flat = float(pix.std(axis=0).mean()) < 12
        sc = a * (1 - min(1.0, abs(x + w / 2 - cx) / max(1, (x1 - x0) / 2)) * .6) * (.15 if side else 1) * (.3 if flat else 1)
        if sc > score: best, score = j, sc
    return best


def green_stats(path, info, bars=None):
    """Find a green or blue screen and measure it, so the key fits this footage: pale or saturated, even or not,
    any studio, close-up or full body with the edges of the screen and the studio around it in the picture.

    Returns (is_screen, key, person_bbox_norm, screen_fraction). person_bbox is inside the black bars, if any.
    key is a dict for compose.key_graph:
      screen  'green' / 'blue'
      lo, hi  colour-difference levels (0-255): below lo fully the lecturer, above hi fully screen
      soft    [lo, hi] of the same signal over the average of the other two channels; None: not for this lecturer
      spill   how much screen colour the lecturer may keep (their own clothes / hair), the rest is removed
      garbage rectangles (fractions of the full frame) that never hold the lecturer: the studio around the
              screen, stands and lights, black bars - cleared like the screen
      quality 'good' / 'weak' (the lecturer is close to the screen colour, edges may need a look)
      sure    a face was seen where the head should be; False: look at the framing before a long edit
      head_t  a time (s) when the head is at its highest
      waist   the lecturer's waist (fraction of the full frame's height): no framing is tighter than this by itself
      cut     where the usable picture ends at the bottom (fraction of the full frame): below it is studio floor,
              so the framing has to put this line at or under the bottom of the frame
    """
    ts = [info['dur'] * (k + .5) / 24 for k in range(24)]
    got = [(t, im) for t, im in ((t, frame_at(path, t, '640:-2')) for t in ts) if im is not None]
    ts, ims = [t for t, _ in got], [im for _, im in got]
    if not ims: return False, None, None, 0.0
    H, W = ims[0].shape[:2]
    # which screen: the colour that clearly stands out over the most of the picture
    share = {}
    for sc in ('green', 'blue'):
        ds = [_screen_diff(im, sc) for im in ims]
        share[sc] = (float(np.mean([(d > 20).mean() for d in ds])), ds)
    screen = max(share, key=lambda k: share[k][0]); diffs = share[screen][1]
    strong = np.concatenate([d[d > 20] for d in diffs])
    if strong.size < 100: return False, None, None, 0.0
    s = float(np.median(strong))
    masks = [d > .45 * s for d in diffs]
    frac = float(np.mean([m.mean() for m in masks]))
    if frac < .20 or s < 15: return False, None, None, frac
    k3 = np.ones((3, 3), np.uint8)
    # where the screen is: the biggest area that is screen in some frames (the lecturer moves in front of it)
    seen = (np.mean(masks, axis=0) > .3).astype(np.uint8)
    seen = cv2.morphologyEx(seen, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(seen)
    if n < 2: return False, None, None, frac
    j = 1 + int(np.argmax(st[1:, 4])); sx, sy, sw, sh = st[j, :4]
    # the screen's own level, darker parts included: everything at or above hi turns fully clear
    bg = np.concatenate([d[cv2.erode(m.astype(np.uint8), k3, iterations=2) > 0] for d, m in zip(diffs, masks)])
    hi = .85 * float(np.percentile(bg, 2)) if bg.size else .8 * s
    # the lecturer: not screen in most frames, inside the screen area; the biggest such part is them
    inside = np.zeros((H, W), bool); inside[sy:sy + sh, sx:sx + sw] = True
    stable = ((np.mean([~m for m in masks], axis=0) > .6) & inside).astype(np.uint8)
    stable = cv2.morphologyEx(stable, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(stable)
    e = int(.006 * W)                                           # the screen's own edge: seams, folds, shadow
    area = (sx + (e if sx > 1 else 0), sy + (e if sy > 1 else 0),
            sx + sw - (e if sx + sw < W - 1 else 0), sy + sh - (e if sy + sh < H - 1 else 0))
    bbox, keep, sure, head_t, waist = None, area, False, info['dur'] / 2, None
    if n >= 2:
        i = _lecturer_part(ims, lab, st, n, area)
        px, py, pw, ph = [int(v) for v in st[i, :4]]
        body = (px, py, pw, ph)
        top, k_, sure = _head_top(ims, masks, body, area); head_t = ts[k_]
        ph += py - top; py = top
        bbox = (px, py, pw, ph); waist = _waist(lab == i, body[1], py + ph)
        # everywhere the lecturer reached in any sample (gestures, a step aside), plus room for what the samples missed
        anyf = ((np.mean([~m for m in masks], axis=0) > 0) & inside).astype(np.uint8)
        anyf = cv2.morphologyEx(anyf, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        na, laba, sta, _ = cv2.connectedComponentsWithStats(anyf)
        ia = laba[body[1] + body[3] // 2, px + pw // 2]
        ux, uy, uw, uh = sta[ia, :4] if ia else bbox
        ux0, uy0, ux1, uy1 = min(ux, px), min(uy, py), max(ux + uw, px + pw), max(uy + uh, py + ph)
        mx, my = int(.10 * W), int(.06 * H)
        keep = (max(area[0], ux0 - mx), max(area[1], uy0 - my), min(area[2], ux1 + mx), min(area[3], uy1 + my))
        core = cv2.erode((lab == i).astype(np.uint8), k3, iterations=4) > 0
        # their own colour, well inside the outline of each picture: at the outline itself the screen is mixed in, and
        # measured there it would be taken for a green tint of the lecturer's and left on the edge
        inner = [core & (cv2.erode((~m).astype(np.uint8), k3, iterations=4) > 0) for m in masks]
        fg = np.concatenate([d[i] for d, i in zip(diffs, inner)])
        mean = [_screen_diff(im, screen, True) for im in ims]
        soft = (max(min(20.0, .35 * float(np.percentile(np.concatenate([d[cv2.erode(m.astype(np.uint8), k3, iterations=2) > 0] for d, m in zip(mean, masks)]), 2))),
                    float(np.percentile(np.concatenate([d[i] for d, i in zip(mean, inner)]), 99.5))) if fg.size else 99.,
                .85 * float(np.percentile(np.concatenate([d[cv2.erode(m.astype(np.uint8), k3, iterations=2) > 0] for d, m in zip(mean, masks)]), 2)))
    else:
        soft = None
        fg = np.concatenate([d[~m] for d, m in zip(diffs, masks)])
    # everything away from the lecturer is cleared like the screen: the studio around the screen, the floor below it,
    # stands and lights, black bars, dark corners and folds of the screen
    garbage = _rect_minus((0, 0, W, H), keep)
    # the lecturer's own screen colour (green shirt, blue jacket, hair lit by the screen): kept below lo
    own = float(np.percentile(fg, 99)) if fg.size else 0.0
    lo = min(max(own + 2, 0.0, min(20.0, .35 * hi)), .5 * hi)   # at least 20: clothes lit green by the floor (jeans) stay whole
    quality = 'good' if hi - lo >= 20 else 'weak'
    hi = max(hi, lo + 10)
    rects = []
    for x0, y0, x1, y1 in garbage:
        x0, y0, x1, y1 = max(0, x0) / W, max(0, y0) / H, min(W, x1) / W, min(H, y1) / H
        if x1 - x0 > .002 and y1 - y0 > .002: rects.append([round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)])
    if bbox:                                                      # to the picture inside the black bars, as before
        fw, fh = info['w'], info['h']
        ox, oy, bw, bh = (bars['x'], bars['y'], bars['w'], bars['h']) if bars else (0, 0, fw, fh)
        px, py, pw, ph = bbox
        x0 = max(0., (px / W * fw - ox) / bw); y0 = max(0., (py / H * fh - oy) / bh)
        x1 = min(1., ((px + pw) / W * fw - ox) / bw); y1 = min(1., ((py + ph) / H * fh - oy) / bh)
        bbox = (x0, y0, x1 - x0, y1 - y0)
    # over the average of the other two, a hand blurred by its movement comes out as see-through as it is; over the stronger
    # one it turns into a solid patch, skin and screen mixed. Not for a lecturer in yellow or olive: that would open holes
    if soft and soft[0] + 3 < .35 * soft[1]: soft = [round(soft[0] + 3, 1), round(soft[1], 1)]
    else: soft = None
    med = np.median(np.concatenate([im[m] for im, m in zip(ims, masks)]), axis=0)
    key = dict(sure=sure, head_t=round(head_t, 2), screen=screen, lo=round(lo, 1), hi=round(hi, 1), spill=round(lo, 1), garbage=rects, quality=quality,
               cut=round(keep[3] / H, 4) if keep[3] < H - 1 else 1.0,       # the lecturer ends here (screen bottom)
               soft=soft, waist=round(waist / H, 4) if waist else None,
               colour='0x%02x%02x%02x' % (int(med[2]), int(med[1]), int(med[0])))
    return True, key, bbox, frac

def detect_face(path, info, bars=None):
    found = []
    for p in (.15, .35, .55, .75, .9):
        im = frame_at(path, info['dur'] * p, '640:-2')
        if bars:
            sx = 640 / info['w']
            x, y, w, h = [int(v * sx) for v in (bars['x'], bars['y'], bars['w'], bars['h'])]
            im = im[y:y + h, x:x + w]
        H, W = im.shape[:2]
        f = _faces(im, 12)
        if len(f):
            x, y, w, h = max(f, key=lambda r: r[2] * r[3])
            found.append(((x + w / 2) / W, (y + h / 2) / H, w / W, h / H))
    if not found: return None
    return tuple(float(v) for v in np.median(found, axis=0))

def silences(path, noise=-34, dur=.45):
    out = run([FF, '-hide_banner', '-i', path, '-af', f'silencedetect=n={noise}dB:d={dur}', '-vn', '-f', 'null', '-']).stderr
    s = [float(x) for x in re.findall(r'silence_start: ([\d.]+)', out)]
    e = [float(x) for x in re.findall(r'silence_end: ([\d.]+)', out)]
    return list(zip(s, e[:len(s)] + [None] * (len(s) - len(e))))

def voice_track(edl, wd, log=print):
    """Clean mono voice from the two studio microphones (lav + boom backup), built once per render. See voice.py."""
    import voice
    p = os.path.join(wd, 'voice.wav')
    if not os.path.exists(p): edl['voice'] = voice.build(os.path.abspath(edl['source']), p, log)
    return p

def load_audio(path, sr=16000):
    """mono float32 samples for cut-point analysis."""
    r = subprocess.run([FF, '-v', 'error', '-i', path, '-vn', '-ac', '1', '-ar', str(sr), '-f', 's16le', '-'], capture_output=True)
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768, sr

def keep_segments(sil, total, pad=.32, min_cut=1.1):
    """Shorten dead air: only pauses >= min_cut are touched, leaving ~2*pad of natural pause."""
    keep, cur = [], 0.0
    for s, e in sil:
        e = total if e is None else e
        if e - s < min_cut: continue
        a, b = s + pad, e - pad
        if b - a < .15: continue
        keep.append([cur, a]); cur = b
    keep.append([cur, total])
    return [[round(a, 3), round(b, 3)] for a, b in keep if b - a > .2]

# ---------- slides ----------
def find_soffice():
    for c in [shutil.which('soffice'), shutil.which('soffice.exe'), r'C:\Program Files\LibreOffice\program\soffice.exe',
              r'C:\Program Files (x86)\LibreOffice\program\soffice.exe', '/Applications/LibreOffice.app/Contents/MacOS/soffice']:
        if c and os.path.exists(c): return c
    raise RuntimeError('LibreOffice not found (needed to turn the pptx into slide images)')

def slides_via_powerpoint(pptx, outdir, width=1920):
    """Export with PowerPoint itself (Windows + Office): the deck's own fonts render exactly as designed.
    LibreOffice mangles some Hebrew fonts (Danidin, for one): spaced, broken letters."""
    import win32com.client, pythoncom
    pythoncom.CoInitialize()
    app = win32com.client.DispatchEx('PowerPoint.Application')
    try:
        pres = app.Presentations.Open(os.path.abspath(pptx), True, False, False)   # read-only, no window
        try:
            sw, sh = pres.PageSetup.SlideWidth, pres.PageSetup.SlideHeight
            h = int(round(width * sh / sw)); outs = []
            for i in range(1, pres.Slides.Count + 1):
                o = os.path.join(os.path.abspath(outdir), 's-%02d.png' % i)
                pres.Slides(i).Export(o, 'PNG', width, h); outs.append(o)
            return outs
        finally: pres.Close()
    finally:
        app.Quit(); pythoncom.CoUninitialize()

def slides_from_pdf(pdf, outdir, width=1920):
    """Slides saved as PDF (works on any computer, no PowerPoint needed): one PNG per page."""
    import fitz
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        if f.startswith('s-') and f.endswith('.png'): os.remove(os.path.join(outdir, f))
    doc = fitz.open(pdf); outs = []
    for i, page in enumerate(doc):
        z = width / page.rect.width; o = os.path.join(outdir, 's-%02d.png' % (i + 1))
        page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False).save(o); outs.append(o)
    return outs

def slides_from_file(path, outdir):
    return slides_from_pdf(path, outdir) if path.lower().endswith('.pdf') else slides_from_pptx(path, outdir)

def slides_from_pptx(pptx, outdir):
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):                                  # never mix slides from an earlier deck
        if f.startswith('s-') and f.endswith('.png'): os.remove(os.path.join(outdir, f))
    if sys.platform == 'win32':
        try: return slides_via_powerpoint(pptx, outdir)
        except Exception as ex: print('PowerPoint export unavailable, using LibreOffice:', str(ex)[:200])
    pptx = os.path.abspath(pptx)
    run([find_soffice(), '--headless', '--convert-to', 'pdf', '--outdir', os.path.abspath(outdir), pptx])
    pdf = os.path.join(outdir, os.path.splitext(os.path.basename(pptx))[0] + '.pdf')
    try:
        import fitz                                         # PyMuPDF: no poppler needed
        doc = fitz.open(pdf); outs = []
        for i, pg in enumerate(doc, 1):
            o = os.path.join(outdir, 's-%02d.png' % i); pg.get_pixmap(dpi=110).save(o); outs.append(o)
        return outs
    except ImportError:
        run(['pdftoppm', '-r', '110', '-png', pdf, os.path.join(outdir, 's')])
        return sorted(os.path.join(outdir, f) for f in os.listdir(outdir) if f.startswith('s-') and f.endswith('.png'))

def slide_card(png, out, w, h, bg=(15, 42, 68), margin=.045, radius=22):
    from PIL import Image, ImageDraw, ImageFilter
    im = Image.open(png).convert('RGB')
    m = int(min(w, h) * margin); iw, ih = w - 2 * m, h - 2 * m
    r = min(iw / im.width, ih / im.height); nw, nh = int(im.width * r), int(im.height * r)
    im = im.resize((nw, nh), Image.LANCZOS)
    card = Image.new('RGB', (w, h), bg)
    x, y = (w - nw) // 2, (h - nh) // 2
    sh = Image.new('L', (w, h), 0); ImageDraw.Draw(sh).rounded_rectangle((x + 4, y + 10, x + nw + 4, y + nh + 10), radius, fill=150)
    sh = sh.filter(ImageFilter.GaussianBlur(14))
    card.paste(Image.new('RGB', (w, h), (0, 0, 0)), (0, 0), sh)
    mask = Image.new('L', (nw, nh), 0); ImageDraw.Draw(mask).rounded_rectangle((0, 0, nw - 1, nh - 1), radius, fill=255)
    card.paste(im, (x, y), mask); card.save(out); return out

def parse_srt(p):
    cues = []
    for blk in re.split(r'\n\s*\n', open(p, encoding='utf-8').read().strip()):
        L = blk.strip().split('\n')
        m = next((re.match(r'(\d+):(\d+):(\d+)[,.](\d+) --> (\d+):(\d+):(\d+)[,.](\d+)', l) for l in L if '-->' in l), None)
        if not m: continue
        g = list(map(int, m.groups()))
        txt = ' '.join(l for l in L if '-->' not in l and not l.strip().isdigit())
        cues.append((g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000, g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000, txt))
    return cues

def remap_time(t, keep):
    """source time -> edited time (None if cut out)."""
    acc = 0
    for a, b in keep:
        if a <= t <= b: return acc + t - a
        acc += b - a
    return None

# ---------- EDL ----------
FPS = 25                                 # replaced by the footage's own rate, see set_fps
# One colour description for every part of the film, for the same reason: parts joined without re-encoding are all read by
# the first one's. A full-range opening made the whole lecture grey (white 249 came out as 231).
COLOUR = ['-pix_fmt', 'yuv420p', '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709']
AS709 = 'setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709'      # says it, converts nothing
TIMEBASE = ['-video_track_timescale', '120000']   # the same in every part (compose.py too): parts are joined without re-encoding
PUNCH = 1.25
HEADROOM = .11   # space above the head, as a fraction of frame height


def to709(space='rgb'):
    """Options for a scale filter that brings a picture to COLOUR. space: 'rgb', or a video's own colour tag; a video
    without one is taken as it is, which for HD is bt709."""
    return 'out_range=tv' + ('' if space in (None, '', 'unknown', 'unspecified') else ':out_color_matrix=bt709')


def set_fps(path, limit=None):
    """Edit at the footage's own frame rate (24, 25, 30, 50, 60...): converting it made a small jump every second, and
    halving 50 made hands move less smoothly. limit (settings "fps": 25 or 30): halve a higher rate, for a quicker render.
    Anything unusual (variable rate) falls back to 25."""
    import cards, compose
    n, d = (run([shutil.which('ffprobe') or 'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=avg_frame_rate', '-of', 'csv=p=0', path]).stdout.strip().split(',')[0].split('/') + ['1'])[:2]
    try: f = float(n) / float(d)
    except Exception: f = 25.0
    if limit and f > float(limit) + 1: f /= 2
    best = min((24000 / 1001, 24, 25, 30000 / 1001, 30, 48, 50, 60000 / 1001, 60), key=lambda r: abs(r - f))
    best = best if abs(best - f) < .012 else 25
    for m in (sys.modules[__name__], cards, compose): m.FPS = best
    return best

def _asked_waist(ov, p):
    """The waist (part of the frame's height) for a place set by hand: "waist" in the settings, else halfway down the
    lecturer, which is the belt standing and the lap seated."""
    try: return float(ov['waist'])
    except (KeyError, TypeError, ValueError): return round(p[1] + .5 * p[3], 4)


def asked_person(ov):
    """The lecturer's place set by hand ("person" in the settings: [x, y, w, h], parts of the frame, y = top of the head)."""
    p = ov.get('person')
    try: p = [float(v) for v in p]
    except (TypeError, ValueError): return None
    return tuple(p) if len(p) == 4 and 0 <= p[0] < 1 and 0 <= p[1] < 1 and p[2] > .02 and p[3] > .1 else None

def adjust_key(key, kv):
    """The lecturer's adjustments (settings "key") applied to the key that green_stats measured, in place."""
    if not isinstance(kv, dict): return key
    if kv.get('clear_around') is False: key['garbage'] = []; key['cut'] = 1.0
    if kv.get('remove_more'):                                 # screen colour left around hair / edges
        key['hi'] = round(max(key['lo'] + 5, key['hi'] * .8), 1); key['spill'] = round(key['spill'] * .5, 1)
    if kv.get('keep_more'):                                   # parts of the lecturer look see-through
        key['lo'] = round(min(key['lo'] * 1.5 + 4, key['hi'] * .6), 1); key['hi'] = round(key['hi'] * 1.15, 1)
    for k in ('lo', 'hi', 'spill'):
        if isinstance(kv.get(k), (int, float)): key[k] = float(kv[k])
    if key.get('soft'):
        a, b = key['soft']; a, b = (a, b * .8) if kv.get('remove_more') else (a + 8, b * 1.1) if kv.get('keep_more') else (a, b)
        key['soft'] = None if any(k in kv for k in ('lo', 'hi')) else [round(a, 1), round(max(b, a + 5), 1)]
    key['hi'] = max(key['hi'], key['lo'] + 5)
    return key

def build_edl(src, slides=None, srt=None, layout='auto', title=None, cut=True, cues=None, lecturer=None, music=None,
              intro=True, outro=True, captions=True, slide_texts=None, intro_video=None, outro_video=None, overrides=None):
    import takes
    ov = overrides or {}
    if cues and ov.get('captions'):                                  # caption text edits, by cue index
        cues = [[a, b, ov['captions'].get(str(i), t)] for i, (a, b, t) in enumerate(cues)]
    info = probe(src); notes0 = []
    bars = detect_bars(src, info)
    is_green, key, bbox, gfrac = green_stats(src, info, bars)
    if is_green: adjust_key(key, ov.get('key'))                  # the lecturer's adjustments (settings "key")
    if is_green and asked_person(ov):                             # the lecturer's place set by hand: the waist goes with it
        bbox = asked_person(ov); key['waist'] = _asked_waist(ov, bbox); key['waist_asked'] = 'waist' in ov
    garbage = (key['garbage'] + [list(g) for g in ov.get('garbage') or []]) if is_green else []
    if is_green and key['quality'] == 'weak': notes0.append('the screen is close to the lecturer\'s colours: look at the edges of the hair and clothes')
    face = None if is_green else detect_face(src, info, bars)
    kind = 'green' if is_green else ('face' if face else 'plain')
    sil = silences(src) if cut else []
    keep = keep_segments(sil, info['dur']) if cut else [[0, info['dur']]]
    take_cuts, all_cuts = [], []
    if cues:
        pauses = silences(src, noise=-30, dur=.12)
        try: audio = takes.Audio(*load_audio(src))
        except Exception as ex: audio = None; print('audio analysis skipped:', ex)
        all_cuts = takes.select_cuts(cues, pauses, audio=audio)
        for c in all_cuts: c['applied'] = takes.applies(c, ov.get('approve_cuts'), ov.get('keep_cuts'))
        take_cuts = [(c['start'], c['end'], c['why']) for c in all_cuts if c['applied']]
        take_cuts += [tuple(c[:2]) + ('asked for',) for c in ov.get('extra_cuts', [])]   # parts the lecturer asked to remove
        take_cuts = takes.join_cuts(take_cuts, cues)
        keep = takes.subtract(keep, take_cuts)
    # no fragments: a half-word never survives. A short answer between two pauses ("נכון.") is no fragment: it stays
    said = lambda k: any(min(k[1], b) - max(k[0], a) >= .6 * (b - a) and not any(min(y, b) - max(x, a) > .5 * (b - a) for x, y, _ in take_cuts)
                         for a, b, _ in cues or [])
    keep = [k for k in keep if k[1] - k[0] >= 1.0 or said(k)]
    segs = []
    for i, (a, b) in enumerate(keep):
        gap = a - keep[i - 1][1] if i else 0
        took = any(c0 < a and c1 > keep[i - 1][1] for c0, c1, _ in take_cuts) if i else False
        segs.append(dict(a=a, b=b, flip=bool(i and (gap >= 1.6 or took))))
    # long shot without a real cut: change framing in a natural pause (cue boundary), never mid-word
    if cues:
        ends = sorted(c[1] + .15 for c in cues)
        out, run_len = [], 0.0
        for sg in segs:
            if sg['flip']: run_len = 0.0
            a, b = sg['a'], sg['b']
            while True:
                cand = [e for e in ends if a + 4 < e < b - 4 and run_len + (e - a) >= 9]
                if not cand: break
                e = cand[0]
                out.append(dict(a=a, b=e, flip=sg['flip'])); sg = dict(a=e, b=b, flip=True); a = e; run_len = 0.0
            out.append(sg); run_len += sg['b'] - sg['a']
        segs = out
    edur = sum(s['b'] - s['a'] for s in segs)
    if layout == 'auto': layout = 'slides' if slides else 'talk'
    edl = dict(source=src, info=info, bars=bars, kind=kind, key=key, person=bbox, face=face, green_frac=gfrac,
               segs=segs, edited_duration=edur, layout=layout, title=title, lecturer=lecturer, music=music,
               notes=notes0, take_cuts=take_cuts, all_cuts=all_cuts, intro=intro, outro=outro, intro_video=intro_video, outro_video=outro_video, cues=cues, captions=bool(captions and cues), garbage=garbage)
    if slides:
        n = len(slides)
        import match
        if cues and slide_texts and len(slide_texts) == n and sum(match.readable(t) for t in slide_texts) >= max(1, n // 2):
            def to_edit(t):
                acc = 0.0
                for sg in segs:
                    if t < sg['a']: return acc
                    if t <= sg['b']: return acc + t - sg['a']
                    acc += sg['b'] - sg['a']
                return acc
            if ov.get('slides'):
                plan = [(int(x['index']) - 1, float(x['start'])) for x in sorted(ov['slides'], key=lambda x: x['start'])]
            else:
                plan = [(k, to_edit(tm)) for k, tm in match.assign(cues, slide_texts)]
            plan[0] = (plan[0][0], 0.0)
            clean = []                                       # a slide must stay up >= 3s, otherwise it is skipped
            for j, (k, st) in enumerate(plan):
                nxt = plan[j + 1][1] if j + 1 < len(plan) else edur
                if nxt - st >= 3.0 or j == len(plan) - 1: clean.append((k, st))
            edl['slides'] = [dict(png=slides[k], start=st, end=(clean[j + 1][1] if j + 1 < len(clean) else edur), index=k + 1)
                             for j, (k, st) in enumerate(clean)]
            edl['notes'].append('slides aligned to speech: ' + ', '.join(f"{d['index']}@{d['start']:.0f}s" for d in edl['slides']))
        else:
            edl['slides'] = [dict(png=p, start=edur * i / n, end=edur * (i + 1) / n, index=i + 1) for i, p in enumerate(slides)]
            edl['notes'].append('slide timing: even split (' + ('no transcript' if not cues else 'slides have no readable text') + ')')
    if srt: edl['srt_cues'] = parse_srt(srt)
    return edl

def plan_zoom(segs):
    z, out = 1.0, []
    for i, s in enumerate(segs):
        if s['flip']: z = PUNCH if z == 1.0 else 1.0
        out.append(z)
    return out

# ---------- captions ----------
def cue_rows(edl):
    """Per transcript cue: edited start time and text (for the review screen)."""
    rows, acc = [], 0.0
    for s in edl['segs']:
        for i, (ca, cb, text) in enumerate(edl.get('cues') or []):
            a, b = max(ca, s['a']), min(cb, s['b'])
            if b - a >= .3 and not any(r['i'] == i for r in rows): rows.append(dict(i=i, t=round(acc + a - s['a'], 2), text=text))
        acc += s['b'] - s['a']
    return rows

def caption_events(edl):
    if not edl.get('captions', True) and not edl.get('srt_cues'): return []   # captions only when asked for
    cues = edl.get('srt_cues') or edl.get('cues')
    if not cues: return []
    ev, acc = [], 0.0
    for s in edl['segs']:
        for ca, cb, text in cues:
            a, b = max(ca, s['a']), min(cb, s['b'])
            if b - a < .3: continue
            ws = text.split(); n = len(ws)
            f0, f1 = (a - ca) / max(cb - ca, .01), (b - ca) / max(cb - ca, .01)
            part = ws[int(round(f0 * n)):int(round(f1 * n))]
            if part: ev.append((acc + a - s['a'], acc + b - s['a'], ' '.join(part)))
        acc += s['b'] - s['a']
    out = []                                           # chunk into short readable lines
    for a, b, t in ev:
        ws = t.split(); chunks, cur = [], []
        for w in ws:
            if sum(len(x) + 1 for x in cur) + len(w) > 34 and cur: chunks.append(cur); cur = []
            cur.append(w)
        if cur: chunks.append(cur)
        tot = sum(len(c) for c in chunks); t0 = a
        for c in chunks:
            d = (b - a) * len(c) / tot; out.append((t0, t0 + d, ' '.join(c))); t0 += d
    return out

def write_ass(caps, path, W, H, aspect, ml=None, mr=None):
    fs = int(H * (.046 if aspect == '16x9' else .034)); mv = int(H * (.06 if aspect == '16x9' else .11))
    def t(x): return '%d:%02d:%05.2f' % (x // 3600, x % 3600 // 60, x % 60)
    ev = ''.join(f'Dialogue: 0,{t(a)},{t(max(a + .2, b))},D,,0,0,0,,\u202b{txt.strip()}\u202c\n' for a, b, txt in caps)
    open(path, 'w', encoding='utf-8').write(
        f'[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\n[V4+ Styles]\n'
        'Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV\n'
        f'Style: D,Arial,{fs},&H00FFFFFF,&H00301A0A,&H00000000,1,1,4,2,2,{ml if ml is not None else int(W*.08)},{mr if mr is not None else int(W*.08)},{mv}\n[Events]\n'
        'Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n' + ev)

# ---------- intro / outro ----------
def _has_raqm():
    try:
        from PIL import features; return bool(features.check('raqm'))
    except Exception: return False

def _visual(text):
    """Logical Hebrew -> visual order for PIL builds without libraqm (e.g. pip wheels on Windows)."""
    try:
        from bidi.algorithm import get_display; return get_display(text)
    except Exception: pass
    heb = lambda c: '\u0590' <= c <= '\u05ff'
    conv = []
    for w in text.split(' '):                            # reverse Hebrew words, keep digits / latin runs as is
        seg, buf, mode = [], '', None
        for c in w:
            m = True if heb(c) else (False if c.isalnum() else None)
            if m is None: m = mode if mode is not None else False
            if mode is None or m == mode: buf += c; mode = m
            else: seg.append((buf, mode)); buf, mode = c, m
        if buf: seg.append((buf, mode))
        conv.append(''.join((b[::-1] if m else b) for b, m in seg[::-1]) if any(m for _, m in seg) else w)
    return ' '.join(conv[::-1])

def has_hebrew(t): return any('\u0590' <= c <= '\u05ff' for c in t or '')

def _card_colors(edl):
    import compose; t = compose.theme_of(edl); return t['dark'], t['accent']

def title_card(path, W, H, line1, line2='', footer='', dark=(15, 31, 61), accent=(232, 116, 59), extra='', logo=None,
               credits=(), theme=None):
    """Opening / closing card: title, lecturer, the course or faculty line, the university's white logo at the bottom
    (or its name as text), and on the closing card the credits of archive pictures. Brand typeface."""
    from PIL import Image, ImageDraw
    import brand
    im = Image.new('RGB', (W, H), dark); d = ImageDraw.Draw(im)
    for y in range(H if any(dark) else 0):               # soft vertical gradient, from the theme's dark colour (none for black)
        k = y / H; d.line([(0, y), (W, y)], fill=tuple(min(255, int(c + (18 + 22 * k) * k)) for c in dark))
    def font(sz, w='Bold'): return brand.font(sz, w, theme)
    raqm = _has_raqm()
    def kw(t): return dict(direction='rtl', language='he') if raqm and has_hebrew(t) else {}
    def prep(t): return t if raqm or not has_hebrew(t) else _visual(t)
    def tl(t, f): return d.textlength(prep(t), font=f, **kw(t))
    def wrap(text, f, maxw):
        lines, cur = [], ''
        for w in text.split():
            t = (cur + ' ' + w).strip()
            if tl(t, f) > maxw and cur: lines.append(cur); cur = w
            else: cur = t
        return lines + [cur] if cur else lines
    def put(x, y, t, f, fill): d.text((x, y), prep(t), font=f, fill=fill, **kw(t))
    f1 = font(int(H * .075)); lines = wrap(line1, f1, W * .78)
    lh = int(H * .095); y0 = int(H * .42 - len(lines) * lh / 2)
    d.rectangle((W // 2 - int(W * .05), y0 - int(H * .06), W // 2 + int(W * .05), y0 - int(H * .06) + 6), fill=accent)
    for i, l in enumerate(lines):
        put((W - tl(l, f1)) / 2, y0 + i * lh, l, f1, 'white')
    y = y0 + len(lines) * lh + int(H * .02)
    if line2:
        f2 = font(int(H * .042), 'SemiBold'); put((W - tl(line2, f2)) / 2, y, line2, f2, accent); y += int(H * .065)
    if extra:
        f4 = font(int(H * .032), 'Regular'); put((W - tl(extra, f4)) / 2, y, extra, f4, (205, 212, 222))
    bottom = int(H * .88)                                # where the credits must end: above the logo or the footer
    if logo and os.path.isfile(logo):
        lg = Image.open(logo).convert('RGBA'); lw = max(int(W * .16), int(100 * W / 1920))
        lg = lg.resize((lw, int(lw * lg.height / lg.width)), Image.LANCZOS)
        im.paste(lg, ((W - lw) // 2, int(H * .93) - lg.height), lg); bottom = int(H * .93) - lg.height - int(H * .03)
    if credits:
        f5 = font(int(H * .019), 'Regular'); cy = bottom - len(credits[:5]) * int(H * .028)
        for c in credits[:5]:
            put((W - tl(c, f5)) / 2, cy, c, f5, (160, 168, 180)); cy += int(H * .028)
    if not (logo and os.path.isfile(logo)) and footer:
        f3 = font(int(H * .03), 'Regular'); put((W - tl(footer, f3)) / 2, int(H * .90), footer, f3, (170, 180, 200))
    im.save(path); return path

def _card_extras(edl, credits=False):
    """Course / faculty line, the university's white logo and (closing card) the archive credits, from the theme."""
    import compose; t = compose.theme_of(edl)
    u = t.get('university_logo'); logo = (u.get('on_dark') if isinstance(u, dict) else None)
    out = dict(extra=t.get('card_line') or '', logo=logo, theme=t)
    if credits: out['credits'] = [x['credit'] for x in edl.get('inserts') or [] if x.get('credit')]
    return out

def music_bed(path, dur, music=None):
    """Intro/outro music: the supplied file (trimmed, faded) or a soft generated pad."""
    if music:
        run([FF, '-v', 'error', '-y', '-i', music, '-t', f'{dur}', '-af', f'afade=t=in:d=0.6,afade=t=out:st={dur-1.2}:d=1.2,volume=0.55,aformat=sample_rates=48000:channel_layouts=stereo', path]); return path
    chord = [220.0, 277.18, 329.63, 440.0]
    ins = []; fl = []
    for i, f in enumerate(chord):
        ins += ['-f', 'lavfi', '-i', f'sine=f={f}:r=48000:d={dur}']; fl.append(f'[{i}:a]volume=0.12,tremolo=f={0.15+i*.05}:d=0.35[c{i}]')
    mix = ''.join(f'[c{i}]' for i in range(len(chord)))
    g = ';'.join(fl) + f';{mix}amix=inputs={len(chord)}:normalize=0,lowpass=f=1800,aecho=0.8:0.6:420:0.3,afade=t=in:d=0.8,afade=t=out:st={dur-1.4}:d=1.4,aformat=sample_rates=48000:channel_layouts=stereo[m]'
    run([FF, '-v', 'error', '-y', *ins, '-filter_complex', g, '-map', '[m]', path]); return path

def make_clip(png, wav, dur, W, H, out, crf=23):
    # no slow zoom: zoompan steps in whole pixels, which made the title card shake
    vf = f"scale={W}:{H}:{to709()},format=yuv420p,{AS709},fps={FPS},fade=t=in:d=0.5,fade=t=out:st={dur-.5}:d=0.5"
    run([FF, '-v', 'error', '-y', '-loop', '1', '-framerate', str(FPS), '-t', f'{dur}', '-i', png, '-i', wav, '-vf', vf, '-af', 'loudnorm=I=-18:TP=-2:LRA=7,aresample=48000', '-t', f'{dur}',   # music under the voice level
         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf), *COLOUR, '-r', str(FPS), *TIMEBASE, '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2', out])
    return out

# ---------- render ----------
def person_box(edl):
    """Fixed crop box (in bars-cropped coordinates) that contains the lecturer in every shot."""
    info = edl['info']; b = edl['bars'] or dict(x=0, y=0, w=info['w'], h=info['h'])
    bw, bh = b['w'], b['h']
    if edl['kind'] == 'green' and edl.get('person'):
        x, y, w, h = edl['person']
        x0 = max(0, (x - .045) * bw); x1 = min(bw, (x + w + .045) * bw)
        return dict(x=int(x0) // 2 * 2, y=0, w=int(x1 - x0) // 2 * 2, h=bh // 2 * 2)
    return dict(x=0, y=0, w=bw // 2 * 2, h=bh // 2 * 2)

def zoom_filter(edl, z, box):
    if z == 1.0: return ''
    bw, bh = box['w'], box['h']
    if edl['kind'] == 'green' and edl.get('person'):
        px, py, pw, ph = edl['person']; b = edl['bars'] or dict(x=0, y=0, w=edl['info']['w'], h=edl['info']['h'])
        cx = (px + pw / 2) * b['w'] - box['x']; top = py * bh - HEADROOM * (bh / z)
    elif edl.get('face'):
        fx, fy, fw, fh = edl['face']; cx = fx * bw; top = (fy - fh * 1.3) * bh
    else:
        cx, top = bw / 2, 0
    cw, ch = int(bw / z) // 2 * 2, int(bh / z) // 2 * 2
    x = int(min(max(cx - cw / 2, 0), bw - cw)); y = int(min(max(top, 0), bh - ch))
    return f',crop={cw}:{ch}:{x}:{y},scale={bw}:{bh}:flags=lanczos'

def _render_classic(edl, aspect, W, H, wd, crf, fast, progress):
    kind, segs = edl['kind'], edl['segs']
    info = edl['info']; bars = edl['bars'] or dict(x=0, y=0, w=info['w'], h=info['h'])
    box = person_box(edl); dur = edl['edited_duration']
    slides = edl.get('slides') if edl['layout'] == 'slides' else None
    n = len(segs); zs = plan_zoom(segs)
    fc = [f'[0:v]fps={FPS},crop={bars["w"]}:{bars["h"]}:{bars["x"]}:{bars["y"]},crop={box["w"]}:{box["h"]}:{box["x"]}:{box["y"]},setpts=PTS-STARTPTS,'
          + (f'split={n}' + ''.join(f'[v{i}]' for i in range(n)) if n > 1 else 'null[v0]')]
    fc.append((f'[1:a]asplit={n}' + ''.join(f'[a{i}]' for i in range(n))) if n > 1 else '[1:a]anull[a0]')   # 1 = clean voice
    for i, s in enumerate(segs):
        a, b = s['a'], s['b']
        fc.append(f'[v{i}]trim={a}:{b},setpts=PTS-STARTPTS{zoom_filter(edl, zs[i], box)},setsar=1[tv{i}]')
        fc.append(f'[a{i}]atrim={a}:{b},asetpts=PTS-STARTPTS,afade=t=in:d=0.03,afade=t=out:st={max(0, b-a-.03)}:d=0.03[ta{i}]')
    fc.append(''.join(f'[tv{i}][ta{i}]' for i in range(n)) + f'concat=n={n}:v=1:a=1[cv][ca]')
    import compose
    fc.append(f'[ca]{compose.VOICE_FX},'
              'loudnorm=I=-16:TP=-1.5:LRA=9,aresample=48000,aformat=channel_layouts=stereo[aout]')
    stack = aspect != '16x9'
    bgcol = '0x0f2a44'
    # lecturer size first, so the slide gets exactly the room that is left
    if kind == 'green':
        if slides: lh = H if not stack else int(H * (.64 if aspect == '9x16' else .40))
        else: lh = H if not stack else int(H * .78)
        lw = int(lh * box['w'] / box['h']) // 2 * 2
    if slides or kind == 'green':
        fc.append(f'color=c={bgcol}:s={W}x{H}:r={FPS}:d={dur:.3f},format=yuv420p[bg0]')
    if slides:
        if not stack and kind == 'green':
            sw = int(W - lw - W * .02) // 2 * 2; sw = min(sw, int(W * .62)); sh = int(sw * 9 / 16) // 2 * 2
            pos = f'0:(H-h)/2'
        elif not stack: sw, sh, pos = W, H, '0:0'
        else: sw, sh = W, int(W * 9 / 16) // 2 * 2; pos = f'0:{int(H*.05)}'
        tr = .45; segn = []
        for i, sl in enumerate(slides):
            d = (sl['end'] - sl['start']) + (tr if i < len(slides) - 1 else 0)
            card = f'card{i}_{sw}x{sh}.png'; slide_card(sl['png'], os.path.join(wd, card), sw, sh)
            fc.append(f"movie={card},loop=loop=-1:size=1,trim=duration={d:.3f},fps={FPS},setpts=PTS-STARTPTS,"
                      f"zoompan=z='1+0.02*on/{max(1,int(d*FPS))}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={sw}x{sh}:fps={FPS},format=yuv420p[sl{i}]")
            segn.append(f'sl{i}')
        cur = segn[0]; acc = slides[0]['end'] - slides[0]['start']
        for i in range(1, len(segn)):
            fc.append(f'[{cur}][{segn[i]}]xfade=transition=slideleft:duration={tr}:offset={acc:.3f}[x{i}]'); cur = f'x{i}'
            acc += slides[i]['end'] - slides[i]['start']
        fc.append(f'[{cur}]trim=duration={dur:.3f},setpts=PTS-STARTPTS[slv]')
        fc.append(f'[bg0][slv]overlay={pos}[bg1]')
    elif kind == 'green': fc.append('[bg0]null[bg1]')
    if kind == 'green':
        fc.append(f'[cv]{compose.key_chain(edl)},scale={lw}:{lh},format=yuva420p[lecs]')
        lx = W - lw - int(W * .01) if not stack else (W - lw) // 2
        py = edl['person'][1] if edl.get('person') else .07
        ly = H - lh + int(max(0, HEADROOM - py) * lh)      # push down so the wide shot also has headroom (waist-up, bottom is cropped)
        fc.append(f'[bg1][lecs]overlay={lx}:{ly}:format=auto[vout]')
    else:
        face = edl['face']; bw, bh = box['w'], box['h']
        if slides and not stack: ww, wh = int(W * .194), int(H * .285)
        elif slides: top = int(H * .05) + sh; ww, wh = W, (H - top) // 2 * 2
        else: ww, wh = W, H
        if not slides and abs(bw / bh - W / H) > .2:
            fc.append('[cv]split[pa][pb]')
            fc.append(f'[pa]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:4,eq=brightness=-0.12[pbg]')
            fc.append(f'[pb]scale={W}:{H}:force_original_aspect_ratio=decrease[pfg]')
            fc.append('[pbg][pfg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[vout]')
        else:
            ar = ww / wh; fw_ = face[2] * bw if face else bw
            tw = min(bw, max(fw_ * 3.2, bw * (.9 if not slides else 0)))
            chc = min(bh, tw / ar); cwc = chc * ar
            if cwc > bw: cwc = bw; chc = cwc / ar
            fx, fy = (face[0], face[1]) if face else (.5, .4)
            cx = min(max(fx * bw - cwc / 2, 0), bw - cwc); cy = min(max(fy * bh - chc * .42, 0), bh - chc)
            fc.append(f'[cv]crop={int(cwc)//2*2}:{int(chc)//2*2}:{int(cx)}:{int(cy)},scale={ww}:{wh},format=yuv420p[lecs]')
            if slides and not stack: fc.append(f'[bg1][lecs]overlay={W-ww}:0[vout]')
            elif slides: fc.append('[bg1][lecs]overlay=0:H-h[vout]')
            else: fc.append('[lecs]null[vout]')
    last = 'vout'
    caps = caption_events(edl)
    if caps:
        ass_name = f'cap_{aspect}.ass'; ass = os.path.join(wd, ass_name)
        side = slides and kind == 'green' and not stack
        write_ass(caps, ass, W, H, aspect, ml=int(W * .02) if side else None, mr=int(W - sw + W * .02) if side else None)
        fc.append(f"[{last}]subtitles={ass_name}[vcap]"); last = 'vcap'
    main = os.path.join(wd, f'main_{aspect}.mp4')
    (lambda cmd, cwd: run_progress(cmd, dur, progress, cwd) if progress else run(cmd, cwd=cwd))([FF, '-v', 'error', '-y', '-i', os.path.abspath(edl['source']), '-i', voice_track(edl, wd), '-filter_complex', ';'.join(fc), '-map', f'[{last}]', '-map', '[aout]',
         '-c:v', 'libx264', '-preset', 'veryfast' if fast else 'medium', '-crf', str(crf), *COLOUR, '-r', str(FPS), *TIMEBASE,
         '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2', '-movflags', '+faststart', '-t', f'{dur:.3f}', os.path.abspath(main)], wd)
    return main

def same_clock(path):
    """The part, with the time units all parts share. Joined without re-encoding, a part with other units plays many times
    too fast or too slow after the join; one that comes out different is rewritten (no quality lost), never joined as is."""
    tb = run([FP, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=time_base', '-of', 'csv=p=0', path]).stdout.strip().strip(',')
    if tb == '1/' + TIMEBASE[1]: return path
    o = os.path.splitext(path)[0] + '_clock.mp4'
    run([FF, '-v', 'error', '-y', '-i', path, '-c', 'copy', *TIMEBASE, o]); return o

def render(edl, out, aspect='16x9', crf=23, preview=False, fast=False, workdir=None, progress=None):
    W, H = ASPECTS[aspect]
    if preview: W, H = W // 2, H // 2
    wd = workdir or os.path.join(os.path.dirname(os.path.abspath(out)), '_work'); os.makedirs(wd, exist_ok=True)
    bgcol = '0x0f2a44'
    if edl['kind'] == 'green' and aspect == '16x9' and os.environ.get('PROFCLIP_CLASSIC') != '1':
        import compose                              # shot-based edit: real shot changes hide every cut
        main = os.path.join(wd, f'main_{aspect}.mp4')
        compose.render_main(edl, main, W, H, crf=17 if not fast else 26, preset='veryfast' if fast else 'medium', workdir=wd, progress=progress)
    else:
        main = _render_classic(edl, aspect, W, H, wd, crf, fast, progress)
    parts = []
    def client_clip(path, tag):
        o = os.path.join(wd, f'{tag}_{aspect}.mp4')
        pi = probe(path); has_a = pi['has_audio']
        vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease:{to709(pi['space'])},format=yuv420p,{AS709},"
              f'pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={bgcol},setsar=1,fps={FPS}')
        cmd = [FF, '-v', 'error', '-y', '-i', path] + ([] if has_a else ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo'])
        cmd += ['-vf', vf] + (['-af', 'loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000'] if has_a else []) + ['-map', '0:v', '-map', '0:a' if has_a else '1:a', '-shortest', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(crf),
                *COLOUR, *TIMEBASE, '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2', o]
        run(cmd); return o
    if edl.get('intro_video'): parts.append(client_clip(edl['intro_video'], 'cintro'))
    elif edl.get('intro') and edl.get('title'):
        png = title_card(os.path.join(wd, f'intro_{aspect}.png'), W, H, edl['title'], edl.get('lecturer') or '', 'אוניברסיטת תל אביב', *_card_colors(edl), **_card_extras(edl))
        wav = music_bed(os.path.join(wd, 'intro.wav'), 5, edl.get('music'))
        parts.append(make_clip(png, wav, 5, W, H, os.path.join(wd, f'intro_{aspect}.mp4')))
    parts.append(main)
    if edl.get('outro_video'): parts.append(client_clip(edl['outro_video'], 'coutro'))
    elif edl.get('outro') and edl.get('title'):
        png = title_card(os.path.join(wd, f'outro_{aspect}.png'), W, H, 'תודה על הצפייה', edl['title'], 'אוניברסיטת תל אביב', *_card_colors(edl), **_card_extras(edl, credits=True))
        wav = music_bed(os.path.join(wd, 'outro.wav'), 4, edl.get('music'))
        parts.append(make_clip(png, wav, 4, W, H, os.path.join(wd, f'outro_{aspect}.mp4')))
    if len(parts) == 1: shutil.copyfile(parts[0], out)
    else:
        parts = [same_clock(p) for p in parts]
        lst = os.path.join(wd, f"list_{aspect}.txt")
        with open(lst, 'w', encoding='utf-8') as f:          # Hebrew folder names: the Windows default codepage left this file empty
            f.write(''.join("file '%s'\n" % os.path.abspath(p).replace(chr(92), '/').replace("'", "'\\''") for p in parts))
        run([FF, '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', '-metadata', f'comment={STAMP}',
             '-metadata', 'encoder=ProfClip', '-movflags', '+faststart', out])
    return out

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('video'); ap.add_argument('-o', '--out', default='out')
    ap.add_argument('--pptx'); ap.add_argument('--srt'); ap.add_argument('--cues'); ap.add_argument('--aspects', default='16x9,9x16,1x1')
    ap.add_argument('--title'); ap.add_argument('--lecturer'); ap.add_argument('--music'); ap.add_argument('--no-captions', action='store_true'); ap.add_argument('--intro-video'); ap.add_argument('--outro-video')
    ap.add_argument('--no-cut', action='store_true'); ap.add_argument('--preview', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    slides = slides_from_pptx(a.pptx, os.path.join(a.out, 'slides')) if a.pptx else None
    cues = json.load(open(a.cues)) if a.cues else None
    edl = build_edl(a.video, slides, a.srt, cut=not a.no_cut, cues=cues, title=a.title, lecturer=a.lecturer, music=a.music, captions=not a.no_captions,
                    slide_texts=__import__('match').slide_texts(a.pptx) if a.pptx else None, intro_video=a.intro_video, outro_video=a.outro_video)
    json.dump(edl, open(os.path.join(a.out, 'edl.json'), 'w'), ensure_ascii=False, indent=1)
    print('kind=%s segs=%d dur %.1f->%.1f flips=%d' % (edl['kind'], len(edl['segs']), edl['info']['dur'], edl['edited_duration'], sum(s['flip'] for s in edl['segs'])))
    for asp in a.aspects.split(','):
        p = os.path.join(a.out, f'{asp}.mp4'); render(edl, p, asp, preview=a.preview, fast=a.preview); print('wrote', p)

if __name__ == '__main__': main()
