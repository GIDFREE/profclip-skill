"""Align slides to speech: monotonic assignment of transcript cues to slides by shared content words."""
import re, math, os
from collections import Counter
STOP = set('של את על עם הוא היא הם הן זה זאת אבל כי אם גם או לא כל יש אין היה היו הזה הזאת אשר כמו מה אז אני אנחנו שלנו שלי כאן שם עוד רק מאוד'.split())
PRE = 'והבכלמש'

def stem(w):
    w = re.sub(r'[^א-תA-Za-z0-9]', '', w).lower()
    while len(w) > 4 and w[0] in PRE: w = w[1:]
    return w[:4] if len(w) >= 4 and w not in STOP else None

def stems(text): return [s for s in (stem(w) for w in text.split()) if s]

def slide_texts(pptx):
    from pptx import Presentation
    out = []
    for s in Presentation(pptx).slides:
        t = ' '.join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame)
        if s.has_notes_slide: t += ' ' + s.notes_slide.notes_text_frame.text
        out.append(t)
    return out

def pdf_texts(pdf):
    import fitz
    return [page.get_text() for page in fitz.open(pdf)]

def deck_texts(path):
    return pdf_texts(path) if path.lower().endswith('.pdf') else slide_texts(path)

def assign(cues, texts, switch=.35, skip=.06, first_slide_free=True):
    """Return [(slide_index, start_time)] using Viterbi over cues; slides never go backwards."""
    S = [Counter(stems(t)) for t in texts]
    df = Counter(); [df.update(set(c)) for c in S]
    n = len(S); idf = {k: math.log(1 + n / v) for k, v in df.items()}
    def score(cue, k):
        cs = stems(cue)
        if len(cs) < 3: return 0.0
        tot = sum(idf.get(c, 1) for c in cs)
        hit = sum(idf[c] for c in cs if c in S[k])
        return hit / tot if tot else 0.0
    C = len(cues)
    if not C: return [(0, 0.0)]
    sc = [[score(c[2], k) for k in range(n)] for c in cues]
    best = [[-1e9] * n for _ in range(C)]; back = [[0] * n for _ in range(C)]
    for k in range(n): best[0][k] = sc[0][k] - (0 if k == 0 else switch + skip * k)
    for i in range(1, C):
        for k in range(n):
            stay = best[i - 1][k]
            mv, arg = max(((best[i - 1][j] - switch - skip * (k - j - 1), j) for j in range(k)), default=(-1e9, 0))
            if stay >= mv: best[i][k] = stay + sc[i][k]; back[i][k] = k
            else: best[i][k] = mv + sc[i][k]; back[i][k] = arg
    k = max(range(n), key=lambda x: best[-1][x]); path = [0] * C
    for i in range(C - 1, -1, -1):
        path[i] = k; k = back[i][k]
    out, prev = [], None
    for i, k in enumerate(path):
        if k != prev: out.append((k, cues[i][0])); prev = k
    return out


def ocr_texts(pngs, lang='he'):
    """Read the text inside slide pictures with the OCR built into Windows (no extra program). Slides that are one
    big image (a screenshot, an exported diagram) carry no text for the deck reader; this gives the aligner words.
    Returns a list of strings, '' where nothing could be read; None when Windows OCR is unavailable."""
    try:
        import asyncio
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage import StorageFile, FileAccessMode
    except Exception:
        return None
    eng = OcrEngine.try_create_from_language(Language(lang)) or OcrEngine.try_create_from_user_profile_languages()
    if eng is None: return None
    async def one(p):
        f = await StorageFile.get_file_from_path_async(os.path.abspath(p))
        s = await f.open_async(FileAccessMode.READ)
        bmp = await (await BitmapDecoder.create_async(s)).get_software_bitmap_async()
        return (await eng.recognize_async(bmp)).text
    out = []
    for p in pngs:
        try: out.append(asyncio.run(one(p)) or '')
        except Exception: out.append('')
    return out


def readable(text): return len(stems(text)) >= 3
