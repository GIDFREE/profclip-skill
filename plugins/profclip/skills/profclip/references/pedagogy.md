# Teaching plan: how to judge a lecture video

Read this before filling `profclip_out/pedagogy.json` and before suggesting a picture, a shot or a cut for teaching
reasons. The aim is not a busier video but one a student understands, remembers and can apply. A visual goes in only
when it helps understanding; the lecturer decides.

## 1. What to establish with the lecturer (once per video)

- **Learning goals**: what the student should understand or be able to do after watching. 1-3 goals, each a verb a
  student can show ("explain why...", "compute...", "tell apart..."). Draft them from the transcript, ask the lecturer to
  correct them.
- **Audience**: field, year / level, what they already know. Ask if the course name does not make it clear.
- **Is a video the right form?** Say so honestly when it is not: a list of definitions, a long derivation to copy, or
  reference material is often better as a handout next to the video. Record it in `video_fit`.
- **How we will know they understood**: 2-4 short check questions (`check_questions`) the lecturer can put in Moodle
  after the video, written from what the lecturer actually said.

## 2. Each section (`sections[].plan`)

For every section the plan answers: what should the student learn here (`goal`); what is hard here (`difficulty`:
an abstract idea, a process with steps, a counter-intuitive result, a term easily confused with another); what do
they see and hear; does what they see serve what they hear (`visual.why`), or only decorate.

`visual.need` is `yes`, `maybe` or `no`. Say `no` freely: a section where the lecturer explains clearly over a good
slide needs nothing more. Propose a visual (`yes`) when it does what words cannot do as well:
- a real object, place, person or document the students have not seen (an archive photo, a specimen, a building);
- a process or change over time (a short clip, a sequence of pictures);
- a structure or relation (a diagram, a map) that the slide does not already show.

`visual.kind`: photo, archive document, diagram, clip, the lecturer's own material, or a shot change (below).
`visual.archive_query`: words for the archive search, when an archive picture fits.

`shot` (optional): a framing that serves the moment, applied through `force_shots`:
- `medium` (from the waist up) for the one key sentence of a section (a definition, the main claim): it signals "this
  matters". `closeup` only when it was asked for: most people find it too tight;
- `full` or `american` when the lecturer gestures, demonstrates or points;
- `side` when the lecturer talks through a slide point by point (the slide stays readable, the lecturer present);
- `inside` for an open, picture-led slide with an empty side.
Do not force shots everywhere: the automatic rotation already hides every cut. Two or three chosen moments are enough.

`chapter_title`: a short title in the lecturer's words. Chapters let students return to one part; they are written to
`profclip_out/chapters.txt` for the YouTube / Moodle description.

## 3. Principles behind these choices (well established in research on learning from multimedia)

- **Coherence**: leave out material that is interesting but not needed for the goal; decorative pictures and music under
  speech hurt learning. (Mayer, *Multimedia Learning*.)
- **Signaling**: mark what matters (the chapter title, the close-up on the key sentence, the slide changing on time).
- **Redundancy**: do not show on screen, as a block of text, what the lecturer is reading aloud. A slide with more than
  about 40 words (`slide_dense`) competes with the voice: suggest trimming or splitting it. Captions are different:
  they serve access and are expected (see accessibility).
- **Contiguity**: a picture appears while it is spoken about, not before or after (that is what `at` does).
- **Segmenting**: shorter parts are watched more fully; engagement in MOOC videos drops after about 6 minutes
  (Guo, Kim & Rubin, 2014). For a long lecture, offer chapters or splitting into parts at chapter boundaries.
- **Personalization / presence**: the lecturer seen and speaking in a conversational tone helps; that is why the
  lecturer stays on screen in every slide layout.

## 4. Facts, sources and archive pictures

- Never invent facts, numbers, dates, names, quotes or sources, in the plan, chapter titles, check questions or any
  on-screen text. Everything comes from what the lecturer said or showed.
- If the transcript seems to have a factual slip (a wrong date or name, a number that does not fit), do not correct it
  yourself: list it in `facts_to_verify` and ask the lecturer.
- Record sources the lecturer names in `sources`.
- Archive pictures: search with `python SKILL_DIR/scripts/project.py archive search "words"` (Hebrew and English both
  work). Show the lecturer two or three candidates (title, description, author, licence, link) and fetch only those
  they choose. Only free licences come back (public domain, CC0, CC BY, CC BY-SA); the credit is shown on screen while
  the picture is up and on the closing card. Check the picture really shows what the lecturer says (date, place,
  object): a wrong picture teaches a wrong fact. If unsure, say so.

## 5. Quality check after the edit (`project.py qa`)

Four levels, as the lecturer's brief asks: academic (accuracy, sources, credits), teaching (goals, sequence, load,
length), visual (picture matches the words, variety, consistency, nothing misleading), accessibility (captions,
contrast, readability, even sound). Read the result, look yourself at anything marked `look`, fix what is marked `fix`
(or tell the lecturer why not), and give the lecturer a short summary in plain Hebrew. The lecturer approves before the
video is published.
