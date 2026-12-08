# Bioloogiaolümpiaad — harjutustest (Flask)

A Flask web app that turns the official **Eesti koolinoorte bioloogiaolümpiaad**
(Estonian National Biology Olympiad) regional-round question PDF for the
2025/26 gümnaasiumiaste (grades 10–12) into an interactive practice quiz.

Source PDF: `TK_EBO_GÜMN_PV_küsimused_2025_26.pdf`
https://teaduskool.ut.ee/sites/default/files/2026-01/TK_EBO_G%C3%9CMN_PV_k%C3%BCsimused_2025_26.pdf

## What's included

```
bio_quiz/
├── app.py                     Flask application (quiz, grading, results, sets, imports)
├── parser.py                  Extracts questions/options/sections from a questions PDF
├── answer_key_parser.py       Extracts the official answer key from a "vastused" PDF
├── downloader.py              Fetches a PDF from a URL (used by both import features)
├── requirements.txt
├── data/
│   ├── imports_tmp/           Scratch space for freshly-downloaded PDFs
│   └── sets/
│       ├── index.json         Registry of all imported years + which one is active
│       └── 2025_26/
│           ├── questions.json     50 parsed questions (pre-generated, ready to use)
│           └── answer_key.json    Answer-key store (empty until filled — see below)
├── source_pdf/
│   ├── extracted_text.txt             Cached plain text of the 2025/26 questions PDF
│   └── answer_key_sample_2024_25.txt  Cached plain text of a sample answer-key PDF
├── templates/                 Jinja2 HTML templates
└── static/style.css           Styling
```

Every year you import lives in its own `data/sets/<slug>/` folder, so you
can keep multiple years side by side and switch between them from the
**Aastakäigud** ("Years") page.

## Running it

```bash
pip install -r requirements.txt --break-system-packages   # or use a venv
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

## Importing another year's PDF from a link (new!)

You don't need to touch the command line for this — it's built into the app:

1. Open the app and click **"+ Impordi PDF"** (or go to `/import`).
2. Paste in:
   - a short label for the round, e.g. `2024/25`
   - the link to that year's **questions PDF** (required)
   - the link to that year's **answer-key PDF** (optional, e.g. a
     `TK_EBO_GÜMN_PV_vastused_YYYY_YY.pdf` link like
     `https://teaduskool.ut.ee/sites/default/files/2025-12/TK_EBO_G%C3%9CMN_PV_vastused_2024_25.pdf`)
3. Click **"Lae alla ja parsi"**. The app downloads both PDFs, parses the
   questions with `parser.py` and (if given) the answers with
   `answer_key_parser.py`, and stores them as a brand-new, independent
   question set.
4. Go to **/sets** ("Aastakäigud") any time to switch which year you're
   currently practicing.

Each imported year gets its own folder under `data/sets/<slug>/` with its
own `questions.json` and `answer_key.json`, so importing a new year never
overwrites an older one.

### Importing just the answer key later

If you already have a question set loaded but its answer key wasn't out
yet, go to **"Vastuste võti"** (`/answer-key`) — there's an **"Impordi
vastuste võti PDF-lingilt"** box at the top where you can paste the
answer-key PDF link on its own. It parses the same two-column
`Küsimuse number / VASTUS (täht)` table format TÜ Teaduskool uses and fills
in the key automatically. You can still fine-tune or fill in gaps by hand
in the table below it.

### How the answer-key parser works

The official answer sheet lays 50 answers out as a two-column table
(questions 1–25 on the left, 26–50 on the right). When the PDF's text is
extracted, the two columns interleave line-by-line, e.g.:

```
1. A 26. C
2. C 27. C
...
```

`answer_key_parser.py` just scans the whole extracted text for every
`<number>. <letter A–E>` pattern, which is robust to that interleaving and
to the odd stray label ("Punkte kokku:", "Parandaja nimi ja allkiri:")
that ends up mixed in near the bottom of the page. It's driven by the same
idea as the questions parser — no hardcoded coordinates, just pattern
matching on the text TÜ Teaduskool consistently uses across years.

### If a year's PDF has a different layout

Both parsers assume the layout TÜ Teaduskool has used across recent years
(Roman-numeral sections, "Küsimus N", A–E options; two-column "N. letter"
answer table). If a particular year's PDF is laid out differently, the
import may find zero or partial results — the app will tell you how many
questions/answers it found so you can spot that. In that case, open
`parser.py` / `answer_key_parser.py` and adjust the regular expressions to
match that year's format; both scripts can also be run standalone (see
below) to iterate faster than through the web form.

## Re-parsing the PDF yourself (command line)

`data/questions.json` is already generated and ready to use, so you don't
have to do this — but if you ever download an updated/different version of
the PDF (e.g. next year's round, or the answer key document once released),
you can regenerate it:

```bash
# From a real PDF file:
python parser.py path/to/olympiad.pdf

# Download straight from a URL and parse it:
python parser.py --url "https://teaduskool.ut.ee/.../TK_EBO_G%C3%9CMN_PV_k%C3%BCsimused_2024_25.pdf" --out data/sets/2024_25/questions.json

# From a plain-text dump (e.g. copy-pasted content):
python parser.py --text path/to/text.txt
```

Similarly, `answer_key_parser.py` can be run standalone against a PDF, a
URL-downloaded file, or plain text:

```bash
python answer_key_parser.py path/to/vastused.pdf --num-questions 50 --out data/sets/2024_25/answer_key.json
python answer_key_parser.py --text path/to/answers_text.txt --num-questions 50
```

The parser looks for:
- Roman-numeral section headings (`I Rakubioloogia ja biokeemia`, `II ...`, etc.)
- `Küsimus <n>` markers starting each question
- Answer options as lines beginning with `A.`, `B.`, `C.`, `D.`, `E.`

It flags any question whose stem mentions a figure/table/graph
(`joonis`, `pilt`, `tabel`, ...) with `"has_figure_reference": true`, since
those figures live in the PDF as images and are **not** reproduced by the
text extraction — the quiz UI shows a small warning badge on those
questions so you know the original had a diagram you're missing.

## About grading — no official answer key yet

As of when this app was built, **TÜ Teaduskool had not yet published the
official answer key** for this specific round. Rather than guess at answers
and risk telling you something wrong is right, the app ships in **practice
mode**:

- You can take the full 50-question test with a countdown timer.
- Your picks are recorded and shown to you afterward for review.
- The app does **not** claim to know which choice is correct until you tell it.

Once the official key is published:

1. Go to **/answer-key** (linked in the nav bar) in the running app.
2. Pick the correct letter (A–E) for each question.
3. Save. The app now grades every future attempt automatically and shows a
   correct/incorrect breakdown per question and per topic section.

You can also skip the UI and edit `data/answer_key.json` directly:

```json
{
  "official": true,
  "source": "https://teaduskool.ut.ee/... (link to the published key)",
  "answers": { "1": "D", "2": "D", "3": "E", "...": "..." }
}
```

## Notes

- This is an unofficial, personal study tool — not affiliated with TÜ Teaduskool.
- No login/auth is implemented; it's meant to run locally on your own machine.
- The countdown timer is client-side (JavaScript) and auto-submits the form
  when the 120-minute limit runs out, mirroring the real exam's time limit.

## Pictures from the PDF (figures)

`figure_extractor.py` finds every picture in the questions PDF (raster images,
chemical structures, vector diagrams and line-drawn tables), renders that part
of the page to a PNG and attaches it to the question it belongs to (the last
"Küsimus N" heading above it). The images are stored in
`data/sets/<set>/figures/` and shown under the question text in the quiz and in
the results review. Click an image to open it full size.

- New imports extract figures automatically.
- Older sets get their figures the first time the quiz is opened (the PDF is
  downloaded from the saved link), or press **↻ Joonised** on the *Aastakäigud* page.
- From the command line: `python figure_extractor.py --set 2025_26`
  (or `python figure_extractor.py path/to/file.pdf --set 2025_26`).

## "Minu sõnad" — words I don't know yet

While doing the quiz (or reviewing results), select a word or phrase with the
mouse and click **„Lisa Minu sõnadesse"**. The word is saved together with the
sentence and question it came from. The **Minu sõnad** page lists all saved
terms: write your own explanation (saved automatically), tick **selge** when you
have learned it, search, or delete. Saved words that you haven't learned yet are
highlighted in the questions (inflected forms too), and hovering shows your note.

Words are stored in `data/vocabulary.json` (one list per app installation).

## "Teemade kaupa" — train one topic across all years

Button **📚 Harjuta teemade kaupa** on the start page (or **Teemade kaupa** in the
menu) opens a page where you pick one or more topics, which years to use, and
how many questions (10 / 25 / 50 / 100 / all). The questions on those topics are
pooled from **every imported exam**, shuffled, and graded with each exam's own
answer key. Afterwards you see the score per topic and can retry only the
questions you got wrong.

Options:
- **Õppimisrežiim** shows right away whether each answer was correct.
- **Ainult võtmega küsimused** leaves out questions from exams whose answer key
  hasn't been entered yet, so that everything gets graded.

How topics are recognised (`topics.py`): the papers always use the same section
order, so the Roman numeral decides the topic. I = Rakubioloogia ja biokeemia,
II = Evolutsioon ja biosüstemaatika, III = Taimede anatoomia ja füsioloogia,
IV = Loomade anatoomia ja füsioloogia, V = Geneetika, VI = Ökoloogia ja etoloogia.
The section name is used as a cross-check. If a name clearly belongs to another
topic, the name wins and the page shows a warning. Other spellings of a topic
name seen in the PDFs are listed under the topic. A question that says
"eelmise/eelneva küsimuse ..." always stays right after the question it refers to.

## Preloaded archive (2017/18 – 2025/26)

`archive.py` lists the regional-round gymnasium papers (questions + answer keys,
Estonian versions) from the TÜ Teaduskool archive:
2025/26, 2024/25, 2023/24, 2022/23, 2021/22, 2018/19, 2017/18.

When the app starts, it imports every exam from that list that isn't there yet
(in the background; a green bar at the top shows the progress). It also adds
missing answer keys and figures to exams that are already imported. The
**Aastakäigud** page shows the result per year and has a **↻ Lae puuduvad
uuesti** button if something failed (e.g. no internet). To add another year,
add a line to `archive.py`.

The parser also understands the older layouts: grouped headings like
"Küsimused 11-12" (the shared intro is added to each of those questions) and
options F–J.

## Parser fixes (parser version 2)

- "Küsimus 25." (with a period) is recognised; 2024/25 now has all 50 questions
  (before, Q25 was missing and Q24 showed Q25's answer options).
- Chemical formulas keep their sub/superscripts: CO₂, ADP+Pᵢ, NADP⁺, H₂O.
- Words hyphenated across a line break are joined ("kromo-somaalne" ->
  "kromosomaalne"), real hyphens are kept ("taime- ja loomarakk", "pre-mRNA").
- A question printed without its heading (2017/18 Q14) gets its number; a
  stray heading elsewhere is ignored.
- Roman numerals inside a question no longer start a new section.
- Answer keys are read up to the highest question number (Q50 was dropped).

Exams imported with the old parser are re-parsed automatically on the next start.

## Database

The app runs on one of two databases (see `storage.py`):

- **Supabase (Postgres)** when `DATABASE_URL` is set. Everything is in one
  place, in the schema `bioprep`: all exams (questions, answer keys,
  pictures) and every visitor's word list and training rounds. Nothing is
  lost on restarts or redeploys, and edits made on the admin pages stay.
- **SQLite** otherwise (local development): `data/content.db` for the exams,
  `instance/users.db` for visitors' data.

Visitors are anonymous: each browser gets a random id in its cookie
(clearing cookies starts a fresh word list). The chosen year is per visitor.

## Supabase

1. Create a project on https://supabase.com. In the project, click
   **Connect** and copy the **Session pooler** connection string (it works
   from Render, which has no IPv6). Put your database password in it.
2. On your computer (PowerShell), in the project folder:

       pip install -r requirements.txt
       $env:DATABASE_URL = "postgresql://postgres.xxxx:PASSWORD@aws-0-eu-central-1.pooler.supabase.com:5432/postgres"
       python build_db.py

   This downloads all exams from `archive.py`, parses them and stores them
   straight in Supabase (a few minutes). Every year should show ✓.
   Alternatively build locally first and copy:
   `python build_db.py --local` then `python push_db.py`.
3. The tables live in their own schema `bioprep` (not `public`) and have
   row-level security switched on, so Supabase's automatic web API can't
   reach them; only the app's own database connection can.

Free plan notes: Supabase pauses a free project after a week with no
activity; the data stays, but the site shows errors until you press
**Restore** in the Supabase dashboard. Free projects have no automatic
backups.

## Hosting (Render)

1. Fill Supabase (above). Commit and push the code.
2. On https://render.com: **New → Blueprint**, pick your GitHub repo. It reads
   `render.yaml` (gunicorn, free plan).
3. When asked, paste **DATABASE_URL** (the Session pooler string) and type an
   **ADMIN_PASSWORD**. `SECRET_KEY` is generated for you.
4. Open the site. Students use it without logging in. You log in at `/admin`
   to import new years or edit answer keys; those changes go to Supabase.

Other hosts work too: run `gunicorn app:app` (Linux) with the same
environment variables. The `Procfile` covers Heroku-style hosts.

Environment variables:

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | Supabase/Postgres connection string; without it SQLite files are used |
| `SECRET_KEY` | signs the session cookies (required when hosting) |
| `ADMIN_PASSWORD` | enables `/admin` login; without it admin pages work only on `127.0.0.1` |
| `BIOPREP_AUTO_PRELOAD` | `0` = never download exams on the server (default `1` locally) |
| `BIOPREP_CONTENT_DB`, `BIOPREP_USER_DB` | other locations for the SQLite files |
| `SESSION_COOKIE_SECURE` | `1` when served over https |
| `FLASK_DEBUG`, `HOST`, `PORT` | for `python app.py` |

## Older papers (two columns)

The papers 2017/18 – 2022/23 are printed in two columns. The parser finds the
gap between the columns on each page and reads the left column first, then
the right one (parser version 3). Exams parsed with an older version are
re-parsed automatically by `build_db.py` and on the next local start.
