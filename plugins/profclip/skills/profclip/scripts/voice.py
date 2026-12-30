"""One clean mono voice track from a two-mic studio recording (a lav and a boom on separate channels).

The studio records each mic on its own channel as a backup for the other. Under the hood the engine:
  1. works out which channel is the lav (closer mic: less room tone and rumble in the pauses),
  2. lines the boom up with the lav in time and polarity, and matches its level,
  3. uses the lav throughout, and only where the lav fails (drop-out, clipping, a hit or rustle on the clothes)
     crossfades to the boom for that moment,
so the result is one mono channel with no phase problems. Loudness is set later in the render chain.
A mono source, or two channels carrying the same signal, passes through unchanged (as mono).
Only numpy and ffmpeg are needed.
"""
import os, subprocess, wave, json
import numpy as np

FF = 'ffmpeg'
AN_SR = 16000            # analysis rate
OUT_SR = 48000
ALPHA = 2.5            # how hard the room-tone profile is subtracted
WIN = .1                 # decision window (s)


def _pcm(path, sr, ch, extra=None, filt=None):
    cmd = [FF, '-v', 'error', '-i', path, '-vn']
    if filt: cmd += ['-filter_complex', filt, '-map', '[o]']
    cmd += ['-ac', str(ch), '-ar', str(sr), '-f', 's16le', '-']
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode: raise RuntimeError(r.stderr.decode('utf-8', 'replace')[-800:])
    a = np.frombuffer(r.stdout, np.int16)
    return a.reshape(-1, ch) if ch > 1 else a


def channels(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=channels', '-of', 'csv=p=0', path],
                       capture_output=True, text=True)
    try: return int(r.stdout.strip().split()[0])
    except Exception: return 1


def _frames_db(x, n):
    x = x[:len(x) // n * n].astype(np.float32).reshape(-1, n) / 32768
    return 10 * np.log10((x ** 2).mean(1) + 1e-12)


def _band_db(x, n, lo, hi, sr):
    """per-frame energy (dB) in a band, via FFT of each frame"""
    fr = x[:len(x) // n * n].astype(np.float32).reshape(-1, n) / 32768
    S = np.abs(np.fft.rfft(fr * np.hanning(n), axis=1)) ** 2; f = np.fft.rfftfreq(n, 1 / sr)
    return 10 * np.log10(S[:, (f >= lo) & (f < hi)].sum(1) + 1e-12)


def _burst(x, n):
    """Windows in which this microphone bursts into noise (lost reception): far above its usual level both under the
    voice (20-80 Hz) and over most of it (6-8 kHz), all at once. A pop of the lips has only the first, an s the second."""
    low, high, voice = (_band_db(x, n, a, b, AN_SR) for a, b in ((20, 80), (6000, 7900), (300, 3400)))
    on = voice > np.percentile(voice, 40)
    if on.sum() < 5: return np.zeros(len(low), bool)
    top = lambda v, by: v > np.percentile(v[on], 50) + by
    return top(low, 15) & (top(high, 12) | (high > voice - 14) & top(high, 3))


def _times(windows):
    """[seconds] at which each group of windows starts."""
    i = np.nonzero(windows)[0]
    return [round(float(k) * WIN, 1) for j, k in enumerate(i) if not j or k - i[j - 1] > 5]


def analyse(path, log=print):
    st = _pcm(path, AN_SR, 2).astype(np.float32)
    L, R = st[:, 0], st[:, 1]
    n = int(AN_SR * WIN)
    dbL, dbR = _frames_db(L, n), _frames_db(R, n)
    if np.corrcoef(L[:AN_SR * 600], R[:AN_SR * 600])[0, 1] > .98:
        return dict(mode='same', noise=_times(_burst(L, n)))                                         # really one signal: nothing to choose
    loud = np.maximum(dbL, dbR)
    speech = loud > np.percentile(loud, 40) + 6
    quiet = loud < np.percentile(loud, 15)
    def profile(x):
        lf = np.median(_band_db(x, n, 20, 80, AN_SR)[quiet])             # rumble / room tone lows in the pauses
        vo = np.median(_band_db(x, n, 300, 3400, AN_SR)[speech])         # voice band while talking
        return dict(rumble_vs_voice=float(lf - vo))
    pL, pR = profile(L), profile(R)
    # the boom hears far more room lows than the lav, relative to the voice. Too close to call -> studio default ch1.
    gap = pL['rumble_vs_voice'] - pR['rumble_vs_voice']
    lav = 1 if gap > 2 else 0 if gap < -2 else 0
    sure = abs(gap) > 2
    # level offset lav-boom in the voice band, while talking (rumble would bias a broadband measure)
    vb = [_band_db(c, n, 300, 3400, AN_SR) for c in (L, R)]
    d = vb[lav] - vb[1 - lav]
    off = float(np.median(d[speech]))
    # where the lav fails: drop-out (far below its usual level against the boom), a hit/rustle (far above), clipping
    peaks = np.abs(st[:len(st) // n * n, lav]).reshape(-1, n).max(1)
    # A difference alone does not tell which of the two failed. A wireless mic that loses reception bursts into noise at
    # every pitch, below the voice too, where speech has next to nothing: that microphone is the one at fault.
    noisy = [_burst(c, n) for c in (st[:, lav], st[:, 1 - lav])]
    wide = lambda v, k: np.convolve(v.astype(float), np.ones(2 * k + 1), 'same') > .5
    other = wide(noisy[1], 3)                                             # bursts come in groups: not trusted around them
    bad = speech & ((d < off - 9) | (d > off + 9)) | (peaks > 32000) | noisy[0]
    bad = wide(bad, 1) & ~other                                           # widened by one window each side
    left = noisy[0] & other                                               # both fail: nothing clean to take
    return dict(mode='two', lav=lav, sure=sure, gap_db=float(gap), offset_db=off, bad=bad.tolist(), profile=[pL, pR], noise=_times(left),
                bad_seconds=float(bad.sum() * WIN))


def align(path, lav, t0=None):
    """boom delay (samples at OUT_SR, + = boom later) and polarity against the lav, from a talking stretch."""
    t0 = t0 or 120.0
    r = subprocess.run([FF, '-v', 'error', '-ss', str(t0), '-t', '30', '-i', path, '-vn', '-ac', '2', '-ar', str(OUT_SR),
                        '-f', 's16le', '-'], capture_output=True)
    st = np.frombuffer(r.stdout, np.int16).reshape(-1, 2).astype(np.float32)
    if len(st) < OUT_SR: return 0, 1
    a, b = st[:, lav], st[:, 1 - lav]
    N = 1 << int(np.ceil(np.log2(len(a) * 2)))
    c = np.fft.irfft(np.fft.rfft(b, N) * np.conj(np.fft.rfft(a, N)), N)
    m = int(OUT_SR * .03)
    cand = np.r_[c[:m], c[-m:]]; lags = np.r_[np.arange(m), np.arange(-m, 0)]
    k = int(np.argmax(np.abs(cand)))
    return int(lags[k]), (1 if cand[k] >= 0 else -1)


def build(path, out_wav, log=print):
    """Write the mono voice track (48 kHz, 16 bit) and return a short report."""
    ch = channels(path)
    if ch < 2:
        _write(out_wav, denoise(_pcm(path, OUT_SR, 1), log=log))
        return dict(mode='mono', noise=_times(_burst(_pcm(path, AN_SR, 1).astype(np.float32), int(AN_SR * WIN))))
    an = analyse(path, log)
    if an['mode'] == 'same':
        _write(out_wav, denoise(_pcm(path, OUT_SR, 1, filt='[0:a]pan=mono|c0=c0[o]'), log=log)); return dict(mode='same', noise=an['noise'])
    lav = an['lav']; lag, pol = align(path, lav)
    gain = 10 ** (an['offset_db'] / 20) * pol
    # lav as is; boom: rumble cut, time-aligned to the lav, polarity and level matched
    bs = f'c{1 - lav}'; ls = f'c{lav}'
    if lag >= 0: shift = f'atrim=start_sample={lag},asetpts=N/SR/TB'
    else: shift = f'adelay={-lag}S'
    filt = (f'[0:a]aresample={OUT_SR},asplit[x][y];[x]pan=mono|c0={ls}[l];'
            f'[y]pan=mono|c0={bs},highpass=f=110:poles=2,{shift},volume={gain:.4f}[b];[l][b]amerge=inputs=2,'
            f'pan=stereo|c0=c0|c1=c1[o]')
    st = _pcm(path, OUT_SR, 2, filt=filt)                     # int16; mixed in 10 s pieces to keep memory low
    n = len(st); step = int(OUT_SR * WIN); k = int(OUT_SR * .04)
    bad = np.array(an['bad'], bool)
    cw = np.ones(len(bad) + 2, np.float32); cw[1:-1][bad] = 0     # lav weight per window
    out = np.empty(n, np.int16); C = OUT_SR * 10
    for a in range(0, n, C):
        b = min(n, a + C); lo = max(0, a - k); hi = min(n, b + k)
        idx = np.arange(lo, hi) // step
        w = cw[np.clip(idx + 1, 0, len(cw) - 1)]
        if bad.any(): w = np.convolve(w, np.ones(k, np.float32) / k, 'same')   # 40 ms crossfades
        w = w[a - lo:a - lo + (b - a)]
        x = st[a:b].astype(np.float32)
        out[a:b] = np.clip(x[:, 0] * w + x[:, 1] * (1 - w), -32768, 32767).astype(np.int16)
    _write(out_wav, denoise(out, log=log))
    names = ['ch1', 'ch2']
    rep = dict(mode='two', lav=names[lav], lav_detected=an['sure'], lav_margin_db=round(an['gap_db'], 1), boom=names[1 - lav], boom_delay_ms=round(lag / OUT_SR * 1000, 2),
               boom_polarity=pol, level_offset_db=round(an['offset_db'], 1), boom_used_seconds=round(an['bad_seconds'], 1),
               profile=an['profile'], noise=an['noise'])
    log(f"voice: lav = {rep['lav']}{'' if an['sure'] else ' (not clear: studio default)'}, boom used for {rep['boom_used_seconds']} s, boom shift {rep['boom_delay_ms']} ms, "
        f"polarity {'same' if pol > 0 else 'inverted'}")
    return rep


def denoise(x, sr=OUT_SR, max_cut_db=14.0, log=print):
    """Remove steady room tone (air conditioning rumble, hum, hiss) with a noise profile learned from the pauses.
    Wiener-style gain per frequency, never below -max_cut_db, smoothed over time and frequency so the voice keeps its
    air and there is no 'underwater' sound. int16 mono in, int16 mono out; processed in pieces to keep memory low."""
    n, hop = 2048, 512
    w = np.sqrt(np.hanning(n + 1)[:n]).astype(np.float32)          # sqrt-hann analysis + synthesis
    wsum = (w ** 2).reshape(n // hop, hop).sum(0)[0]                 # constant overlap-add gain at 75 % overlap
    xf = np.r_[np.zeros(n, np.float32), x.astype(np.float32) / 32768, np.zeros(2 * n, np.float32)]
    # noise profile: median spectrum of the quietest 10 % of frames (sampled across the whole file)
    idx = np.arange(0, len(xf) - n, hop * 8)
    fr = np.stack([xf[i:i + n] for i in idx]) * w
    e = (fr ** 2).mean(1); q = fr[(e <= np.percentile(e[e > 0], 10)) & (e > 0)]
    N = np.mean(np.abs(np.fft.rfft(q, axis=1)) ** 2, axis=0) + 1e-12
    gmin = np.float32(10 ** (-max_cut_db / 20))
    out = np.zeros_like(xf)
    nfr = (len(xf) - n) // hop + 1; B = 4096                            # frames per piece
    Pprev = None
    for f0 in range(0, nfr, B):
        f1 = min(nfr, f0 + B)
        st = np.arange(f0, f1) * hop
        F = np.fft.rfft(np.stack([xf[i:i + n] for i in st]) * w, axis=1)
        P = np.abs(F) ** 2
        for t in range(len(P)):                                       # slow release: no musical noise
            if Pprev is not None: P[t] = np.maximum(P[t], .6 * Pprev)
            Pprev = P[t]
        G = np.clip(1 - ALPHA * N / np.maximum(P, 1e-12), gmin, 1).astype(np.float32)
        k = np.ones(5, np.float32) / 5                                # smooth across frequency
        G = (np.cumsum(np.pad(G, ((0, 0), (2, 2)), mode='edge'), 1)[:, 4:] - np.cumsum(np.pad(G, ((0, 0), (2, 2)), mode='edge'), 1)[:, :-4]) / 4
        G = np.clip(G, gmin, 1)
        y = np.fft.irfft(F * G, n, axis=1).astype(np.float32) * w / wsum
        for j, i in enumerate(st): out[i:i + n] += y[j]
    log(f'room tone: up to {max_cut_db:.0f} dB removed (profile from the pauses)')
    return np.clip(out[n:n + len(x)] * 32768, -32768, 32767).astype(np.int16)


def _write(path, a):
    with wave.open(path, 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(OUT_SR); f.writeframes(np.ascontiguousarray(a).tobytes())
