#!/usr/bin/env python3
"""One command: transcribe -> edit -> render. Usage: python run.py VIDEO [--pptx deck.pptx] [--title T] [--lecturer L] ...
The same pipeline runs behind the app (app.py)."""
import argparse, json, os, sys, glob, shutil, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine, match

MODELS = os.environ.get('PROFCLIP_MODELS_DIR') or os.path.join(os.path.expanduser('~'), 'profclip-models')
HEBREW_MODEL = os.path.join(MODELS, 'zipformer2-66m-he')
WHISPER_MODEL = os.path.join(MODELS, 'sherpa-onnx-whisper-medium')       # installs before 0.7.0: works, but very slow
MODEL = os.environ.get('PROFCLIP_MODEL') or HEBREW_MODEL


def ready_model(model=MODEL, say=lambda *a: None):
    """The model folder to use. The Hebrew model is downloaded when it is missing; without internet an older install's
    Whisper still works."""
    import asr
    if asr.is_hebrew(model) or asr.is_whisper(model): return model
    if model != HEBREW_MODEL: raise RuntimeError(f'No transcription model in {model}.')
    try:
        say('transcript', 0.0, 'installing the Hebrew transcription model (about 75 MB, one time)')
        asr.install(model); return model
    except Exception as ex:
        if asr.is_whisper(WHISPER_MODEL):
            say('transcript', 0.0, f'the Hebrew model could not be downloaded ({ex}): using the older, much slower one')
            return WHISPER_MODEL
        raise RuntimeError(f'The transcription model could not be downloaded: {ex}. Check the internet connection and run again.')
OLD = ['card*_*.png', 'intro_*.png', 'intro_*.mp4', 'outro_*.png', 'outro_*.mp4', 'main_*.mp4', 'list_*.txt', 'cap_*.ass',
       'intro.wav', 'outro.wav', 'shot*.mp4', 'slide*_*.png', 'blueprint_*.png']


def _say(stage, frac, msg): print(f'[{stage}] {msg}' if msg else f'[{stage}] {frac:.0%}', flush=True)


def tidy(out):
    """profclip_out keeps only the transcript (reused) and one folder per render."""
    for pat in OLD:
        for f in glob.glob(os.path.join(out, pat)): os.remove(f)              # leftovers of older engine versions
    for d in ['slides', '_work', 'work']: shutil.rmtree(os.path.join(out, d), ignore_errors=True)
    old = [f for f in ['16x9.mp4', '9x16.mp4', '1x1.mp4', 'edl.json'] if os.path.exists(os.path.join(out, f))]
    if old:                                                                    # results from before per-render folders
        os.makedirs(os.path.join(out, 'earlier'), exist_ok=True)
        for f in old: os.replace(os.path.join(out, f), os.path.join(out, 'earlier', f))


def transcript(video, out, model=MODEL, say=_say):
    """Reuse the transcript when it belongs to this same video; otherwise transcribe (the slow step)."""
    cues_p, meta_p = os.path.join(out, 'cues.json'), os.path.join(out, 'cues_meta.json')
    me = dict(video=os.path.basename(video), size=os.path.getsize(video), asr=3)   # asr 3: the Hebrew model
    meta = json.load(open(meta_p, encoding='utf-8')) if os.path.exists(meta_p) else None
    if os.path.exists(cues_p) and (meta is None or meta in (me, dict(me, asr=2))):
        say('transcript', 1.0, 'using the saved transcript')
        if meta is None: json.dump(me, open(meta_p, 'w', encoding='utf-8'), ensure_ascii=False)
        return json.load(open(cues_p, encoding='utf-8'))
    import asr
    model = ready_model(model, say)
    say('transcript', 0.0, 'transcribing' + ('' if asr.is_hebrew(model) else ' with the older model (can take several times the length of the video)'))
    cues = asr.transcribe(video, model, 'medium', progress=lambda f: say('transcript', f, ''))
    json.dump(cues, open(cues_p, 'w', encoding='utf-8'), ensure_ascii=False)
    json.dump(me, open(meta_p, 'w', encoding='utf-8'), ensure_ascii=False)
    return cues


def pipeline(video, pptx=None, title='', lecturer='', aspects=('16x9',), music=None, intro_video=None, outro_video=None,
             srt=None, captions=False, preview=False, out=None, model=MODEL, say=_say, customize=None, overrides=None,
             screen=None):
    """Returns the render folder. say(stage, fraction, message) reports progress.
    screen: dict(path, offset) - a vMix screen recording shown in the slide shots instead of slide pictures."""
    out = out or os.path.join(os.path.dirname(os.path.abspath(video)), 'profclip_out'); os.makedirs(out, exist_ok=True)
    tidy(out)
    cues = transcript(video, out, model, say)
    rdir = os.path.join(out, time.strftime('render_%Y-%m-%d_%H%M%S')); work = os.path.join(rdir, '_work')
    os.makedirs(work, exist_ok=True)
    try:
        slides = texts = None
        if pptx and not screen:
            say('slides', 0.0, 'exporting the slides')
            slides = engine.slides_from_file(pptx, os.path.join(work, 'slides')); texts = match.deck_texts(pptx)
            empty = [i for i, t in enumerate(texts) if not match.readable(t)]
            if empty and len(texts) == len(slides):                # picture-only slides: read the text off the image
                say('slides', .5, f'{len(empty)} slides are pictures only: reading their text (Windows OCR)')
                got = match.ocr_texts([slides[i] for i in empty])
                if got is None: say('slides', .6, 'Windows OCR is not available: those slides get no text')
                else:
                    for i, t in zip(empty, got): texts[i] = (texts[i] + ' ' + t).strip()
                    say('slides', .7, f'read text on {sum(1 for t in got if match.readable(t))} of {len(empty)}')
        say('edit', 0.0, 'choosing takes, cuts and shots')
        edl = engine.build_edl(video, slides, srt, cues=cues, title=title or None, lecturer=lecturer or None, music=music,
                               slide_texts=texts, intro_video=intro_video, outro_video=outro_video, captions=captions,
                               overrides=overrides)
        if screen:
            import screen as scr
            say('slides', 0.0, 'finding the slide changes in the screen recording')
            scr.attach(edl, screen['path'], float(screen.get('offset', 0)), out, say)
        if edl.get('slides'):
            import zoom
            zoom.measure(edl['slides'])
            if edl.get('screen'): zoom.empty_spells(edl)
        if customize: customize(edl)                         # theme, logo, inserts, captions... from the folder's settings
        json.dump(edl, open(os.path.join(rdir, 'edl.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        say('edit', 1.0, ' | '.join(edl['notes']))
        for asp in aspects:
            say('render', 0.0, f'rendering {asp}')
            engine.render(edl, os.path.join(rdir, f'{asp}.mp4'), asp, preview=preview, fast=preview, workdir=work,
                          progress=lambda f: say('render', f, ''))
        json.dump(edl, open(os.path.join(rdir, 'edl.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        say('done', 1.0, 'finished: ' + rdir)
        return rdir
    finally:
        if not os.environ.get('PROFCLIP_KEEP_WORK'): shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('video'); ap.add_argument('--pptx'); ap.add_argument('--title', default=''); ap.add_argument('--lecturer', default='')
    ap.add_argument('--out'); ap.add_argument('--aspects', default='16x9'); ap.add_argument('--music')
    ap.add_argument('--intro-video'); ap.add_argument('--outro-video'); ap.add_argument('--srt')
    ap.add_argument('--model', default=MODEL)
    ap.add_argument('--preview', action='store_true'); ap.add_argument('--captions', action='store_true', help='burn captions in (off by default)')
    a = ap.parse_args()
    last = {}
    def say(stage, frac, msg):
        if msg: print(f'[{stage}] {msg}', flush=True)
        elif int(frac * 20) != last.get(stage): last[stage] = int(frac * 20); print(f'[{stage}] {frac:.0%}', flush=True)
    rdir = pipeline(a.video, a.pptx, a.title, a.lecturer, a.aspects.split(','), a.music, a.intro_video, a.outro_video, a.srt,
                    a.captions, a.preview, a.out, a.model, say)
    print('DONE:', rdir)

if __name__ == '__main__': main()
