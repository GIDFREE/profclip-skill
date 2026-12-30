#!/usr/bin/env python3
"""The teaching side of ProfClip: the plan before the edit, chapters, and the quality check after it.

    python project.py plan FOLDER   gathers what the plan needs - the lecture in sections (by slide, or by pauses), what is
                                    said, the slide text and how dense it is, the key terms, the speaking pace - into
                                    FOLDER/ProfClip/עבודה/pedagogy.json, with empty fields for Claude to fill (learning goals,
                                    audience, difficult points, which visual helps where and why, chapter titles, check
                                    questions) and for the lecturer to approve. Filled fields are kept when it runs again.
    python project.py qa FOLDER     checks the last edit on four levels - academic, teaching, visual, accessibility - and
                                    prints what passed, what to look at and what to fix.

The judgement (what a student should learn, what is hard, whether a picture helps or only decorates) is Claude's, with
the lecturer, following references/pedagogy.md. These scripts only measure and keep the record.
"""
import json, math, os, re, sys
from collections import Counter
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)

DENSE_SLIDE = 40          # words on one slide: above this, reading competes with listening
LONG_SECTION = 8 * 60     # seconds of one section with no visual change
LONG_VIDEO = 20 * 60      # a longer video is better split into parts
GOOD_VIDEO = (6 * 60, 15 * 60)

PLAN_FIELDS = dict(goal='', difficulty='', visual=dict(need='', kind='', why='', archive_query='', file=''), shot='',
                   chapter_title='')
TOP_FIELDS = dict(lecturer_approved=False, learning_goals=[], audience=dict(field='', level='', prior_knowledge=''),
                  video_fit=dict(verdict='', why=''), check_questions=[], sources=[], facts_to_verify=[])


def _mmss(t): return f'{int(t // 60)}:{int(t % 60):02d}'


def _out(folder):
    import project
    return project.pc(os.path.abspath(folder), project.WORK)


def _sections(cues, texts):
    """[(start, end, slide index or None)] in source time: by slide when the slides can be matched, else ~2.5 min blocks
    that end at a pause."""
    import match
    end = cues[-1][1] if cues else 0
    if texts and sum(match.readable(t) for t in texts) >= max(1, len(texts) // 2):
        plan = match.assign(cues, texts); plan[0] = (plan[0][0], 0.0)
        out = []
        for i, (k, t) in enumerate(plan):
            nxt = plan[i + 1][1] if i + 1 < len(plan) else end
            if out and out[-1][2] == k: out[-1][1] = nxt
            else: out.append([t, nxt, k])
        return out
    out, start = [], 0.0
    for a, b, _ in cues:
        if b - start >= 150: out.append([start, b, None]); start = b
    if end - start > 1: out.append([start, end, None])
    return out


def _terms(texts, n=8):
    """Key terms of each section: words frequent here and rarer elsewhere (tf-idf on word stems), in the lecturer's
    own spelling."""
    import match
    docs = [Counter(match.stems(t)) for t in texts]; N = len(docs)
    df = Counter(s for d in docs for s in d)
    out = []
    for t, d in zip(texts, docs):
        surface = {}
        for w in t.split():
            s = match.stem(w)
            if s and s not in surface: surface[s] = re.sub(r'[^\w\u0590-\u05ff\-]', '', w)
        score = {s: c * math.log((N + 1) / df[s]) for s, c in d.items() if c >= 2}
        out.append([surface[s] for s, _ in sorted(score.items(), key=lambda x: -x[1])[:n] if surface.get(s)])
    return out


def cmd_plan(folder):
    import project, run, match
    folder = os.path.abspath(folder); project.migrate(folder); found = project.scan(folder); st = project.load_settings(folder, found)
    project.split_screen(found, st, folder)
    out = _out(folder)
    cues = run.transcript(project.joined_source(found, out), out)
    texts = match.deck_texts(found['deck']) if found['deck'] else None
    secs = _sections(cues, texts)
    said = [' '.join(t for a, b, t in cues if a >= s0 - .01 and a < s1) for s0, s1, _ in secs]
    terms = _terms(said)
    p = os.path.join(out, 'pedagogy.json')
    old = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}
    old_plans = {round(s.get('start_s', -1)): s.get('plan') for s in old.get('sections', [])}
    sections = []
    for (s0, s1, k), text, tm in zip(secs, said, terms):
        words = len(text.split()); dur = max(1.0, s1 - s0)
        slide_text = (texts[k] if texts and k is not None and k < len(texts) else '') or ''
        sections.append(dict(start=_mmss(s0), start_s=round(s0, 1), seconds=round(dur), slide=None if k is None else k + 1,
                             first_words=' '.join(text.split()[:10]), said=text[:1500],
                             words_per_minute=round(words / dur * 60), slide_text=slide_text[:600],
                             slide_words=len(slide_text.split()), slide_dense=len(slide_text.split()) > DENSE_SLIDE,
                             key_terms=tm, plan=old_plans.get(round(s0, 1)) or json.loads(json.dumps(PLAN_FIELDS))))
    doc = {k: old.get(k, json.loads(json.dumps(v))) for k, v in TOP_FIELDS.items()}
    doc.update(title=st.get('title', ''), lecturer=st.get('lecturer', ''), faculty=st.get('faculty', ''), course=st.get('course', ''),
               raw_minutes=round((cues[-1][1] if cues else 0) / 60, 1), sections=sections,
               how='Fill learning_goals, audience, video_fit, each section plan, check_questions, sources and facts_to_verify '
                   'following references/pedagogy.md; show the lecturer; set lecturer_approved only on their yes.')
    json.dump(doc, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps(dict(saved=p, sections=len(sections), raw_minutes=doc['raw_minutes'],
                          dense_slides=[s['slide'] for s in sections if s['slide_dense']],
                          summary=[f"{s['start']} ({s['seconds']}s){' slide ' + str(s['slide']) if s['slide'] else ''}: "
                                   f"{s['first_words']} | {', '.join(s['key_terms'][:5])}" for s in sections]),
                     ensure_ascii=False, indent=1))


def load_plan(folder):
    p = os.path.join(_out(folder), 'pedagogy.json')
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else None


def write_chapters(folder, out, edl, st, opening):
    """Chapters from the plan's chapter titles, in the finished video's time (for YouTube / Moodle descriptions):
    ProfClip/עבודה/chapters.txt. The first chapter starts at 0:00."""
    plan = load_plan(folder)
    if not plan: return None
    import project
    rows = []
    for s in plan.get('sections', []):
        title = (s.get('plan') or {}).get('chapter_title')
        if not title: continue
        t = project.src_to_edit(edl['segs'], float(s.get('start_s', 0))) + (opening if s.get('start_s', 0) > 0 else 0)
        if rows and t - rows[-1][0] < 10: continue                      # chapters shorter than 10 s are not chapters
        rows.append((t, title))
    if not rows: return None
    rows[0] = (0.0, rows[0][1])
    lines = [f'{_mmss(t)} {title}' for t, title in rows]
    open(os.path.join(out, 'chapters.txt'), 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    return lines


# ---------- quality check ----------
def _lum(c):
    def ch(v):
        v /= 255; return v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
    r, g, b = c; return .2126 * ch(r) + .7152 * ch(g) + .0722 * ch(b)


def contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True); return round((la + .05) / (lb + .05), 2)


def cmd_qa(folder):
    import project, compose
    folder = os.path.abspath(folder); project.migrate(folder); st = project.load_settings(folder)
    out = _out(folder); lastp = os.path.join(out, 'last.json')
    if not os.path.exists(lastp): raise SystemExit('No edit yet: run edit first.')
    last = json.load(open(lastp, encoding='utf-8'))
    edl = json.load(open(os.path.join(last['render_folder'], 'edl.json'), encoding='utf-8'))
    plan = load_plan(folder) or {}
    R = dict(academic=[], teaching=[], visual=[], accessibility=[])
    def add(level, status, item, detail=''): R[level].append(dict(status=status, item=item, detail=detail))

    # academic: sources, credits, facts the lecturer must confirm
    archive = [i for i in last.get('inserts', []) if os.path.exists(os.path.join(folder, i['file']) + '.json')]
    no_credit = [i['file'] for i in archive if not i.get('credit')]
    add('academic', 'fix' if no_credit else 'ok', 'archive pictures carry author and licence',
        ', '.join(no_credit) if no_credit else f'{len(archive)} archive picture(s), all credited')
    ftv = plan.get('facts_to_verify') or []
    add('academic', 'look' if ftv else 'ok', 'facts, numbers and names the lecturer must confirm',
        '; '.join(ftv) if ftv else 'none listed in the plan')
    add('academic', 'ok' if plan.get('sources') else 'look', 'sources of the material are recorded',
        '; '.join(plan.get('sources') or []) or 'no sources in the plan (fine if all comes from the lecturer)')

    # teaching: goals, approval, length, sections, decorative visuals, check questions
    if not plan: add('teaching', 'look', 'teaching plan', 'no plan: run plan, agree learning goals with the lecturer')
    else:
        add('teaching', 'ok' if plan.get('learning_goals') else 'fix', 'learning goals stated',
            '; '.join(plan.get('learning_goals') or []) or 'empty')
        add('teaching', 'ok' if plan.get('lecturer_approved') else 'look', 'lecturer approved the plan', '')
        deco = [s['start'] for s in plan.get('sections', []) if (s.get('plan') or {}).get('visual', {}).get('need') == 'no'
                and (s.get('plan') or {}).get('visual', {}).get('file')]
        add('teaching', 'fix' if deco else 'ok', 'every added visual serves understanding (no decoration)',
            ('marked not needed but added at ' + ', '.join(deco)) if deco else '')
        add('teaching', 'ok' if plan.get('check_questions') else 'look', 'questions to check understanding',
            f"{len(plan.get('check_questions') or [])} question(s)")
    dur = last.get('duration') or 0
    add('teaching', 'look' if dur > LONG_VIDEO else 'ok', 'length',
        f'{_mmss(dur)}' + (' - long for one video: offer to split into parts at the chapters' if dur > LONG_VIDEO else
                          (' - within the usual range for a lecture segment' if GOOD_VIDEO[0] <= dur <= GOOD_VIDEO[1] else '')))
    if dur > GOOD_VIDEO[1]: add('teaching', 'ok' if last.get('chapters') else 'look', 'chapters to find the way around',
                                ', '.join(last.get('chapters') or []) or 'no chapter titles in the plan')

    # visual: shot variety, longest unchanged picture, dense slides, logo
    sp = edl.get('shot_plan') or []
    if sp:
        longest = max(sp, key=lambda s: s['t1'] - s['t0'])
        add('visual', 'look' if longest['t1'] - longest['t0'] > 60 else 'ok', 'longest single shot',
            f"{round(longest['t1'] - longest['t0'])} s ({longest['shot']})")
        kinds = sorted({s['shot'] for s in sp})
        add('visual', 'ok', 'shots used', ', '.join(kinds) + f' - {len(sp)} shots, {round(len(sp) / max(1, dur / 60), 1)} per minute')
    if last.get('slides_share') is not None:
        add('visual', 'look' if last['slides_share'] < .6 else 'ok', 'the slides are on screen', f"{last['slides_share']:.0%} of the lecture")
    dense = [s['slide'] for s in plan.get('sections', []) if s.get('slide_dense')]
    add('visual', 'look' if dense else 'ok', f'slides with more than {DENSE_SLIDE} words',
        ('slides ' + ', '.join(map(str, dense)) + ': reading competes with listening - suggest splitting or trimming') if dense else '')
    th = compose.theme_of(edl)
    add('visual', 'ok' if th.get('university_logo') else 'fix', 'university logo on the video',
        '' if th.get('university_logo') else 'missing: ' + '; '.join(last.get('warnings') or []))
    if last.get('not_placed'): add('visual', 'look', 'material that found no place', ', '.join(str(x.get('file')) for x in last['not_placed']))

    # accessibility: captions, contrast, loudness
    add('accessibility', 'ok' if last.get('captions') else 'fix', 'captions',
        'on' if last.get('captions') else 'off - recorded video needs captions (WCAG 2.0 1.2.2, the basis of Israeli standard IS 5568)')
    if float(st.get('caption_size', 1)) < .9: add('accessibility', 'look', 'caption size', f"{st.get('caption_size')} - small on phones")
    c1 = contrast(th['accent'], th['dark']); c2 = contrast((255, 255, 255), th['dark'])
    add('accessibility', 'ok' if min(c1, c2) >= 4.5 else 'look', 'text contrast on the title card and name tag',
        f'white on dark {c2}:1, accent on dark {c1}:1 (4.5:1 needed)')
    add('accessibility', 'ok', 'even loudness', f"{st.get('loudness', -16)} LUFS")

    counts = {lv: Counter(x['status'] for x in items) for lv, items in R.items()}
    print(json.dumps(dict(video=os.path.basename(last.get('output', '')), levels=R,
                          summary={lv: dict(c) for lv, c in counts.items()}), ensure_ascii=False, indent=1))


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'plan': cmd_plan(sys.argv[2] if len(sys.argv) > 2 else '.')
    elif cmd == 'qa': cmd_qa(sys.argv[2] if len(sys.argv) > 2 else '.')
    else: print(__doc__)
