#!/usr/bin/env python3
"""Free archive pictures from Wikimedia Commons, with the credit their licence asks for.

    python project.py archive search "words" [--lang he] [--category "Commons category"] [--limit 12]
    python project.py archive fetch FOLDER "File:Name.jpg"

search prints candidates (title, description, author, licence, size, page) - only free licences that allow use in a
lecture video: public domain, CC0, CC BY, CC BY-SA. Nothing is downloaded.
fetch saves the picture (1920 px wide at most) in FOLDER/ProfClip/גרפיקות/תמונות/ and its credit beside it (picture.jpg.json);
the editor shows the credit on screen while the picture is up and lists it on the closing card.

Wikimedia Commons is where Wikimedia Israel (wikimedia.org.il) and its partner archives and museums upload their
collections, so a search in Hebrew finds Israeli archive material too. Pictures are suggestions for the lecturer: a
picture goes into the video only after the lecturer agrees, and only where it helps to understand (see
references/pedagogy.md).
"""
import argparse, html, json, os, re, sys, urllib.parse, urllib.request
import net

API = 'https://commons.wikimedia.org/w/api.php'
UA = 'ProfClip/1.0 (lecture video editor for a university studio; Python urllib)'
FREE = re.compile(r'^(public domain|pd\b|pd-|cc0|cc[- ]by(-sa)?(\s|-|$)|cc[- ]by(-sa)?[- ]?\d)', re.I)
NOT_FREE = re.compile(r'\b(nc|nd)\b|non-?commercial|no ?deriv', re.I)


class Busy(Exception): pass


def _get(params, tries=3):
    """One API call. Commons throttles busy periods (HTTP 429, 'too busy'): wait and try once more, then say so."""
    import time, urllib.error
    q = urllib.parse.urlencode(dict(params, format='json', formatversion=2))
    for k in range(tries):
        try:
            req = urllib.request.Request(f'{API}?{q}', headers={'User-Agent': UA})
            r = json.loads(net.urlopen(req, timeout=40).read().decode('utf-8'))
        except urllib.error.HTTPError as ex:
            if ex.code != 429: raise
            r = dict(error=dict(code='http-429', info='too many requests'))
        err = r.get('error')
        if not err: return r
        if 'busy' not in err.get('code', '') and err.get('code') != 'http-429' and 'ratelimit' not in err.get('code', ''):
            raise RuntimeError(f"Commons refused the search: {err.get('info')}")
        if k + 1 < tries: time.sleep(8 * (k + 1) ** 2)           # 8 s, then 32 s
    raise Busy('Wikimedia Commons is busy right now (it limits searches); try again in a few minutes')


def _text(v):
    """Commons metadata is HTML: tags out, entities decoded, spaces tidied."""
    v = re.sub(r'<[^>]+>', ' ', v or ''); v = html.unescape(v)
    return re.sub(r'\s+', ' ', v).strip()


def _meta(page, lang):
    ii = (page.get('imageinfo') or [{}])[0]; em = ii.get('extmetadata') or {}
    def g(k): return _text((em.get(k) or {}).get('value', ''))
    lic = g('LicenseShortName') or g('UsageTerms')
    artist = g('Artist') or g('Credit') or 'unknown'
    artist = artist[:80]
    free = bool(FREE.search(lic)) and not NOT_FREE.search(lic)
    src = 'ויקישיתוף' if lang == 'he' else 'Wikimedia Commons'
    who = 'צילום' if lang == 'he' else 'Photo'
    credit = f'{who}: {artist} | {lic} | {src}' if 'public domain' not in lic.lower() and lic.lower() not in ('pd', 'cc0') \
        else f'{src} | {lic}'
    return dict(title=page.get('title'), description=g('ImageDescription')[:300], author=artist, license=lic,
                license_url=g('LicenseUrl'), date=g('DateTimeOriginal')[:40], width=ii.get('width'), height=ii.get('height'),
                mime=ii.get('mime'), page=ii.get('descriptionurl'), url=ii.get('thumburl') or ii.get('url'),
                free=free, credit=credit)


IMG = dict(prop='imageinfo', iiprop='url|size|mime|extmetadata', iiurlwidth=1920)


def _found(r, lang, words, limit, how):
    pages = sorted((r.get('query') or {}).get('pages') or [], key=lambda p: p.get('index', 0))
    found = [_meta(p, lang) for p in pages if (p.get('imageinfo') or [{}])[0].get('mime', '').startswith('image/')]
    ok = [f for f in found if f['free'] and (f.get('width') or 0) >= 800]
    return dict(query=words, shown=ok[:limit], left_out=len(found) - len(ok[:limit]), found_by=how,
                note='only free licences (public domain, CC0, CC BY, CC BY-SA), at least 800 px wide')


def _in_category(cat, words, lang, limit):
    cat = cat if cat.startswith('Category:') else 'Category:' + cat
    r = _get(dict(action='query', generator='categorymembers', gcmtitle=cat, gcmtype='file', gcmlimit=50, uselang=lang, **IMG))
    return _found(r, lang, words, limit, f'files in {cat}')


def search(words, lang='he', category='', limit=12):
    """Full-text search first. Commons often refuses it to anonymous users ('cirrussearch-too-busy'), while the plain
    lists still answer: then the files of the category the words name, then file names that start with the words."""
    q = words + (f' incategory:"{category}"' if category else '') + ' filetype:bitmap'
    try:
        r = _get(dict(action='query', generator='search', gsrsearch=q, gsrnamespace=6, gsrlimit=min(50, limit * 2),
                      uselang=lang, **IMG), tries=2)
        return _found(r, lang, words, limit, 'search')
    except Busy:
        pass
    if category: return _in_category(category, words, lang, limit)
    title = words.strip()[:1].upper() + words.strip()[1:]
    names = dict.fromkeys(['Category:' + title, 'Category:' + words.strip().title()])  # 'tel aviv' is 'Tel Aviv' there
    r = _get(dict(action='query', titles='|'.join(names), redirects=1))
    page = next((p for p in (r.get('query') or {}).get('pages') or [] if not p.get('missing')), {})
    if page.get('title'):
        res = _in_category(page['title'], words, lang, limit)
        if res['shown']: return res
    r = _get(dict(action='query', generator='allimages', gaifrom=title.replace(' ', '_'), gaito=title.replace(' ', '_') + '\uffff',
                  gailimit=50, uselang=lang, **IMG))
    res = _found(r, lang, words, limit, 'file names starting with the words')
    if not res['shown']:
        raise Busy('Wikimedia Commons search is busy right now, and no category or file name matched; '
                   'try again in a few minutes, give a Commons category (--category), or go on without pictures')
    return res


def fetch(folder, title, lang='he'):
    if not title.startswith('File:'): title = 'File:' + title
    r = _get(dict(action='query', titles=title, prop='imageinfo', iiprop='url|size|mime|extmetadata', iiurlwidth=1920, uselang=lang))
    pages = (r.get('query') or {}).get('pages') or []
    if not pages or pages[0].get('missing'): raise SystemExit(f'not found on Commons: {title}')
    m = _meta(pages[0], lang)
    if not m['free']: raise SystemExit(f'licence "{m["license"]}" does not allow use in the video')
    ext = os.path.splitext(urllib.parse.urlparse(m['url']).path)[1].lower() or '.jpg'
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'): ext = '.jpg'
    name = re.sub(r'[^\w\u0590-\u05ff\- ]+', '', os.path.splitext(title[5:])[0]).strip().replace(' ', '_')[:60] or 'archive'
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import project                                           # pictures go with the cards, inside ProfClip/
    dst_dir = project.pc(os.path.abspath(folder), project.CARDS, 'תמונות')
    dst = os.path.join(dst_dir, name + ext)
    req = urllib.request.Request(m['url'], headers={'User-Agent': UA})
    open(dst, 'wb').write(net.urlopen(req, timeout=120).read())
    json.dump(m, open(dst + '.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    rel = os.path.relpath(dst, folder).replace('\\', '/')
    return dict(saved=rel, credit=m['credit'], license=m['license'], page=m['page'],
                card_img=rel, insert_example={'file': rel, 'at': 'words the lecturer says there', 'seconds': 6})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', choices=['search', 'fetch'])
    ap.add_argument('args', nargs='+')
    ap.add_argument('--lang', default='he'); ap.add_argument('--category', default=''); ap.add_argument('--limit', type=int, default=12)
    a = ap.parse_args()
    try:
        if a.command == 'search': res = search(' '.join(a.args), a.lang, a.category, a.limit)
        else:
            if len(a.args) < 2: raise SystemExit('usage: archive fetch FOLDER "File:Name.jpg"')
            res = fetch(a.args[0], ' '.join(a.args[1:]), a.lang)
    except (Busy, RuntimeError) as ex:
        raise SystemExit(str(ex))
    except OSError as ex:
        raise SystemExit(f'Wikimedia Commons could not be reached ({ex}). The network may block it.')
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == '__main__': main()
