"""Transcribe offline with sherpa-onnx. Segment-level timestamps from pause splitting.
Two models: the Hebrew zipformer (the default: small, and many times faster than Whisper on a laptop) and Whisper medium
(what installs before 0.7.0 have). Install the default one: python asr.py --install
It comes from ../models/zipformer2-66m-he when a package has it there (then no download is needed), else from the internet."""
import sys, os, hashlib, urllib.request, wave
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import net

# zipformer2-66m-streaming-he by Yakov Kolani (thewh1teagle), trained on ivrit.ai recordings, CC-BY-4.0. One fixed revision.
URL = 'https://huggingface.co/ivrit-ai/zipformer2-66m-streaming-he/resolve/ee769a2a13b887f91572eec349458bfb0fe79e7a/sherpa-onnx/'
FILES = {'tokens.txt': 'e4ebb5e72a6aeef47437a55fa2308ebbedb7c51c557de7a89bf965c23ea9af4a',
         'decoder.int8.onnx': 'feb03e7c8aa761593a9284a6fa1e91259be3702de75f630062256c1a59c5a906',
         'joiner.int8.onnx': '1d2c6d8e6dabc5eb52de52e95718e9bdfbffbfe7ead3808fb5ffd74e83bd9cae',
         'encoder.int8.onnx': '6c6febcb74a09435315a1d872a6539f6e7fc2c333533f14c74edc0e85c49ffcd'}

BUNDLED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'models', 'zipformer2-66m-he')

def is_hebrew(d): return all(os.path.exists(os.path.join(d, f)) for f in FILES)
def is_whisper(d): return os.path.exists(os.path.join(d, 'medium-encoder.int8.onnx'))

def install(d):
    """The Hebrew model (about 75 MB): each file from the package, or downloaded when it is missing or damaged there. A file
    gets its name only after its checksum matches."""
    os.makedirs(d, exist_ok=True)
    for name, want in FILES.items():
        dst = os.path.join(d, name)
        if os.path.exists(dst): continue
        def take(source):
            h = hashlib.sha256()
            with source as r, open(dst + '.part', 'wb') as f:
                for block in iter(lambda: r.read(1 << 20), b''): f.write(block); h.update(block)
            if h.hexdigest() == want: os.replace(dst + '.part', dst); return True
            os.remove(dst + '.part'); return False
        near = os.path.join(BUNDLED, name)
        if os.path.exists(near) and take(open(near, 'rb')): continue
        if not take(net.urlopen(URL + name, timeout=60)): raise RuntimeError(f'{name}: the download came out damaged, run it again')

def load_wav(p):
    import numpy as np
    w = wave.open(p); a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768; return a, w.getframerate()

def segments(src, total, noise=-38, gap=.45, maxlen=27):
    import engine as e
    s = e.silences(src, noise=noise, dur=gap); prev = 0; out = []
    for a, b in s:
        if a - prev > .3: out.append([prev, a])
        prev = b if b else a
    if total - prev > .3: out.append([prev, total])
    res = []
    for a, b in out:
        while b - a > maxlen: res.append([a, a + maxlen]); a += maxlen
        res.append([a, b])
    return res

def threads(): return max(2, min(8, (os.cpu_count() or 4) - 1))

def hebrew_reader(d):
    import numpy as np, sherpa_onnx
    rec = sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=os.path.join(d, 'tokens.txt'), encoder=os.path.join(d, 'encoder.int8.onnx'),
        decoder=os.path.join(d, 'decoder.int8.onnx'), joiner=os.path.join(d, 'joiner.int8.onnx'),
        model_type='zipformer2', num_threads=threads())
    def read(sr, y):
        st = rec.create_stream(); st.accept_waveform(sr, y)
        st.accept_waveform(sr, np.zeros(int(1.5 * sr), np.float32)); st.input_finished()    # silence flushes the last words
        while rec.is_ready(st): rec.decode_stream(st)
        return rec.get_result(st)
    return read

def whisper_reader(d, prefix, lang):
    import sherpa_onnx
    rec = sherpa_onnx.OfflineRecognizer.from_whisper(
        encoder=f'{d}/{prefix}-encoder.int8.onnx', decoder=f'{d}/{prefix}-decoder.int8.onnx',
        tokens=f'{d}/{prefix}-tokens.txt', language=lang, task='transcribe', num_threads=threads())
    def read(sr, y):
        st = rec.create_stream()
        # the default (6 tokens a second) cuts Hebrew sentences short: Hebrew needs about 3-4 times that
        for k, v in (('max_tokens_per_second', '25'), ('max_context_tokens', '448')):
            try: st.set_option(k, v)
            except Exception: pass
        st.accept_waveform(sr, y); rec.decode_stream(st)
        return st.result.text
    return read

def transcribe(src, model_dir, prefix='small', lang='he', wav=None, progress=None):
    import tempfile, engine as e
    wav = wav or os.path.join(tempfile.gettempdir(), '_profclip_asr.wav')
    e.run([e.FF, '-v', 'error', '-y', '-i', src, '-ac', '1', '-ar', '16000', wav])
    y, sr = load_wav(wav); total = len(y) / sr
    read = hebrew_reader(model_dir) if is_hebrew(model_dir) else whisper_reader(model_dir, prefix, lang)
    cues = []
    for a, b in segments(src, total):
        if progress: progress(b / total)
        t = read(sr, y[int(a * sr):int(b * sr)]).strip()
        if t: cues.append((round(a, 2), round(b, 2), t))
    return cues

if __name__ == '__main__':
    import json
    if sys.argv[1:2] == ['--install']:
        import run
        install(run.HEBREW_MODEL); print('The transcription model is ready:', run.HEBREW_MODEL); sys.exit()
    c = transcribe(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else 'small')
    json.dump(c, open(sys.argv[4] if len(sys.argv) > 4 else 'cues.json', 'w'), ensure_ascii=False, indent=0)
    for x in c: print(x)
