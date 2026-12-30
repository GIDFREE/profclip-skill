#!/usr/bin/env python3
"""Green-screen check: how the key looks on this footage, before the long edit.

    python project.py green FOLDER            measures the key at four moments and draws one picture to look at
    python project.py green FOLDER --auto     also tries the usual adjustments and keeps the cleanest in the settings
    python project.py green FOLDER --approve  the lecturer saw the picture and approved it (the edit waits for this)

The key rarely comes out right on the first try: a green rim on the hair, a see-through shirt, studio left beside the
lecturer. So every edit starts with this round. For each moment the picture shows the lecturer cut out over the film's
white, over black (a light halo shows), over magenta (green left on the edge shows), the matte itself (grey = see-through)
and the hair twice as large. Four numbers judge it:
  green_rim     part of the outline that still has screen colour in it           -> "remove_more"
  see_through   part of the body that is not solid                               -> "keep_more"
  screen_left   part of the screen around the lecturer that is not cleared       -> "remove_more", or "garbage"
  specks        small loose bits around the lecturer                             -> "remove_more"
  objects       solid things apart from the lecturer (a stand, a cable, a crew member): no key setting takes them
                away; --auto hides them with "garbage" when the lecturer never reaches there, else they are listed
An approval holds for the key it saw: change "key", "person" or "garbage" and the check has to be approved again.
"""
import hashlib, json, os, subprocess, sys
import numpy as np, cv2

LIMITS = dict(green_rim=.04, see_through=.006, screen_left=.002, specks=3, objects=0)
FIX = dict(green_rim='remove_more', see_through='keep_more', screen_left='remove_more', specks='remove_more', objects='garbage')
TRIES = [{}, {'remove_more': True}, {'keep_more': True}, {'spill': 3}]


def fingerprint(st):
    """What the approval is for: the lecturer's key adjustments, place and hidden parts."""
    s = json.dumps([st.get('key') or {}, st.get('person'), st.get('garbage') or []], sort_keys=True)
    return hashlib.sha1(s.encode('utf-8')).hexdigest()[:12]


def approved(st):
    return st.get('green_check') is False or st.get('green_approved') == fingerprint(st)


def keyed(src, t, edl, workdir):
    """One frame at t, keyed with edl's key: (BGR float 0-1, alpha 0-1), full size."""
    import compose, engine
    p = os.path.join(workdir, 'keyed.png')
    fc = f'[0:v]{compose.garbage_chain(edl)}{compose.key_chain(edl)},format=rgba[o]'
    subprocess.run([engine.FF, '-v', 'error', '-y', '-ss', f'{t:.3f}', '-i', src, '-filter_complex', fc, '-map', '[o]',
                    '-frames:v', '1', p], check=True)
    im = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_UNCHANGED).astype(np.float32) / 255
    return im[..., :3], im[..., 3]


def measure(bgr, a, screen='green', person=None):
    """The numbers for one keyed frame, the lecturer's outline box and the solid things away from them.
    person: the lecturer's place (x, y, w, h in pixels) from green_stats; the outline is the part that meets it, so a
    stand or a crew member at the side is never taken for the lecturer. None when the lecturer is not in this frame."""
    H, W = a.shape; r = max(2, round(H / 360))
    solid = (a > .5).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(solid)
    if n < 2: return None
    if person:
        px, py, pw, ph = person; m = np.zeros_like(solid); m[py:py + ph, px:px + pw] = 1
        overlap = [int(((lab == i) & (m > 0)).sum()) for i in range(n)]
        big = 1 + int(np.argmax(overlap[1:]))
        if overlap[big] < .12 * pw * ph: return None                          # the lecturer is not here
    else: big = 1 + int(np.argmax(stats[1:, 4]))
    me = (lab == big).astype(np.uint8); body = np.zeros_like(solid)
    def close(seen, line):                                   # the frame's edge closes the outline where the lecturer
        idx = np.flatnonzero(seen)                           # meets it, so a gap that reaches the edge counts as a hole
        if idx.size: line[idx[0]:idx[-1] + 1] = 1
    close(me[-3:].any(0), me[-1]); close(me[:, :3].any(1), me[:, 0]); close(me[:, -3:].any(1), me[:, -1])
    cs, _ = cv2.findContours(me, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(body, cs, -1, 1, -1)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    core = cv2.erode(body, k, iterations=3) > 0
    band = (cv2.dilate(body, k) > 0) & ~(cv2.erode(body, k) > 0) & (a > .2)
    far = cv2.dilate(body, k, iterations=8) == 0
    sc, o1, o2 = (1, 2, 0) if screen == 'green' else (0, 2, 1)
    tint = bgr[..., sc] - np.maximum(bgr[..., o1], bgr[..., o2])
    x, y, w, h = cv2.boundingRect(body)
    pad = int(.15 * max(w, h)); near = np.zeros_like(far); near[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad] = True
    objects, specks = [], 0
    for i in range(1, n):                                    # solid things apart from the lecturer: a stand, a cable,
        if i == big or not far[lab == i].mean() > .5: continue   # a crew member - no key setting takes those away
        if stats[i, 4] >= .0004 * H * W: objects.append([int(v) for v in stats[i, :4]])
        elif stats[i, 4] >= 4 * r * r and near[stats[i, 1] + stats[i, 3] // 2, stats[i, 0] + stats[i, 2] // 2]: specks += 1
    residue = far & near & (a > .15) & (a < .85)             # the screen itself not cleared: see-through haze
    return dict(green_rim=round(float((tint[band] > .045).mean()) if band.any() else 0.0, 4),
                see_through=round(float((a[core] < .85).mean()) if core.any() else 0.0, 4),
                screen_left=round(float(residue[far & near].mean()) if (far & near).any() else 0.0, 4),
                specks=specks, objects=len(objects)), (x, y, w, h), objects


def score(m):
    return sum(float(np.log1p(m[k] / LIMITS[k])) if LIMITS[k] else 2.0 * m[k] for k in LIMITS)


def _label(im, text, x, y):
    from PIL import Image, ImageDraw
    import brand, engine
    pil = Image.fromarray(cv2.cvtColor(im, cv2.COLOR_BGR2RGB)); d = ImageDraw.Draw(pil)
    f = brand.font(max(14, im.shape[0] // 22))
    t = text if engine._has_raqm() else engine._visual(text)
    d.text((x, y), t, font=f, fill=(255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0), anchor='ra')
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


def tiles(bgr, a, box, th=300):
    """One row: over white, black, magenta, the matte, the hair x2."""
    H, W = a.shape; x, y, w, h = box; pad = int(.12 * max(w, h))
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(W, x + w + pad), min(H, y + h + pad)
    c, al = bgr[y0:y1, x0:x1], a[y0:y1, x0:x1, None]
    over = lambda col: c * al + np.array(col, np.float32) * (1 - al)
    hy1 = min(y1, y + int(.3 * h) + pad // 2); hx0, hx1 = max(0, x + w // 2 - int(.35 * w) - pad // 2), min(W, x + w // 2 + int(.35 * w) + pad // 2)
    hair = bgr[y0:hy1, hx0:hx1] * a[y0:hy1, hx0:hx1, None]
    out = []
    for im, name in ((over((1, 1, 1)), 'על הרקע'), (over((0, 0, 0)), 'על שחור'), (over((1, 0, 1)), 'על ורוד'),
                     (np.repeat(al, 3, 2), 'מסכה'), (hair, 'שיער ×2')):
        im = (np.clip(im, 0, 1) * 255).astype(np.uint8)
        im = cv2.resize(im, (max(2, int(im.shape[1] * th / im.shape[0])), th), interpolation=cv2.INTER_AREA)
        out.append(_label(im, name, im.shape[1] - 8, 6))
    return np.hstack([np.pad(t, ((4, 4), (4, 4), (0, 0)), constant_values=128) for t in out])


def moments(src, info, key, person, n=4):
    """Moments with the lecturer in the picture: the head at its highest, the two with the most movement, a calm one."""
    import engine
    ts = [info['dur'] * (k + .5) / 16 for k in range(16)]
    ims = [engine.frame_at(src, t, '320:-2') for t in ts]
    def here(im):
        if im is None or not person: return im is not None
        h, w = im.shape[:2]; x, y, pw, ph = person
        box = im[int(y * h):int((y + ph) * h), int(x * w):int((x + pw) * w)]
        return box.size and (engine._screen_diff(box, key.get('screen', 'green')) < .45 * float(key.get('hi') or 60)).mean() > .15
    ok = [i for i in range(len(ts)) if here(ims[i])] or list(range(len(ts)))
    move = {i: float(np.abs(ims[i].astype(np.int16) - ims[i - 1]).mean()) if i and ims[i] is not None and ims[i - 1] is not None else 0.0
            for i in ok}
    order = sorted(ok, key=lambda i: -move[i])
    got = [key.get('head_t', ts[ok[0]])] + [ts[i] for i in order[:2]] + [ts[order[-1]]] + [ts[i] for i in ok]
    out = []
    for t in got:
        if len(out) < n and all(abs(t - u) > .5 for u in out): out.append(min(t, info['dur'] - .2))
    return out


def check(src, st, workdir, auto=False):
    import engine, copy
    os.makedirs(workdir, exist_ok=True)
    info = engine.probe(src); bars = engine.detect_bars(src, info)
    green, key0, person, _ = engine.green_stats(src, info, bars)
    if not green: return dict(green=False)
    person = engine.asked_person(st) or person
    W, H = info['w'], info['h']
    pbox = [int(person[0] * W), int(person[1] * H), int(person[2] * W), int(person[3] * H)] if person else None
    times = moments(src, info, key0, person)
    def run(kv, garbage):
        key = engine.adjust_key(copy.deepcopy(key0), kv)
        edl = dict(info=info, key=key, garbage=key['garbage'] + [list(g) for g in garbage])
        rows, things = [], []
        for t in times:
            bgr, a = keyed(src, t, edl, workdir)
            got = measure(bgr, a, key.get('screen', 'green'), pbox)
            if got: rows.append((t, got[0], got[1], bgr, a)); things += [(o, got[1]) for o in got[2]]
        worst = {k: max([r[1][k] for r in rows] or [0]) for k in LIMITS}
        return key, rows, worst, things
    mine, mine_g = dict(st.get('key') or {}), [list(g) for g in st.get('garbage') or []]
    tried = [(mine, mine_g)] + ([(dict(mine, **t), mine_g) for t in TRIES if t and not any(mine.get(k) for k in t)] if auto else [])
    best, log, extra = None, [], []
    for kv, g in tried:
        key, rows, worst, things = run(kv, g); log.append(dict(key=kv, measured=worst))
        if best is None or score(worst) < score(best[3]) - .1: best = (kv, key, rows, worst, g, things)
        if score(worst) == 0: break
    kv, key, rows, worst, g, things = best
    if auto and worst['objects'] and rows:                   # things that are not the lecturer: hide them, unless the
        reach = None                                         # lecturer reaches there in any of the moments
        for _, _, (x, y, w, h), _, _ in rows:
            reach = (x, y, x + w, y + h) if reach is None else (min(reach[0], x), min(reach[1], y), max(reach[2], x + w), max(reach[3], y + h))
        pad, gap = int(.01 * W), int(.02 * W)                # a little round the thing, and clear of the lecturer
        for (ox, oy, ow, oh), _ in things:
            r = (ox - pad, oy - pad, ox + ow + pad, oy + oh + pad)
            if r[2] < reach[0] - gap or r[0] > reach[2] + gap or r[3] < reach[1] - gap:
                box = [round(max(0, r[0]) / W, 3), round(max(0, r[1]) / H, 3), round((min(W, r[2]) - max(0, r[0])) / W, 3), round((min(H, r[3]) - max(0, r[1])) / H, 3)]
                for e in extra:                              # the same thing seen at another moment: one box
                    if box[0] < e[0] + e[2] and e[0] < box[0] + box[2] and box[1] < e[1] + e[3] and e[1] < box[1] + box[3]:
                        x0, y0 = min(e[0], box[0]), min(e[1], box[1]); x1, y1 = max(e[0] + e[2], box[0] + box[2]), max(e[1] + e[3], box[1] + box[3])
                        e[:] = [round(x0, 3), round(y0, 3), round(x1 - x0, 3), round(y1 - y0, 3)]; break
                else: extra.append(box)
        if extra:
            k2, rows2, worst2, things2 = run(kv, g + extra); log.append(dict(key=kv, garbage=g + extra, measured=worst2))
            if worst2['see_through'] <= worst['see_through'] + .002 and score(worst2) < score(worst) - .1:
                key, rows, worst, g, things = k2, rows2, worst2, g + extra, things2
            else: extra = []
    pic = os.path.join(workdir, 'green_check.jpg')
    if rows:
        strips = [tiles(bgr, a, box) for _, _, box, bgr, a in rows]
        w = max(s.shape[1] for s in strips)
        strips = [np.pad(s, ((0, 0), (0, w - s.shape[1]), (0, 0)), constant_values=255) for s in strips]
        cv2.imencode('.jpg', np.vstack(strips), [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tofile(pic)
    bad = [k for k in LIMITS if worst[k] > LIMITS[k]]
    return dict(green=True, ok=not bad and bool(rows), measured=worst, limits=LIMITS, problems=bad + ([] if rows else ['lecturer_not_seen']),
                suggest=sorted({FIX[k] for k in bad if not kv.get(FIX[k])}), key_used=kv, changed=kv != mine,
                garbage_added=extra or None, objects=[[round(o[0] / W, 3), round(o[1] / H, 3), round(o[2] / W, 3), round(o[3] / H, 3)] for o, _ in things][:6] or None,
                tried=log if len(log) > 1 else None, moments=[round(t, 1) for t in times], picture=pic, quality=key0.get('quality'))


def cmd(folder, auto=False, approve=False):
    import project, engine
    folder = os.path.abspath(folder); project.migrate(folder); found = project.scan(folder)
    st = project.load_settings(folder, found); project.split_screen(found, st, folder)
    if not found['videos']: raise SystemExit('No video found in the folder.')
    sp = project.settings_path(folder); user = json.load(open(sp, encoding='utf-8')) if os.path.exists(sp) else {}
    if approve:
        user['green_approved'] = fingerprint(dict(st, **user)); json.dump(user, open(sp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print(json.dumps(dict(approved=True, for_key=user.get('key') or {}), ensure_ascii=False)); return
    src = found['videos'][0]; engine.set_fps(src)
    res = check(src, st, project.pc(folder, project.WORK, 'green'), auto)
    if res.get('changed') or res.get('garbage_added'):        # --auto found a cleaner key: it goes into the settings
        if res.get('changed'): user['key'] = res['key_used']
        if res.get('garbage_added'): user['garbage'] = list(user.get('garbage') or []) + res['garbage_added']
        json.dump(user, open(sp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if res.get('green'):
        res['approved'] = approved(dict(st, **user))
        json.dump({k: v for k, v in res.items()}, open(os.path.join(project.pc(folder, project.WORK), 'green_check.json'), 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    a = sys.argv[1:]
    cmd(next(x for x in a if not x.startswith('--')), '--auto' in a, '--approve' in a)
