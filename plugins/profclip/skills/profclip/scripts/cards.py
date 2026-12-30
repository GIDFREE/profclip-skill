"""ProfClip design layer: animated content cards in the Dekanat look (white, black titles, light blue accents, Open Sans).
A dark background (the demo look) gets the black version of the cards.

A card is a 1920x1080 video. Its left side is kept empty: the engine keys the lecturer in there, live, so the lecturer
keeps talking beside the card. The cards come from a plan (ProfClip/גרפיקות/plan.json) that Claude writes from the
transcript; this module only draws them. Drawn as HTML and filmed frame by frame in a headless browser (Edge or Chrome
already on the computer, or Playwright's own Chromium), stepping the animation clock.

Card types and their fields (all text in Hebrew, short):
  definition  label, term, text, [img]              a concept and what it means
  points      label, title, points[...], [num], [foot], [img]
  compare     label, title, cols[[head, text], [head, text]]
  quote       label, quotes[[text, source], ...], [img]
  chart       title, sub, bars[[name, value], ...], src        an animated bar chart (values in %)
  image       label, img, text, [credit]            a picture large, with a caption
  chapter     kicker, title, [sub]                  a section title / the closing message
In titles, <b>word</b> paints the word cyan. img: a picture file (path relative to the lecture folder).
"""
import hashlib, html, json, os, shutil, subprocess, sys, tempfile
from urllib.request import pathname2url

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(os.path.dirname(HERE), 'assets')
CY = '#00C0F3'
FPS = 25
DESIGN_VERSION = 2
TYPES = {'definition': ('term', 'text'), 'points': ('title', 'points'), 'compare': ('title', 'cols'), 'quote': ('quotes',),
         'chart': ('title', 'bars'), 'image': ('img', 'text'), 'chapter': ('title',)}


def uri(p): return 'file:' + pathname2url(os.path.abspath(p))


def esc(s): return html.escape(str(s), quote=False).replace('&lt;b&gt;', '<b>').replace('&lt;/b&gt;', '</b>')


CSS = """
@font-face{font-family:H;src:url(FONTS/heebo-hebrew-400-normal.woff2);font-weight:400;unicode-range:U+0590-05FF,U+200C-2010,U+20AA,U+25CC,U+FB1D-FB4F}
@font-face{font-family:H;src:url(FONTS/heebo-hebrew-600-normal.woff2);font-weight:600;unicode-range:U+0590-05FF,U+200C-2010,U+20AA,U+25CC,U+FB1D-FB4F}
@font-face{font-family:H;src:url(FONTS/heebo-hebrew-800-normal.woff2);font-weight:800;unicode-range:U+0590-05FF,U+200C-2010,U+20AA,U+25CC,U+FB1D-FB4F}
@font-face{font-family:H;src:url(FONTS/heebo-latin-400-normal.woff2);font-weight:400}
@font-face{font-family:H;src:url(FONTS/heebo-latin-600-normal.woff2);font-weight:600}
@font-face{font-family:H;src:url(FONTS/heebo-latin-800-normal.woff2);font-weight:800}
*{margin:0;padding:0;box-sizing:border-box}
html,body{width:1920px;height:1080px;background:#000;overflow:hidden;font-family:H,sans-serif;color:#fff}
.stage{position:absolute;inset:0}
.arcs{position:absolute;left:-330px;bottom:-420px;width:1300px;height:1300px;opacity:.55;animation:spin var(--D) linear both}
.arcs2{position:absolute;right:-520px;top:-560px;width:1000px;height:1000px;opacity:.28;animation:spin2 var(--D) linear both}
@keyframes spin{from{transform:rotate(-8deg)}to{transform:rotate(6deg)}}
@keyframes spin2{from{transform:rotate(10deg)}to{transform:rotate(-4deg)}}
.panel{position:absolute;right:110px;top:0;bottom:0;width:980px;display:flex;flex-direction:column;justify-content:center;direction:rtl;text-align:right}
.in{opacity:0;animation:rise .7s cubic-bezier(.2,.8,.2,1) both;animation-delay:var(--d,0s)}
@keyframes rise{from{opacity:0;transform:translateY(34px)}to{opacity:1;transform:none}}
.label{color:CY;font-weight:600;font-size:32px;letter-spacing:.5px;display:flex;align-items:center;gap:18px;margin-bottom:22px}
.label:before{content:"";width:56px;height:4px;background:CY;border-radius:2px}
.term{font-weight:800;font-size:118px;line-height:1.02;margin-bottom:30px}
.title{font-weight:800;font-size:76px;line-height:1.12;margin-bottom:36px}
b{color:CY;font-weight:800}
.text{font-size:44px;line-height:1.45;color:#dfe7ec;max-width:930px}
.brush{height:16px;width:0;background:CY;border-radius:10px;margin:-6px 0 34px auto;animation:grow 1s .35s cubic-bezier(.2,.8,.2,1) both;opacity:.95}
@keyframes grow{from{width:0}to{width:var(--w,260px)}}
.row{display:flex;gap:50px;align-items:center}
.circ{flex:0 0 auto;width:var(--s,360px);height:var(--s,360px);border-radius:50%;overflow:hidden;position:relative;box-shadow:0 0 0 6px #000,0 0 0 9px CY}
.circ img,.rect img{width:100%;height:100%;object-fit:cover;animation:kb var(--D) linear both}
@keyframes kb{from{transform:scale(1.14)}to{transform:scale(1.0)}}
.rect{width:960px;height:560px;border-radius:26px;overflow:hidden;position:relative;margin-bottom:34px;box-shadow:0 0 0 3px rgba(0,192,243,.8)}
.credit{font-size:20px;color:#7d8a92;margin-top:16px;direction:ltr;text-align:right}
.pts{list-style:none}
.pts li{font-size:50px;line-height:1.25;margin:0 0 30px;display:flex;align-items:center;gap:26px}
.pts li .dot{flex:0 0 auto;width:20px;height:20px;border-radius:50%;background:CY}
.pts li .num{flex:0 0 auto;width:66px;height:66px;border-radius:50%;border:3px solid CY;color:CY;font-weight:800;font-size:36px;display:flex;align-items:center;justify-content:center}
.foot{margin-top:20px;font-size:36px;color:#9fb0ba}
.cols{display:flex;gap:40px}
.col{flex:1;border-top:6px solid CY;padding-top:26px}
.col h3{font-weight:800;font-size:52px;line-height:1.15;color:CY;margin-bottom:16px}
.col p{font-size:40px;line-height:1.4;color:#e8eef1}
.col.alt{border-top-color:#fff}.col.alt h3{color:#fff}
.q{position:relative;margin-bottom:44px;padding-right:0}
.q .mark{font-weight:800;font-size:200px;line-height:.6;color:CY;height:92px;display:block}
.q .qt{font-weight:800;font-size:72px;line-height:1.18}
.q .src{margin-top:18px;font-size:34px;color:CY;font-weight:600}
.q.small .qt{font-size:58px}
.chart .bar{display:flex;align-items:center;gap:26px;margin:0 0 26px;direction:rtl}
.chart .lab{flex:0 0 330px;font-size:38px;text-align:right;color:#e8eef1}
.chart .track{flex:1;height:58px;position:relative}
.chart .fill{position:absolute;right:0;top:0;bottom:0;border-radius:8px;width:0;animation:bar 1.3s cubic-bezier(.2,.8,.2,1) both;animation-delay:var(--d)}
@keyframes bar{from{width:0}to{width:var(--w)}}
.chart .val{position:absolute;top:50%;transform:translateY(-50%);font-weight:800;font-size:40px;color:#fff;white-space:nowrap}
.src2{font-size:24px;color:#7d8a92;margin-top:22px}
.kicker{color:CY;font-weight:600;font-size:40px;margin-bottom:24px}
.big{font-weight:800;font-size:104px;line-height:1.1}
.sub{font-size:46px;color:#cfd9df;margin-top:10px}
.center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;direction:rtl}
""".replace('CY', CY)


# The white look, on top of CSS: the brand book keeps text black or grey and light blue for accents only (blue text on
# white is too pale to read), so words marked <b> get a light blue marker line under them.
LIGHT_CSS = """
@font-face{font-family:OS;src:url(BRANDFONT);font-weight:300 800}
html,body{background:#fff url(PAPER) 0 0/1920px 1080px;font-family:OS,H,sans-serif;color:#000}
.arcs,.arcs2{display:none}
.label,.kicker,.q .src{color:#4a4a4a}
.text,.sub{color:#333}.foot,.credit,.src2{color:#666}
.term{font-size:104px}.title{font-size:68px}.big{font-size:92px}
b{color:#000;background:linear-gradient(CY,CY) 0 92%/100% .16em no-repeat}
.circ{box-shadow:0 0 0 6px #fff,0 0 0 10px CY}
.rect{box-shadow:0 10px 40px rgba(0,0,0,.18)}
.pts li .num{color:#000}
.col h3{color:#000}.col p{color:#333}.col.alt{border-top-color:#000}.col.alt h3{color:#000}
.chart .lab{color:#222}.chart .val{color:#000}
.chart .text{color:#555!important}
""".replace('CY', CY)


def arcs_svg(cls):
    rs = [(620, 7, .9), (560, 3, .6), (500, 12, .85), (440, 3, .45), (380, 6, .7)]
    segs = []
    import math
    for k, (r, w, o) in enumerate(rs):
        for a0, a1 in [(200 + k * 17, 320 + k * 9), (340 + k * 11, 395 + k * 13)]:
            x0, y0 = 650 + r * math.cos(math.radians(a0)), 650 + r * math.sin(math.radians(a0))
            x1, y1 = 650 + r * math.cos(math.radians(a1)), 650 + r * math.sin(math.radians(a1))
            large = 1 if (a1 - a0) % 360 > 180 else 0
            segs.append(f'<path d="M{x0:.1f},{y0:.1f} A{r},{r} 0 {large} 1 {x1:.1f},{y1:.1f}" stroke="{CY}" stroke-opacity="{o}" stroke-width="{w}" fill="none" stroke-linecap="round"/>')
    return f'<svg class="{cls}" viewBox="0 0 1300 1300">{"".join(segs)}</svg>'


def body(c):
    t, d = c['type'], lambda i: f'style="--d:{.15 + i * .14:.2f}s"'
    lab = f'<div class="label in" {d(0)}>{esc(c["label"])}</div>' if c.get('label') else ''
    img = c.get('img')
    if t == 'definition':
        txt = f'{lab}<div class="term in" {d(1)}>{esc(c["term"])}</div><div class="brush" style="--w:{min(520, 70 * len(c["term"]))}px"></div><div class="text in" {d(2)}>{esc(c["text"])}</div>'
        if img:
            return f'<div class="panel"><div class="row"><div style="flex:1">{txt}</div><div class="circ in" {d(1)} style="--s:360px"><img src="{img}"></div></div></div>'
        return f'<div class="panel">{txt}</div>'
    if t == 'points':
        lis = ''.join(f'<li class="in" {d(2 + i)}>' + (f'<span class="num">{i + 1}</span>' if c.get('num') else '<span class="dot"></span>') + f'{esc(p)}</li>' for i, p in enumerate(c['points']))
        foot = f'<div class="foot in" {d(3 + len(c["points"]))}>{esc(c["foot"])}</div>' if c.get('foot') else ''
        txt = f'{lab}<div class="title in" {d(1)}>{esc(c["title"])}</div><ul class="pts">{lis}</ul>{foot}'
        if img:
            return f'<div class="panel"><div class="row"><div style="flex:1">{txt}</div><div class="circ in" {d(1)} style="--s:330px"><img src="{img}"></div></div></div>'
        return f'<div class="panel">{txt}</div>'
    if t == 'compare':
        cols = ''.join(f'<div class="col{" alt" if i else ""} in" {d(2 + i)}><h3>{esc(h)}</h3><p>{esc(p)}</p></div>' for i, (h, p) in enumerate(c['cols']))
        return f'<div class="panel">{lab}<div class="title in" {d(1)}>{esc(c["title"])}</div><div class="cols">{cols}</div></div>'
    if t == 'quote':
        small = ' small' if len(c['quotes']) > 1 or any(len(q) > 30 for q, _ in c['quotes']) else ''
        qs = ''.join(f'<div class="q{small} in" {d(1 + i * 2)}><span class="mark">״</span><div class="qt">{esc(q)}</div><div class="src">{esc(s)}</div></div>' for i, (q, s) in enumerate(c['quotes']))
        if img:
            return f'<div class="panel"><div class="row"><div style="flex:1">{lab}{qs}</div><div class="circ in" {d(2)} style="--s:340px"><img src="{img}"></div></div></div>'
        return f'<div class="panel">{lab}{qs}</div>'
    if t == 'image':
        return (f'<div class="panel">{lab}<div class="rect in" {d(1)}><img src="{img}"></div>'
                f'<div class="text in" {d(2)}>{esc(c["text"])}</div><div class="credit in" {d(3)}>{esc(c.get("credit", ""))}</div></div>')
    if t == 'chart':
        mx = max(v for _, v in c['bars'])
        bars = ''
        for i, (n, v) in enumerate(c['bars']):
            w = 100 * v / (mx * 1.38); col = CY if v == mx else f'rgba(0,192,243,{.35 + .45 * v / mx:.2f})'
            bars += (f'<div class="bar in" {d(2 + i * .6)}><div class="lab">{esc(n)}</div><div class="track">'
                     f'<div class="fill" style="--w:{w:.1f}%;--d:{.6 + i * .25:.2f}s;background:{col}"></div>'
                     f'<div class="val" data-v="{v}" data-d="{.6 + i * .25:.2f}" style="right:calc({w:.1f}% + 18px)">0%</div></div></div>')
        return (f'<div class="panel chart"><div class="title in" {d(0)} style="font-size:60px;margin-bottom:10px">{esc(c["title"])}</div>'
                f'<div class="text in" {d(1)} style="font-size:36px;margin-bottom:40px;color:#9fb0ba">{esc(c["sub"])}</div>{bars}'
                f'<div class="src2 in" {d(6)}>מקור: {esc(c["src"])}</div></div>')
    if t == 'chapter':
        sub = f'<div class="sub in" {d(3)}>{esc(c["sub"])}</div>' if c.get('sub') else ''
        return (f'<div class="panel"><div class="kicker in" {d(0)}>{esc(c["kicker"])}</div><div class="big in" {d(1)}>{esc(c["title"])}</div>'
                f'<div class="brush" style="--w:340px;margin-top:26px"></div>{sub}</div>')
    raise ValueError(t)


def page(inner, D):
    return (f'<!doctype html><html lang="he"><head><meta charset="utf-8"><style>{CSS}</style></head>'
            f'<body style="--D:{D}s"><div class="stage">{arcs_svg("arcs")}{arcs_svg("arcs2")}{inner}</div>'
            '<script>window.setT=t=>{document.getAnimations().forEach(a=>{a.pause();a.currentTime=t*1000});'
            'document.querySelectorAll(".val").forEach(e=>{const v=+e.dataset.v,dd=+e.dataset.d,k=Math.max(0,Math.min(1,(t-dd)/1.3));'
            'const ease=1-Math.pow(1-k,3);e.textContent=(Math.round(v*ease*10)/10)+"%";e.style.opacity=k>0?1:0;});};</script></body></html>')


def intro_page(title, sub, D, logo):
    inner = (f'<div class="center"><img class="in" style="--d:.2s;width:560px;margin-bottom:70px" src="{logo}">'
             f'<div class="big in" style="--d:.6s;font-size:130px">{esc(title)}</div><div class="brush" style="--w:360px;margin:22px auto 26px"></div>'
             + (f'<div class="sub in" style="--d:1.0s">{esc(sub)}</div>' if sub else '') + '</div>')
    return page(inner, D)


def check_plan(cards, folder):
    """Problems Claude should fix in the plan (empty list = fine)."""
    bad, ids = [], set()
    for i, c in enumerate(cards):
        n = c.get('id') or f'#{i + 1}'
        if not c.get('id'): bad.append(f'{n}: needs an "id"')
        elif c['id'] in ids or c['id'] in ('intro', 'outro'): bad.append(f'{n}: the id is used twice or reserved')
        ids.add(c.get('id'))
        t = c.get('type')
        if t not in TYPES: bad.append(f'{n}: unknown type {t!r}'); continue
        for k in TYPES[t]:
            if not c.get(k): bad.append(f'{n}: {t} needs "{k}"')
        if not c.get('at'): bad.append(f'{n}: needs "at" (words the lecturer says, or a time)')
        if c.get('img') and not os.path.isfile(os.path.join(folder, c['img'])): bad.append(f'{n}: picture not found: {c["img"]}')
    return bad


def _browser(p):
    errs = []
    for kw in (dict(channel='msedge'), dict(channel='chrome'), dict()):
        try: return p.chromium.launch(args=['--disable-gpu', '--font-render-hinting=none'], **kw)
        except Exception as e: errs.append(str(e).splitlines()[0] if str(e) else repr(e))
    raise RuntimeError('No browser to draw the cards with (Edge, Chrome or Playwright Chromium). '
                       'Run: python -m playwright install chromium\n' + '\n'.join(errs))


def film(pg, htmlstr, out, D, tmp):
    import engine
    hp = os.path.join(tmp, 'card.html'); open(hp, 'w', encoding='utf-8').write(htmlstr)
    fd = os.path.join(tmp, 'frames'); shutil.rmtree(fd, ignore_errors=True); os.makedirs(fd)
    pg.goto(uri(hp)); pg.wait_for_timeout(300); pg.evaluate('document.fonts.ready')
    for i in range(int(round(D * FPS))):
        pg.evaluate(f'setT({i / FPS})')
        pg.screenshot(path=os.path.join(fd, f'{i:05d}.jpg'), type='jpeg', quality=92)
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-framerate', str(FPS), '-i', os.path.join(fd, '%05d.jpg'), '-vf', f'scale={engine.to709()},format=yuv420p,{engine.AS709}', '-c:v', 'libx264',
                    '-preset', 'veryfast', '-crf', '17', *engine.COLOUR, '-r', str(FPS), out], check=True)


def render(cards, out_dir, folder, title='', subtitle='', intro=True, outro=True, say=None, accent=CY, paper=None, logo=None):
    """Draws every card (and the opening / closing) that is missing or changed. Returns {id: video path}.
    accent: the style's accent colour (hex) in place of the Dekanat cyan. paper: the light background picture the cards
    are drawn on (None: the black cards). logo: the logo file for the opening and closing."""
    accent = (accent or CY).upper()
    ar, ag, ab = (int(accent.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4))
    def tint(h): return h.replace(CY, accent).replace('rgba(0,192,243', f'rgba({ar},{ag},{ab}')
    os.makedirs(out_dir, exist_ok=True)
    meta_p = os.path.join(out_dir, 'cards_meta.json')
    meta = json.load(open(meta_p, encoding='utf-8')) if os.path.exists(meta_p) else {}
    logo = uri(logo or os.path.join(ASSETS, 'logo_dekanat_white.png'))
    light = (LIGHT_CSS.replace('PAPER', uri(paper)).replace('BRANDFONT', uri(os.path.join(os.path.dirname(ASSETS), 'fonts', 'OpenSans.ttf')))
             if paper else '')
    look = [round(FPS, 3), hashlib.md5(open(paper, 'rb').read()).hexdigest() if paper else 'black']
    jobs = []
    for c in cards:
        c = dict(c); c['seconds'] = float(c.get('seconds') or 9)
        if c.get('img'):
            ip = os.path.join(folder, c['img']); c['img'] = uri(ip); c['_m'] = os.path.getmtime(ip)
        jobs.append((c['id'], c['seconds'] + 1.0, c))
    if intro and title: jobs.append(('intro', 5.0, dict(kind='intro', title=title, sub=subtitle)))
    if outro and title: jobs.append(('outro', 4.0, dict(kind='outro', title='תודה על הצפייה', sub=' · '.join(x for x in (title, subtitle) if x))))
    todo = []
    for cid, D, c in jobs:
        sig = hashlib.md5(json.dumps([DESIGN_VERSION, look, D, c] + ([accent] if accent != CY else []), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        path = os.path.join(out_dir, f'{cid}.mp4')
        if meta.get(cid) != sig or not os.path.exists(path): todo.append((cid, D, c, sig, path))
    if todo:
        from playwright.sync_api import sync_playwright
        tmp = tempfile.mkdtemp(prefix='profclip_cards_')
        try:
            with sync_playwright() as p:
                b = _browser(p); pg = b.new_page(viewport=dict(width=1920, height=1080), device_scale_factor=1)
                for k, (cid, D, c, sig, path) in enumerate(todo):
                    if say: say('cards', k / len(todo), f'drawing {cid} ({k + 1}/{len(todo)})')
                    h = intro_page(c['title'], c['sub'], D, logo) if c.get('kind') else page(body(c), D)
                    film(pg, tint(h.replace('</style>', light + '</style>')).replace('FONTS/', uri(os.path.join(ASSETS, 'fonts')) + '/'), path, D, tmp)
                    meta[cid] = sig; json.dump(meta, open(meta_p, 'w', encoding='utf-8'), indent=1)
                b.close()
        finally: shutil.rmtree(tmp, ignore_errors=True)
    if say: say('cards', 1, f'{len(todo)} drawn, {len(jobs) - len(todo)} unchanged')
    return {cid: os.path.join(out_dir, f'{cid}.mp4') for cid, _, _ in jobs}
