#!/usr/bin/env python3
"""The university's look: logos, colours, typeface and the design styles that follow its brand book.

    python brand.py styles [--faculty F] [--course C]   the styles, best fit first for this faculty / course
    python brand.py logos                                which university logos are here; downloads missing ones

A brand lives in SKILL_DIR/brands/<name>/brand.json (now: tau). Logo files are looked for in brands/<name>/logos/,
then in the models folder (~/profclip-models/brands/<name>/), and downloaded there from the university's own page
when missing.
"""
import json, os, sys, urllib.request, urllib.error
import net

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRANDS = os.path.join(SKILL, 'brands')
FONT = os.path.join(SKILL, 'fonts', 'OpenSans.ttf')
UA = 'ProfClip/1.0 (lecture video editor; university studio)'


def load(name='tau'):
    p = os.path.join(BRANDS, name or 'tau', 'brand.json')
    if not os.path.exists(p): return None
    b = json.load(open(p, encoding='utf-8')); b['id'] = name; b['dir'] = os.path.dirname(p)
    if b.get('font'): b['font'] = os.path.normpath(os.path.join(b['dir'], b['font']))
    return b


def cache_dir(name):
    base = os.environ.get('PROFCLIP_MODELS_DIR') or os.path.join(os.path.expanduser('~'), 'profclip-models')
    return os.path.join(base, 'brands', name)


def logo_files(b, lang='he'):
    """{'on_light': path, 'on_dark': path} of the logo files found on this computer (either may be missing)."""
    if not b: return {}
    spec = (b.get('logos') or {}).get(lang) or (b.get('logos') or {}).get('he') or {}
    out = {}
    for variant, (local, _remote) in spec.items():
        for d in (os.path.join(b['dir'], 'logos'), cache_dir(b['id'])):
            if os.path.isfile(os.path.join(d, local)): out[variant] = os.path.join(d, local); break
    return out


def fetch_logos(b, langs=('he', 'en', 'he_en')):
    """Download the university's logo files that are not here yet. Returns [{file, ok, error}]."""
    res, dst = [], cache_dir(b['id'])
    for lang in langs:
        have = logo_files(b, lang)
        for variant, (local, remote) in ((b.get('logos') or {}).get(lang) or {}).items():
            if variant in have: continue
            os.makedirs(dst, exist_ok=True)
            try:
                req = urllib.request.Request(b['logo_base'] + remote, headers={'User-Agent': UA})
                data = net.urlopen(req, timeout=60).read()
                if not data.startswith(b'\x89PNG'): raise ValueError('not a PNG file')
                open(os.path.join(dst, local), 'wb').write(data); res.append(dict(file=local, ok=True))
            except Exception as ex:
                res.append(dict(file=local, ok=False, error=str(ex)[:200]))
    return res


def suggest(b, faculty='', course=''):
    """Style ids, best fit first, for this faculty / course (by the brand's keyword hints)."""
    if not b: return []
    text = f'{faculty} {course}'.lower()
    for rule in b.get('suggest') or []:
        if any(k.lower() in text for k in rule['match']): order = rule['styles']; break
    else: order = b.get('default_styles') or []
    return order + [s for s in b.get('styles', {}) if s not in order and s != 'demo_black']   # the demo look is never offered


def style_theme(b, style):
    """Theme values of a style: dark, accent, cream, background (and logo_language when it has one)."""
    s = (b or {}).get('styles', {}).get(style or '')
    return {k: v for k, v in (s or {}).items() if k not in ('label', 'about')}


# ---------- typeface ----------
def font_path(theme=None):
    f = (theme or {}).get('font')
    if f and os.path.isfile(f): return f
    if os.path.isfile(FONT): return FONT
    return next((p for p in ['C:/Windows/Fonts/arialbd.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
                             '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', '/System/Library/Fonts/Supplemental/Arial Bold.ttf',
                             '/Library/Fonts/Arial Bold.ttf'] if os.path.exists(p)), None)


def font(size, weight='Bold', theme=None):
    """The brand typeface at a size and weight (Open Sans is a variable font: Light, Regular, SemiBold, Bold...)."""
    from PIL import ImageFont
    p = font_path(theme)
    if not p: return ImageFont.load_default()
    f = ImageFont.truetype(p, int(size))
    try: f.set_variation_by_name(weight)
    except Exception: pass
    return f


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', choices=['styles', 'logos'])
    ap.add_argument('--brand', default='tau'); ap.add_argument('--faculty', default=''); ap.add_argument('--course', default='')
    a = ap.parse_args(); b = load(a.brand)
    if not b: raise SystemExit(f'no brand "{a.brand}" in {BRANDS}')
    if a.command == 'styles':
        print(json.dumps([dict(id=s, **b['styles'][s]) for s in suggest(b, a.faculty, a.course)], ensure_ascii=False, indent=1))
    else:
        got = fetch_logos(b)
        print(json.dumps(dict(downloaded=got, found={l: logo_files(b, l) for l in b.get('logos', {})}), ensure_ascii=False, indent=1))


if __name__ == '__main__': main()
