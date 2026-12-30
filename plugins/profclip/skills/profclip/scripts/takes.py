"""Take selection from a segment-level transcript: false starts, restart chatter and repeated sentences (the LAST take stays).
Only a clear false start is removed by itself; everything else is a proposal the lecturer approves (see select_cuts)."""
import re, difflib
import numpy as np

RESTART = ['עוד פעם', 'נתחיל מחדש', 'מההתחלה', 'סליחה', 'שנייה', 'רגע', 'לא טוב', 'שוב', 'טעיתי', 'בואו נתחיל', 'נתחיל עוד',
           'מצגת ראשונה', 'let me start', 'start again', 'sorry', 'one more time', 'take two', 'again']
CHATTER = ['אוקיי', 'אוקי', 'המשפט האחרון', 'משפט אחרון', 'עוד הפעם', 'עוד טייק', 'טייק', 'קאט', 'מאיפה', 'הייתי רוצה', 'אפשר שוב',
           'תתחיל', 'תתחילי', 'מוכן', 'מוכנה', 'מצלמה', 'ok', 'okay', 'cut', 'take']
FILLERS_ONLY = re.compile(r'^[\W\d]*(אה+|אמ+|הממ+|um+|uh+)?[\W]*$', re.I)

def norm(t):
    t = re.sub(r'[‎‏‪-‮"\'“”.,!?:;\-–—()]', ' ', t)
    return re.sub(r'\s+', ' ', t).strip().lower()

def words(t): return norm(t).split()

def sim(a, b):
    a, b = norm(a), norm(b)
    if not a or not b: return 0
    return difflib.SequenceMatcher(None, a, b).ratio()

STRONG = ['עוד פעם', 'נתחיל מחדש', 'מההתחלה', 'לא טוב', 'טעיתי', 'נתחיל עוד', 'מצגת ראשונה', 'start again', 'one more time', 'take two', 'let me start']
WEAK = ['סליחה', 'sorry']      # only when the cue is nothing but the apology

def stems(t): return [w[:4] for w in words(t) if len(w) >= 4]

def contain(i_text, j_text):
    a, b = set(stems(i_text)), stems(j_text)
    return sum(x in a for x in b) / len(b) if len(b) >= 4 and len(a) >= 4 else 0

def is_restart(t):
    w = ' ' + ' '.join(words(t)) + ' '
    if len(words(t)) > 9: return False
    if any(' ' + r + ' ' in w for r in STRONG): return True
    return len(words(t)) <= 3 and any(' ' + r + ' ' in w for r in WEAK)

# ---------- audio-accurate cut points ----------
# Cue times come from pause-splitting at -38dB/0.45s, so a cue edge can sit a few tens of ms inside a word, and a
# tail retake was located by word count. Either way a sliver of the abandoned take ("א" of "אז") survived next to
# the clean take and was heard as a stutter at the start of the sentence. Fix: find the repeat acoustically and put
# every cut edge inside a real gap, measured on a 10 ms loudness envelope.
HOP = .01

class Audio:
    def __init__(self, y, sr):
        self.y, self.sr = y.astype(np.float32), sr
        h = int(sr * HOP); n = len(self.y) // h
        fr = self.y[:n * h].reshape(n, h)
        self.db = 20 * np.log10(np.sqrt((fr ** 2).mean(1)) + 1e-9)
        lo, hi = np.percentile(self.db, 10), np.percentile(self.db, 90)
        self.thr = lo + .35 * (hi - lo)                     # noise floor ~-60, speech ~-30 -> about -49 dB
        self._gaps = self._find_gaps()

    def _find_gaps(self, min_len=.06):
        q = self.db < self.thr; g = []; i = 0; n = len(q)
        while i < n:
            if q[i]:
                j = i
                while j < n and q[j]: j += 1
                if (j - i) * HOP >= min_len: g.append((i * HOP, j * HOP))
                i = j
            else: i += 1
        return g

    def gap_at(self, t):
        for a, b in self._gaps:
            if a <= t <= b: return (a, b)
        return None

    def gap_before(self, t, look):
        c = [g for g in self._gaps if t - look <= g[1] <= t]
        return c[-1] if c else None

    def gap_after(self, t, look):
        c = [g for g in self._gaps if t <= g[0] <= t + look]
        return c[0] if c else None

    def loud(self, t0, t1):
        a, b = int(t0 / HOP), max(int(t0 / HOP) + 1, int(t1 / HOP))
        return float(self.db[a:b].max()) if b <= len(self.db) else -99.0

    # log-mel frames (25 ms window, 10 ms hop), mean-normalised, unit length -> cosine similarity by dot product
    _fb = None
    def feats(self, t0, t1):
        sr = self.sr; s = self.y[int(t0 * sr):int(t1 * sr)]; win, hop, nfft = int(.025 * sr), int(HOP * sr), 512
        n = 1 + (len(s) - win) // hop
        if n < 5: return None
        if Audio._fb is None or Audio._fb.shape[1] != nfft // 2 + 1: Audio._fb = _melfb(40, nfft, sr)
        fr = np.lib.stride_tricks.as_strided(s, (n, win), (s.strides[0] * hop, s.strides[0])) * np.hanning(win)
        m = np.log(np.abs(np.fft.rfft(fr, nfft)) ** 2 @ Audio._fb.T + 1e-8)
        m -= m.mean(0); m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-8
        return m

def _melfb(n, nfft, sr):
    m = lambda f: 2595 * np.log10(1 + f / 700); im = lambda v: 700 * (10 ** (v / 2595) - 1)
    pts = im(np.linspace(m(60), m(min(7600, sr / 2 - 100)), n + 2)); bins = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((n, nfft // 2 + 1))
    for k in range(1, n + 1):
        a, b, c = bins[k - 1], bins[k], bins[k + 1]
        fb[k - 1, a:b] = (np.arange(a, b) - a) / max(b - a, 1); fb[k - 1, b:c] = (c - np.arange(b, c)) / max(c - b, 1)
    return fb

def _subseq_dtw(Q, R, anchor=None):
    """Best match of query Q inside R (anchor=k: must start in R's first k frames). Steps allow 0.5x-2x speed.
    Returns (cost per query frame, start, end, median end cost) in R frames."""
    C = 1 - Q @ R.T; r = C.shape[1]; D = C[0].copy(); S = np.arange(r); idx = np.arange(r)
    inf = np.inf
    if anchor is not None: D[anchor:] = inf
    for i in range(1, C.shape[0]):
        st = np.stack([D, np.r_[inf, D[:-1]], np.r_[inf, inf, D[:-2]]])
        ss = np.stack([S, np.r_[0, S[:-1]], np.r_[0, 0, S[:-2]]])
        k = st.argmin(0); D = C[i] + st[k, idx]; S = ss[k, idx]
    D = D / C.shape[0]; j = int(D.argmin())
    return float(D[j]), int(S[j]), j, float(np.median(D))

def onset(audio, t, look=.6):
    """first loud frame at/after t (speech onset of a cue)."""
    a = int(t / HOP); b = min(len(audio.db), int((t + look) / HOP))
    for i in range(a, b):
        if audio.db[i] >= audio.thr: return i * HOP
    return t

def find_repeat(audio, span, retake_start, qlen=1.3):
    """Where inside span=(a,b) the opening words of the retake (starting at retake_start) were already said.
    Returns (time, kind) with kind 'gap' (speech resumes after a pause), 'dip' (words run together) or 'dtw'; or None."""
    q0 = onset(audio, retake_start); Q = audio.feats(q0, q0 + qlen); R = audio.feats(span[0], span[1])
    if Q is None or R is None or len(R) < len(Q) // 2 + 5: return None
    cost, s, e, med = _subseq_dtw(Q, R)
    if cost > .36 or cost > .75 * med: return None            # no clear acoustic repeat: keep the text estimate
    rep = span[0] + s * HOP
    # DTW's first frame is loose by ~0.1-0.2 s, so pin the match to start at each point on a 20 ms grid around it
    # and keep the best. Then: a pause right there -> 'gap'; words run together ("בעיר אז") -> cut at the quietest
    # frame of the join ('dip').
    best = None
    for t in np.arange(max(span[0], rep - .35), min(span[1] - .2, rep + .35), .02):
        R2 = audio.feats(t - .02, t + qlen * 2)
        if R2 is None or len(R2) < len(Q) // 2 + 5: continue
        c2 = _subseq_dtw(Q, R2, anchor=6)[0]
        if best is None or c2 < best[0] - 1e-3: best = (c2, float(t))
    if not best or best[0] > cost + .06: return rep, 'dtw'
    t = best[1]
    g = audio.gap_at(t) or next((g for g in audio._gaps if abs(g[1] - t) <= .06), None)
    if g: return g[1], 'gap'
    i0, i1 = int((t - .04) / HOP), int((t + .04) / HOP) + 1
    return (i0 + int(np.argmin(audio.db[i0:i1]))) * HOP, 'dip'

PAD = .22   # silence kept on each side of a join, so two pads make a natural ~0.4 s breath

def snap_cut(audio, c0, c1, prev_end=None, next_start=None, exact_start=False):
    """Move a cut so both edges fall inside real gaps: nothing of the removed take is left at either side.
    exact_start: c0 is a measured word join with no pause before it - keep it as is."""
    # cut start: the removed speech begins at/after c0 -> use the gap that precedes it
    g = None if exact_start else (audio.gap_at(c0) or audio.gap_before(c0 + .03, .6) or audio.gap_after(c0, .3))
    if g:
        if prev_end is not None and g[1] < prev_end: g = None   # never reach back into kept speech
    if g: c0 = g[0] + min(PAD, (g[1] - g[0]) / 2)
    # cut end: the removed speech ends at/before c1 -> use the gap that follows it
    g = audio.gap_at(c1) or audio.gap_after(c1 - .03, .6) or audio.gap_before(c1, .3)
    if g:
        if next_start is not None and g[0] > next_start: g = None
    if g: c1 = g[1] - min(PAD, (g[1] - g[0]) / 2)
    return c0, c1

# talk with the crew about the take itself, not about the subject
CREW = set(words(' '.join(RESTART + CHATTER + ['אז', 'או', 'טוב', 'בסדר', 'אני', 'אתחיל', 'נעשה', 'את', 'זה', 'כן', 'לא', 'ו', 'אה', 'אהה', 'אממ'])))

def is_crew(t):
    """Nothing but a call to start over ("רגע, עוד פעם"). A sentence of the lecture may hold the same words
    ("מודדים עוד פעם את הטמפרטורה"), and that one is content."""
    w = ' ' + ' '.join(words(t)) + ' '; ws = words(t)
    asked = any(' ' + r + ' ' in w for r in STRONG + WEAK if r != 'לא טוב')     # "לא טוב" alone may be the answer itself
    strong = any(' ' + r + ' ' in w for r in STRONG)
    other = [x for x in ws if x not in CREW]                # "סליחה, זה מהר מדי. נעשה מההתחלה": a short word about the take
    return asked and (not other or (strong and len(other) <= 3 and len(ws) <= 12))

def cut_id(t0): return f'{int(t0 // 60)}:{t0 % 60:04.1f}'

def select_cuts(cues, pauses=None, log=None, audio=None):
    """cues: [(start,end,text)]. What may be removed from the source, in order:
    [dict(id, start, end, why, sure, said, again)].
    sure: the lecturer stopped, asked to start over and said the same thing again. Only this is cut without asking.
    Everything else that looks like a repeat is a proposal for the lecturer: in a lecture, sentences that sound alike are
    often the content itself ("אם המספר זוגי, מחלקים" / "אם המספר אי-זוגי, לא מחלקים"), and no wording tells them apart.
    audio: optional Audio (mono samples) -> repeats found acoustically and every edge snapped into a real gap."""
    n = len(cues)
    dropped = [False] * n
    why, sure, again, part = [''] * n, [False] * n, [None] * n, [None] * n      # part: which removal the cue belongs to
    crew = [is_crew(c[2]) for c in cues]
    def drop(i, j, reason, certain, to=None):
        for q in range(i, j):
            if sure[q]: continue                                 # already certain on its own
            dropped[q] = True; why[q] = reason; sure[q] = certain; again[q] = to; part[q] = (reason, certain)
    def alike(i, j):
        """Cue j opens with the words of cue i."""
        wi, wj = words(cues[i][2])[:6], words(cues[j][2])
        return len(wi) >= 3 and sim(' '.join(wi), ' '.join(wj[:len(wi)])) >= .85
    # 1) a call to start over: the call itself and the run of short cues just before it
    for k, (a, b, t) in enumerate(cues):
        if is_restart(t):
            j = k
            while j - 1 >= 0 and (dropped[j - 1] or ((cues[j - 1][1] - cues[j - 1][0]) < 6 and len(words(cues[j - 1][2])) <= 9
                                                       and cues[j][0] - cues[j - 1][1] < 3)):
                j -= 1
            # certain only from the cue that is said again right after the call
            nxt = [q for q in range(k + 1, min(n, k + 4)) if not is_restart(cues[q][2])]
            first = next((q for q in range(j, k) if not crew[q] and any(alike(q, x) for x in nxt)), None)
            if crew[k] and first is None and nxt:                # "from the beginning": the take that was started over may
                back = [q for q in range(k) if cues[k][0] - cues[q][0] <= 150 and not crew[q]]   # be longer than a few
                first = next((q for q in back if alike(q, nxt[0])), None)                     # short cues: its opening
                if first is not None: j = min(j, first)                                       # sentence is said again
            if not crew[k] and first is None: continue           # the words of a lecture sentence, nothing said again
            if crew[k] and first is not None:
                to = next(x for x in nxt if alike(first, x))
                if first > j: drop(j, first, 'before a restart: ' + t[:30], False)
                drop(first, k + 1, 'restart: ' + t[:30], True, to)
            else: drop(j, k + 1, 'restart: ' + t[:30], False)
    # junk right after a restart cluster (very short stray word)
    for k in range(1, n):
        if not dropped[k] and dropped[k - 1] and len(words(cues[k][2])) <= 2 and cues[k][1] - cues[k][0] < 1.5:
            drop(k, k + 1, 'stray after restart', False)
    # 2) repeated sentence: a later cue (within 4) starts like an earlier one -> maybe an earlier take (last take wins)
    for i in range(n):
        if dropped[i]: continue
        wi = words(cues[i][2])
        if len(wi) < 3: continue
        for j in range(i + 1, min(n, i + 5)):
            if dropped[j]: continue
            wj = words(cues[j][2])
            if len(wj) < 3: continue
            head = sim(' '.join(wi[:5]), ' '.join(wj[:5]))
            if (head >= .62 or (head >= .5 and contain(cues[i][2], cues[j][2]) >= .4)) and cues[j][0] - cues[i][1] < 12:
                drop(i, j, f'retake of cue {j}', False, j)
                break
    # 2b) a passage said again later, with talk about the take in between (the director asks for the last sentence
    # again, the lecturer starts it over). Compare two-cue windows over the last two minutes, ignore how the
    # transcript split them. Everything from the first take up to the final take (last take wins).
    def win(k):
        w = words(cues[k][2]) + (words(cues[k + 1][2]) if k + 1 < n else [])
        return w
    def chatter(i, j):
        t = ' ' + ' '.join(' '.join(words(cues[q][2])) for q in range(i, j)) + ' '
        return any(' ' + c + ' ' in t for c in CHATTER) or any(is_restart(cues[q][2]) for q in range(i, j))
    for j in range(n - 1, -1, -1):                              # latest take first: it reaches back over every earlier try
        if dropped[j]: continue
        wj = win(j)
        if len(wj) < 8: continue
        best = None
        for i in range(j - 1, -1, -1):
            if cues[j][0] - cues[i][0] > 120: break
            if dropped[i] or j - i < 2: continue
            wi = win(i)
            if len(wi) < 6: continue
            sm = difflib.SequenceMatcher(None, wi, wj)
            match = sum(b.size for b in sm.get_matching_blocks())
            r = 2 * match / (len(wi) + len(wj))
            if match >= 6 and (r >= .7 or (r >= .5 and (chatter(i, j) or cues[j][0] - cues[i][0] < 25))):
                if best is None or r > best[1]: best = (i, r)
        if best:
            i = best[0]
            while i - 1 >= 0 and not dropped[i - 1] and len(words(cues[i - 1][2])) <= 3 and \
                    sim(cues[i - 1][2], ' '.join(wj[:4])) >= .45:           # "אז נסכם" said before the first take too
                i -= 1
            drop(i, j, f'passage said again at cue {j}', False, j)
    # 3) tail repeat inside one long cue: cue j (whole) ~ the tail of cue i  -> maybe trim the tail of i
    trims = []; exact = set()
    for i in range(n - 1):
        if dropped[i]: continue
        wi = words(cues[i][2])
        for j in range(i + 1, min(n, i + 3)):
            if dropped[j]: continue
            wj = words(cues[j][2])
            if len(wj) < 4 or len(wi) < len(wj) + 4: continue
            tail = ' '.join(wi[-len(wj):])
            if sim(tail, ' '.join(wj)) >= .66 or contain(' '.join(wi[-len(wj) - 3:]), ' '.join(wj)) >= .8:
                frac = (len(wi) - len(wj)) / len(wi)
                t0 = cues[i][0] + frac * (cues[i][1] - cues[i][0])
                rep = find_repeat(audio, (cues[i][0], cues[i][1] + .3), cues[j][0]) if audio is not None else None
                if rep is not None and abs(rep[0] - t0) < 6:
                    t0 = rep[0]                                  # where the repeated words really start
                    if rep[1] == 'dip': exact.add(round(t0, 3))
                elif pauses:  # snap to nearest real pause within 1.2s so we never cut mid-word
                    best = min(pauses, key=lambda p: abs(p[0] - t0))
                    if abs(best[0] - t0) < 1.2: t0 = best[0]
                trims.append(dict(start=t0, end=cues[i][1], why=f'tail retake of cue {j}', sure=False, said=tail, again=cues[j][2], cues=(i + 1, i + 1)))
                break
    cuts = []
    for k in range(n):                                           # neighbours of one removal: one cut
        if not dropped[k]: continue
        c = cuts[-1] if cuts else None
        if c and c['cues'][1] == k and part[k - 1] == part[k]:
            c['end'] = cues[k][1]; c['said'] += ' ' + cues[k][2]; c['cues'] = (c['cues'][0], k + 1); continue
        cuts.append(dict(start=cues[k][0], end=cues[k][1], why=why[k], sure=sure[k], said=cues[k][2],
                         again=cues[again[k]][2] if again[k] is not None else '', cues=(k, k + 1)))
    cuts = sorted(cuts + trims, key=lambda c: c['start'])
    out = []
    for c in cuts:
        i, j = c.pop('cues'); c['id'] = cut_id(c['start'])      # from the transcript: the same in every run
        if audio is not None:                                    # every edge inside a real gap, never into a sentence beside it
            s0, s1 = snap_cut(audio, c['start'], c['end'], cues[i - 1][1] if i else None, cues[j][0] if j < n else None,
                              exact_start=round(c['start'], 3) in exact)
            if s1 - s0 <= .1: continue
            c['start'], c['end'] = round(s0, 3), round(s1, 3)
        while any(x['id'] == c['id'] for x in out): c['id'] += '+'
        out.append(c)
    return out

def applies(cut, approved=(), kept=()):
    """Is this cut made? A certain one unless the lecturer undid it, a proposal only when the lecturer approved it."""
    return cut['id'] not in (kept or []) and (cut['sure'] or cut['id'] in (approved or []))

def join_cuts(cuts, cues):
    """Cuts [(start, end, why)] with nothing but silence between them become one. A sentence that stays between two cuts
    stays in the film, however short it is."""
    out = []
    for a, b, w in sorted(cuts):
        if out and a - out[-1][1] < 3.0 and not any(min(y, a) - max(x, out[-1][1]) > .3 for x, y, _ in cues):
            p = out[-1]; out[-1] = (p[0], max(p[1], b), p[2] if w in p[2] else p[2] + ' + ' + w)
        else: out.append((a, b, w))
    return out

def subtract(keep, cuts):
    res = []
    for a, b in keep:
        segs = [(a, b)]
        for c0, c1, _ in cuts:
            nxt = []
            for x, y in segs:
                if c1 <= x or c0 >= y: nxt.append((x, y)); continue
                if c0 > x: nxt.append((x, c0))
                if c1 < y: nxt.append((c1, y))
            segs = nxt
        res += [[round(x, 3), round(y, 3)] for x, y in segs if y - x > .25]
    return res
