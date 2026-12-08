"""
Estonian National Biology Olympiad — practice quiz app
========================================================
Serves multiple-choice questions from any year's official PDF of
"Eesti koolinoorte bioloogiaolümpiaad" (piirkonnavoor, gümnaasium) as an
interactive quiz, with optional auto-grading once an official answer key
is available.

New in this version
--------------------
- Import a *new year's* question PDF straight from a URL (/import): it is
  downloaded, parsed with parser.py, and stored as its own "set" alongside
  any previously imported years.
- Import an official answer-key PDF straight from a URL
  (/answer-key -> "Import from URL"): parsed with answer_key_parser.py and
  attached to whichever set it belongs to.
- A set switcher (/sets) lets you pick which year's paper you're practicing.
- Figures/pictures from the PDF are extracted (figure_extractor.py) and shown
  with their question. Older sets get their figures extracted automatically
  the first time the quiz is opened (or via the button on /sets).
- Past exams (2017/18 ... 2025/26, see archive.py) are imported automatically
  in the background the first time the app runs.
- "Teemade kaupa" (/train): pick topics (Rakubioloogia ja biokeemia, Taimede
  ...) and a number of questions; questions on those topics are pooled from ALL
  imported exams, shuffled, and graded with each exam's own answer key.
- "Minu sõnad" (/words): select any word or phrase in a question and add it
  to your personal list of unknown terms; review, annotate and tick them off
  later. Stored in data/vocabulary.json.

Run:
    pip install -r requirements.txt --break-system-packages
    python app.py
Then open http://127.0.0.1:5000
"""

import json
import random
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from flask import (
    Flask, render_template, request, redirect, url_for, session, flash,
    jsonify, send_from_directory, abort,
)

import parser as question_parser
import answer_key_parser
import figure_extractor
import topics
from archive import ARCHIVE_EXAMS, ARCHIVE_PAGE
from downloader import download_pdf, DownloadError, _safe_filename

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SETS_DIR = DATA_DIR / "sets"
INDEX_PATH = SETS_DIR / "index.json"
IMPORTS_TMP_DIR = DATA_DIR / "imports_tmp"
VOCAB_PATH = DATA_DIR / "vocabulary.json"

app = Flask(__name__)
app.secret_key = "dev-secret-key-change-me"  # fine for local/personal use


# --------------------------------------------------------------------------
# Set index / storage helpers
# --------------------------------------------------------------------------
def load_index():
    with INDEX_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_index(index_data):
    tmp = INDEX_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(index_data, f, ensure_ascii=False, indent=2)
    tmp.replace(INDEX_PATH)


def set_dir(set_id):
    return SETS_DIR / set_id


def load_quiz(set_id):
    with (set_dir(set_id) / "questions.json").open(encoding="utf-8") as f:
        return json.load(f)


def load_answer_key(set_id):
    path = set_dir(set_id) / "answer_key.json"
    if not path.exists():
        return {"official": False, "source": None, "answers": {}}
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_answer_key(set_id, key_data):
    with (set_dir(set_id) / "answer_key.json").open("w", encoding="utf-8") as f:
        json.dump(key_data, f, ensure_ascii=False, indent=2)


def slugify_set_id(label):
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", label.strip()).strip("_").lower()
    return slug or f"set_{int(time.time())}"


def get_active_set_id():
    index_data = load_index()
    active = session.get("active_set") or index_data.get("active")
    if active not in index_data["sets"]:
        active = next(iter(index_data["sets"]), None)
    return active


def save_quiz(set_id, quiz):
    with (set_dir(set_id) / "questions.json").open("w", encoding="utf-8") as f:
        json.dump(quiz, f, ensure_ascii=False, indent=2)


def get_source_pdf(set_id):
    """Local copy of a set's questions PDF (downloaded if not cached yet)."""
    meta = load_index()["sets"].get(set_id, {})
    url = meta.get("questions_source_url")
    if not url:
        raise DownloadError("This set has no questions PDF link saved.")
    cached = IMPORTS_TMP_DIR / _safe_filename(url)
    if cached.exists() and cached.stat().st_size > 0:
        return cached
    return download_pdf(url, IMPORTS_TMP_DIR)


def extract_set_figures(set_id, pdf_path=None):
    """(Re-)extract the figures of a set. Returns number of figures found."""
    pdf_path = pdf_path or get_source_pdf(set_id)
    figures = figure_extractor.extract_for_set(set_id, pdf_path)
    return sum(len(v) for v in figures.values())


def ensure_figures(set_id, quiz):
    """
    Sets imported before figure support have no "figures" key on their
    questions. Extract them once, automatically, the first time they're used.
    """
    if not quiz["questions"] or "figures" in quiz["questions"][0]:
        return quiz
    try:
        n = extract_set_figures(set_id)
        flash(f"Leidsin PDF-ist {n} joonist ja lisasin need küsimustele.")
    except Exception as exc:  # network down, PDF moved, ...
        flash(f"Jooniste laadimine ebaõnnestus: {exc}. Proovi uuesti lehel 'Aastakäigud'.")
        return quiz
    return load_quiz(set_id)


def ordered_sections(questions):
    """Return {section_title: [questions...]} in first-seen order."""
    sections = {}
    for q in questions:
        sections.setdefault(q["section"], []).append(q)
    return sections


# --------------------------------------------------------------------------
# Routes: quiz-taking flow
# --------------------------------------------------------------------------
@app.route("/")
def index():
    index_data = load_index()
    active_id = get_active_set_id()
    if not active_id:
        return redirect(url_for("import_set"))

    quiz = load_quiz(active_id)
    key = load_answer_key(active_id)
    return render_template(
        "index.html",
        quiz=quiz,
        num_questions=len(quiz["questions"]),
        key_is_official=key.get("official", False),
        active_meta=index_data["sets"][active_id],
        num_sets=len(index_data["sets"]),
    )


@app.route("/quiz")
def quiz_view():
    active_id = get_active_set_id()
    if not active_id:
        return redirect(url_for("import_set"))
    quiz = ensure_figures(active_id, load_quiz(active_id))
    sections = ordered_sections(quiz["questions"])
    session["quiz_started_at"] = time.time()
    return render_template(
        "quiz.html",
        quiz=quiz,
        set_id=active_id,
        sections=sections,
        time_limit_minutes=quiz.get("time_limit_minutes", 120),
    )


@app.route("/submit", methods=["POST"])
def submit():
    active_id = get_active_set_id()
    quiz = load_quiz(active_id)
    key_data = load_answer_key(active_id)
    answer_key = key_data.get("answers", {})
    is_official = key_data.get("official", False)

    questions = quiz["questions"]
    responses = {}
    correct_count = 0
    answered_count = 0

    for q in questions:
        qid = str(q["id"])
        chosen = request.form.get(f"q_{qid}")
        responses[qid] = chosen
        if chosen:
            answered_count += 1
        if is_official:
            correct_letter = answer_key.get(qid)
            if chosen and correct_letter and chosen == correct_letter:
                correct_count += 1

    elapsed_seconds = None
    started_at = session.get("quiz_started_at")
    if started_at:
        elapsed_seconds = int(time.time() - started_at)

    session["last_set_id"] = active_id
    session["last_responses"] = responses
    session["last_elapsed_seconds"] = elapsed_seconds
    session["last_answered_count"] = answered_count
    session["last_correct_count"] = correct_count
    session["last_was_official"] = is_official

    return redirect(url_for("results"))


@app.route("/results")
def results():
    set_id = session.get("last_set_id") or get_active_set_id()
    quiz = load_quiz(set_id)
    key_data = load_answer_key(set_id)
    answer_key = key_data.get("answers", {})
    is_official = session.get("last_was_official", key_data.get("official", False))

    responses = session.get("last_responses")
    if responses is None:
        flash("No submitted quiz found yet — take the quiz first.")
        return redirect(url_for("index"))

    questions = quiz["questions"]
    review = []
    section_stats = {}

    for q in questions:
        qid = str(q["id"])
        chosen = responses.get(qid)
        correct_letter = answer_key.get(qid) if is_official else None
        is_correct = bool(chosen and correct_letter and chosen == correct_letter)

        section = q["section"]
        stats = section_stats.setdefault(section, {"total": 0, "correct": 0, "answered": 0})
        stats["total"] += 1
        if chosen:
            stats["answered"] += 1
        if is_correct:
            stats["correct"] += 1

        review.append(
            {
                "id": q["id"],
                "section": section,
                "question": q["question"],
                "options": q["options"],
                "figures": q.get("figures", []),
                "has_figure_reference": q.get("has_figure_reference", False),
                "chosen": chosen,
                "correct_letter": correct_letter,
                "is_correct": is_correct,
            }
        )

    elapsed_seconds = session.get("last_elapsed_seconds")
    elapsed_str = None
    if elapsed_seconds is not None:
        minutes, seconds = divmod(elapsed_seconds, 60)
        elapsed_str = f"{minutes} min {seconds} s"

    return render_template(
        "results.html",
        quiz=quiz,
        set_id=set_id,
        review=review,
        section_stats=section_stats,
        answered_count=session.get("last_answered_count", 0),
        correct_count=session.get("last_correct_count", 0),
        total_questions=len(questions),
        is_official=is_official,
        elapsed_str=elapsed_str,
    )


# --------------------------------------------------------------------------
# Routes: manage which year/set is active
# --------------------------------------------------------------------------
@app.route("/sets")
def sets_view():
    index_data = load_index()
    active_id = get_active_set_id()
    sets_info = []
    for set_id, meta in index_data["sets"].items():
        quiz = load_quiz(set_id)
        key = load_answer_key(set_id)
        sets_info.append(
            {
                "id": set_id,
                "meta": meta,
                "num_questions": len(quiz["questions"]),
                "has_answer_key": key.get("official", False),
                "num_figures": sum(len(q.get("figures", [])) for q in quiz["questions"]),
                "figures_extracted": bool(quiz["questions"]) and "figures" in quiz["questions"][0],
            }
        )
    sets_info.sort(key=lambda x: str(x["meta"].get("year", "")), reverse=True)
    return render_template(
        "sets.html", sets_info=sets_info, active_id=active_id,
        preload=PRELOAD, archive_page=ARCHIVE_PAGE, archive_count=len(ARCHIVE_EXAMS),
    )


@app.route("/sets/select/<set_id>", methods=["POST"])
def select_set(set_id):
    index_data = load_index()
    if set_id not in index_data["sets"]:
        flash("Unknown question set.")
        return redirect(url_for("sets_view"))
    session["active_set"] = set_id
    index_data["active"] = set_id
    save_index(index_data)
    flash(f"Active set switched to {index_data['sets'][set_id]['label']}.")
    return redirect(url_for("index"))


@app.route("/sets/<set_id>/figures", methods=["POST"])
def reextract_figures(set_id):
    if set_id not in load_index()["sets"]:
        abort(404)
    try:
        n = extract_set_figures(set_id)
        flash(f"Joonised uuesti eraldatud: {n} pilti.")
    except Exception as exc:
        flash(f"Jooniste eraldamine ebaõnnestus: {exc}")
    return redirect(url_for("sets_view"))


@app.route("/figures/<set_id>/<path:filename>")
def figure_file(set_id, filename):
    if set_id not in load_index()["sets"]:
        abort(404)
    return send_from_directory(set_dir(set_id) / "figures", filename)


# --------------------------------------------------------------------------
# Routes: import a new year's questions PDF from a URL
# --------------------------------------------------------------------------
class ImportFailed(Exception):
    pass


DATA_LOCK = threading.RLock()  # index.json is also written by the preload thread


def max_question_number(questions):
    return max((int(q["id"]) for q in questions), default=0)


def import_answer_key(set_id, answer_key_url, num_questions):
    """Download + parse an answer-key PDF and store it. Returns #answers."""
    local_key_pdf = download_pdf(answer_key_url, IMPORTS_TMP_DIR)
    key_text = question_parser.extract_text_from_pdf(local_key_pdf)
    answers = answer_key_parser.parse_answer_key_text(key_text, num_questions=num_questions)
    if not answers:
        raise ImportFailed("vastuste PDF-ist ei leitud ühtegi vastust")
    save_answer_key(set_id, {"official": True, "source": answer_key_url, "answers": answers})
    with DATA_LOCK:
        index_data = load_index()
        if set_id in index_data["sets"]:
            index_data["sets"][set_id]["answer_key_source_url"] = answer_key_url
            save_index(index_data)
    return len(answers)


def import_exam(year_label, questions_url, answer_key_url=None, set_id=None, make_active=False):
    """
    Download, parse and store one exam (questions, figures, answer key).
    Returns (set_id, num_questions, [notes]). Raises ImportFailed.
    """
    set_id = set_id or slugify_set_id(year_label)
    notes = []
    try:
        local_pdf = download_pdf(questions_url, IMPORTS_TMP_DIR)
        full_text = question_parser.extract_text_from_pdf(local_pdf)
        questions = question_parser.parse_full_text(full_text)
    except DownloadError as exc:
        raise ImportFailed(f"küsimuste PDF-i allalaadimine ebaõnnestus: {exc}")
    except SystemExit as exc:
        raise ImportFailed(f"küsimuste PDF-i ei õnnestunud lugeda: {exc}")
    if not questions:
        raise ImportFailed("PDF-ist ei leitud ühtegi küsimust (teistsugune ülesehitus?)")

    question_set = question_parser.build_question_set(
        questions,
        source_url=questions_url,
        title=f"Eesti koolinoorte bioloogiaolümpiaad — Piirkonnavoor ({year_label}, gümnaasium)",
    )
    set_dir(set_id).mkdir(parents=True, exist_ok=True)
    try:
        figures = figure_extractor.extract_figures(local_pdf, set_dir(set_id) / "figures")
    except Exception as exc:
        figures = {}
        notes.append(f"joonised jäid eraldamata: {exc}")
    figure_extractor.attach_figures_to_question_set(question_set, figures)
    save_quiz(set_id, question_set)
    if not (set_dir(set_id) / "answer_key.json").exists():
        save_answer_key(set_id, {"official": False, "source": None, "answers": {}})

    with DATA_LOCK:
        index_data = load_index()
        index_data["sets"][set_id] = {
            "label": f"{year_label} — Piirkonnavoor, gümnaasium",
            "year": year_label,
            "questions_source_url": questions_url,
            "answer_key_source_url": None,
        }
        if make_active:
            index_data["active"] = set_id
        save_index(index_data)

    if answer_key_url:
        try:
            n = import_answer_key(set_id, answer_key_url, max_question_number(questions))
            if n < len(questions):
                notes.append(f"vastuste võtmest leiti {n}/{len(questions)} vastust — kontrolli käsitsi")
        except (DownloadError, ImportFailed) as exc:
            notes.append(f"vastuste võti jäi importimata: {exc}")
    return set_id, len(questions), notes


@app.route("/import", methods=["GET", "POST"])
def import_set():
    if request.method == "POST":
        year_label = request.form.get("year_label", "").strip()
        questions_url = request.form.get("questions_pdf_url", "").strip()
        answer_key_url = request.form.get("answer_key_pdf_url", "").strip()

        if not year_label:
            flash("Please give this set a short label, e.g. '2024/25'.")
            return redirect(url_for("import_set"))
        if not questions_url:
            flash("A link to the questions PDF is required.")
            return redirect(url_for("import_set"))
        try:
            set_id, n, notes = import_exam(year_label, questions_url, answer_key_url or None,
                                           make_active=True)
        except ImportFailed as exc:
            flash(f"Import ebaõnnestus: {exc}")
            return redirect(url_for("import_set"))
        session["active_set"] = set_id
        flash(f"Imporditud {n} küsimust ({year_label})." + "".join(f" NB: {x}." for x in notes))
        return redirect(url_for("sets_view"))

    return render_template("import.html", archive_page=ARCHIVE_PAGE)


# --------------------------------------------------------------------------
# Preloading the built-in archive (archive.py) in a background thread
# --------------------------------------------------------------------------
PRELOAD = {"running": False, "started": False, "done": 0, "total": len(ARCHIVE_EXAMS),
           "current": None, "log": []}


def _find_set_for(exam, index_data):
    for sid, meta in index_data["sets"].items():
        if meta.get("questions_source_url") == exam["questions_url"]:
            return sid
    sid = slugify_set_id(exam["year"])
    return sid if sid in index_data["sets"] else None


def preload_archive():
    """Import every archive exam that is missing, and fill in what's missing
    (answer key, figures, year label) for exams that are already there."""
    PRELOAD.update(running=True, done=0, log=[])
    try:
        for exam in ARCHIVE_EXAMS:
            year = exam["year"]
            PRELOAD["current"] = year
            try:
                with DATA_LOCK:
                    index_data = load_index()
                    sid = _find_set_for(exam, index_data)
                if sid is None:
                    sid, n, notes = import_exam(year, exam["questions_url"], exam["answers_url"])
                    PRELOAD["log"].append({"year": year, "ok": True,
                                           "msg": f"{n} küsimust imporditud" + "".join(f"; {x}" for x in notes)})
                    continue

                fixed = []
                with DATA_LOCK:
                    index_data = load_index()
                    meta = index_data["sets"][sid]
                    if meta.get("year") != year:  # e.g. old label "24"
                        meta["year"] = year
                        meta["label"] = f"{year} — Piirkonnavoor, gümnaasium"
                        save_index(index_data)
                        fixed.append("nimi parandatud")
                quiz = load_quiz(sid)
                if quiz.get("parser_version", 1) < question_parser.PARSER_VERSION:
                    _, n, notes = import_exam(year, exam["questions_url"], exam["answers_url"], set_id=sid)
                    fixed.append(f"uue parseriga uuesti loetud ({n} küsimust)" + "".join(f"; {x}" for x in notes))
                    quiz = load_quiz(sid)
                if not load_answer_key(sid).get("official") and exam.get("answers_url"):
                    n = import_answer_key(sid, exam["answers_url"], max_question_number(quiz["questions"]))
                    fixed.append(f"vastuste võti lisatud ({n})")
                if quiz["questions"] and "figures" not in quiz["questions"][0]:
                    n = extract_set_figures(sid)
                    fixed.append(f"{n} joonist")
                PRELOAD["log"].append({"year": year, "ok": True,
                                       "msg": "olemas" + (": " + ", ".join(fixed) if fixed else "")})
            except Exception as exc:  # keep going with the other years
                PRELOAD["log"].append({"year": year, "ok": False, "msg": str(exc)})
            finally:
                PRELOAD["done"] += 1
        reparse_other_sets()
    finally:
        PRELOAD.update(running=False, current=None)


def reparse_other_sets():
    """Sets imported by hand (not in archive.py) also get re-parsed when the
    parser has improved, keeping their answer key."""
    archive_urls = {e["questions_url"] for e in ARCHIVE_EXAMS}
    for sid, meta in list(load_index()["sets"].items()):
        url = meta.get("questions_source_url")
        if not url or url in archive_urls:
            continue
        try:
            if load_quiz(sid).get("parser_version", 1) >= question_parser.PARSER_VERSION:
                continue
            _, n, _ = import_exam(meta.get("year") or sid, url, meta.get("answer_key_source_url"), set_id=sid)
            PRELOAD["log"].append({"year": meta.get("year") or sid, "ok": True,
                                   "msg": f"uue parseriga uuesti loetud ({n} küsimust)"})
        except Exception as exc:
            PRELOAD["log"].append({"year": meta.get("year") or sid, "ok": False, "msg": str(exc)})


def start_preload():
    if PRELOAD["running"]:
        return False
    PRELOAD["started"] = True
    PRELOAD["running"] = True
    threading.Thread(target=preload_archive, daemon=True, name="archive-preload").start()
    return True


def archive_missing():
    """Years that still need work: not imported, no answer key, or parsed
    with an older parser version."""
    index_data = load_index()
    missing = []
    for exam in ARCHIVE_EXAMS:
        sid = _find_set_for(exam, index_data)
        if (sid is None or not load_answer_key(sid).get("official")
                or load_quiz(sid).get("parser_version", 1) < question_parser.PARSER_VERSION):
            missing.append(exam["year"])
    for sid, meta in index_data["sets"].items():
        if meta.get("questions_source_url") and \
                load_quiz(sid).get("parser_version", 1) < question_parser.PARSER_VERSION:
            missing.append(meta.get("year") or sid)
    return list(dict.fromkeys(missing))


@app.before_request
def _auto_preload():
    # Once per app start: fetch whatever is missing from the archive
    if not PRELOAD["started"]:
        PRELOAD["started"] = True
        if archive_missing():
            start_preload()


@app.route("/api/preload-status")
def preload_status():
    return jsonify({k: PRELOAD[k] for k in ("running", "done", "total", "current", "log")})


@app.route("/archive/preload", methods=["POST"])
def archive_preload():
    if start_preload():
        flash("Laen arhiivist puuduvaid töid… see võtab mõne minuti.")
    return redirect(url_for("sets_view"))


# --------------------------------------------------------------------------
# Routes: answer key management for the active set
# --------------------------------------------------------------------------
@app.route("/answer-key", methods=["GET", "POST"])
def answer_key_admin():
    """
    Manual answer-key editor for the currently active set, plus a shortcut
    to import an official key PDF straight from a URL.
    """
    active_id = get_active_set_id()
    if not active_id:
        return redirect(url_for("import_set"))

    quiz = load_quiz(active_id)
    key_data = load_answer_key(active_id)
    index_data = load_index()

    if request.method == "POST":
        action = request.form.get("action", "manual")

        if action == "import_url":
            answer_key_url = request.form.get("answer_key_pdf_url", "").strip()
            if not answer_key_url:
                flash("Please provide a link to the official answer-key PDF.")
                return redirect(url_for("answer_key_admin"))
            try:
                local_key_pdf = download_pdf(answer_key_url, IMPORTS_TMP_DIR)
                key_text = question_parser.extract_text_from_pdf(local_key_pdf)
                answers = answer_key_parser.parse_answer_key_text(
                    key_text, num_questions=max_question_number(quiz["questions"])
                )
            except DownloadError as exc:
                flash(f"Could not fetch the answer-key PDF: {exc}")
                return redirect(url_for("answer_key_admin"))

            if not answers:
                flash(
                    "Could not find any answers in that PDF. You can still "
                    "enter them manually below."
                )
                return redirect(url_for("answer_key_admin"))

            key_data = {
                "official": True,
                "source": answer_key_url,
                "answers": answers,
            }
            save_answer_key(active_id, key_data)
            index_data["sets"][active_id]["answer_key_source_url"] = answer_key_url
            save_index(index_data)

            msg = f"Imported {len(answers)} of {len(quiz['questions'])} answers from the URL."
            if len(answers) < len(quiz["questions"]):
                msg += " Some are missing — double-check / fill them in below."
            flash(msg)
            return redirect(url_for("answer_key_admin"))

        # Manual entry (action == "manual")
        new_answers = {}
        for q in quiz["questions"]:
            qid = str(q["id"])
            val = request.form.get(f"key_{qid}", "").strip().upper()
            if re.fullmatch(r"[A-J]", val):
                new_answers[qid] = val
        key_data = {
            "official": bool(new_answers),
            "source": request.form.get("source_note", "").strip() or None,
            "answers": new_answers,
        }
        save_answer_key(active_id, key_data)
        flash("Answer key saved.")
        return redirect(url_for("answer_key_admin"))

    for q in quiz["questions"]:
        q["letters"] = sorted(set(q.get("options", {})) | {"A", "B", "C", "D", "E"})
    return render_template(
        "answer_key_admin.html",
        quiz=quiz,
        key_data=key_data,
        active_meta=index_data["sets"][active_id],
    )


# --------------------------------------------------------------------------
# "Teemade kaupa" — train one topic with questions pooled from all exams
# --------------------------------------------------------------------------
def set_label(set_id, meta):
    """Short human label for an exam, e.g. "2024/25"."""
    year = str(meta.get("year") or set_id)
    if "/" in year:
        return year
    m = re.search(r"(20\d\d)_(\d\d)", meta.get("questions_source_url") or "")
    return f"{m.group(1)}/{m.group(2)}" if m else year


def build_question_pool():
    """
    Every question of every imported exam, tagged with its topic.
    Returns (groups, topic_info, warnings, set_labels) where `groups` is a list
    of question groups that must stay together (see topics.group_linked).
    """
    index_data = load_index()
    groups, warnings, set_labels = [], [], {}
    ordered_sets = sorted(index_data["sets"].items(), key=lambda kv: str(kv[1].get("year", "")), reverse=True)
    for set_id, meta in ordered_sets:
        try:
            quiz = load_quiz(set_id)
        except (OSError, ValueError):
            continue
        set_labels[set_id] = set_label(set_id, meta)
        key = load_answer_key(set_id)
        answers = key.get("answers", {}) if key.get("official") else {}
        qs = quiz["questions"]
        warnings += [f"{set_labels[set_id]}: {w}" for w in topics.tag_questions(qs)]
        for q in qs:
            q["set_id"] = set_id
            q["has_key"] = str(q["id"]) in answers
        groups += topics.group_linked(qs)

    topic_info = {}
    for g in groups:
        first = g[0]
        info = topic_info.setdefault(first["topic"], {
            "key": first["topic"], "name": first["topic_name"], "total": 0,
            "with_key": 0, "per_set": {}, "section_names": set(),
        })
        for q in g:
            info["total"] += 1
            info["with_key"] += 1 if q["has_key"] else 0
            info["per_set"][q["set_id"]] = info["per_set"].get(q["set_id"], 0) + 1
            info["section_names"].add(q.get("section", ""))
    ordered = sorted(
        topic_info.values(), key=lambda t: (topics.TOPIC_ORDER.get(t["key"], 99), t["name"])
    )
    return groups, ordered, warnings, set_labels


def load_training_questions(items):
    """[(set_id, qid), ...] -> list of question dicts (with set_id, topic, figures)."""
    cache = {}
    out = []
    for set_id, qid in items:
        if set_id not in cache:
            try:
                quiz = load_quiz(set_id)
            except OSError:
                cache[set_id] = {}
                continue
            topics.tag_questions(quiz["questions"])
            cache[set_id] = {int(q["id"]): q for q in quiz["questions"]}
        q = cache[set_id].get(int(qid))
        if q:
            out.append(dict(q, set_id=set_id))
    # Mark questions that continue the previous one ("eelmise küsimuse ...")
    for i, q in enumerate(out):
        prev = out[i - 1] if i else None
        q["linked_prev"] = bool(
            prev and prev["set_id"] == q["set_id"]
            and int(prev["id"]) == int(q["id"]) - 1 and topics.refers_to_previous(q)
        )
    return out


@app.route("/train")
def train_view():
    groups, topic_list, warnings, set_labels = build_question_pool()
    return render_template(
        "train.html",
        topic_list=topic_list,
        warnings=warnings,
        set_labels=set_labels,
        total=sum(len(g) for g in groups),
        last=session.get("train_last_choice", {}),
    )


TRAINING_DIR = DATA_DIR / "training"


def _training_path(tid):
    return TRAINING_DIR / f"{tid}.json" if tid and re.fullmatch(r"[0-9a-f]{32}", tid) else None


def get_training():
    """The current training round. Kept in data/training/<id>.json because a
    long round (hundreds of questions) does not fit in the session cookie."""
    path = _training_path(session.get("train_id"))
    if not path or not path.exists():
        return None
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_training(train):
    TRAINING_DIR.mkdir(parents=True, exist_ok=True)
    tid = train.setdefault("id", uuid.uuid4().hex)
    with _training_path(tid).open("w", encoding="utf-8") as f:
        json.dump(train, f, ensure_ascii=False)
    session["train_id"] = tid
    # tidy up rounds older than 30 days
    cutoff = time.time() - 30 * 86400
    for old in TRAINING_DIR.glob("*.json"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass


def _start_training(items, choice):
    choice = {k: v for k, v in choice.items() if k not in ("id", "items", "started_at", "result")}
    save_training({"items": items, "started_at": time.time(), **choice})
    return redirect(url_for("train_quiz"))


@app.route("/train/start", methods=["POST"])
def train_start():
    chosen_topics = request.form.getlist("topics")
    chosen_sets = request.form.getlist("sets")
    keyed_only = bool(request.form.get("keyed_only"))
    instant = bool(request.form.get("instant"))
    try:
        count = max(1, int(request.form.get("count") or 0))
    except ValueError:
        count = 50

    if not chosen_topics:
        flash("Vali vähemalt üks teema.")
        return redirect(url_for("train_view"))

    groups, _, _, _ = build_question_pool()
    pool = [
        g for g in groups
        if g[0]["topic"] in chosen_topics
        and (not chosen_sets or g[0]["set_id"] in chosen_sets)
        and (not keyed_only or all(q["has_key"] for q in g))
    ]
    if not pool:
        flash("Valitud teemadel ja aastakäikudel pole ühtegi küsimust.")
        return redirect(url_for("train_view"))

    random.shuffle(pool)
    items = []
    for g in pool:
        if len(items) >= count:
            break
        items += [[q["set_id"], int(q["id"])] for q in g]

    available = sum(len(g) for g in pool)
    if count > available:
        flash(f"Valitud teemadel on kokku {available} küsimust — kasutan kõiki (segatud järjekorras).")

    # Pictures: make sure every exam used here has had its figures extracted
    for set_id in {sid for sid, _ in items}:
        ensure_figures(set_id, load_quiz(set_id))

    choice = {"topics": chosen_topics, "sets": chosen_sets, "count": count,
              "keyed_only": keyed_only, "instant": instant}
    session["train_last_choice"] = choice
    return _start_training(items, choice)


@app.route("/train/quiz")
def train_quiz():
    train = get_training()
    if not train:
        return redirect(url_for("train_view"))
    questions = load_training_questions(train["items"])
    answer_keys = {sid: load_answer_key(sid) for sid in {q["set_id"] for q in questions}}
    for q in questions:
        key = answer_keys[q["set_id"]]
        q["correct"] = key.get("answers", {}).get(str(q["id"])) if key.get("official") else None
    _, _, _, set_labels = build_question_pool()
    topic_names = sorted({q["topic_name"] for q in questions},
                         key=lambda n: [t[1] for t in topics.TOPICS].index(n) if n in topics.TOPIC_NAMES.values() else 99)
    return render_template(
        "train_quiz.html",
        questions=questions,
        set_labels=set_labels,
        topic_names=topic_names,
        instant=train.get("instant", False),
    )


@app.route("/train/submit", methods=["POST"])
def train_submit():
    train = get_training()
    if not train:
        return redirect(url_for("train_view"))
    responses = [request.form.get(f"a_{i}") for i in range(len(train["items"]))]
    started = train.get("started_at")
    train["result"] = {
        "responses": responses,
        "elapsed": int(time.time() - started) if started else None,
    }
    save_training(train)
    return redirect(url_for("train_results"))


def _grade_training():
    train = get_training()
    result = train.get("result") if train else None
    if not train or not result:
        return None
    questions = load_training_questions(train["items"])
    keys = {sid: load_answer_key(sid) for sid in {q["set_id"] for q in questions}}
    review, stats = [], {}
    for i, q in enumerate(questions):
        key = keys[q["set_id"]]
        correct = key.get("answers", {}).get(str(q["id"])) if key.get("official") else None
        chosen = result["responses"][i] if i < len(result["responses"]) else None
        st = stats.setdefault(q["topic_name"], {"total": 0, "graded": 0, "correct": 0, "answered": 0})
        st["total"] += 1
        st["answered"] += 1 if chosen else 0
        if correct:
            st["graded"] += 1
            st["correct"] += 1 if chosen == correct else 0
        review.append(dict(q, chosen=chosen, correct_letter=correct,
                           is_correct=bool(correct and chosen == correct)))
    return review, stats, result


@app.route("/train/results")
def train_results():
    graded = _grade_training()
    if not graded:
        flash("Treeningut pole veel esitatud.")
        return redirect(url_for("train_view"))
    review, stats, result = graded
    _, _, _, set_labels = build_question_pool()
    elapsed = result.get("elapsed")
    graded_total = sum(s["graded"] for s in stats.values())
    return render_template(
        "train_results.html",
        review=review,
        stats=stats,
        set_labels=set_labels,
        total=len(review),
        answered=sum(s["answered"] for s in stats.values()),
        graded_total=graded_total,
        correct=sum(s["correct"] for s in stats.values()),
        num_wrong=sum(1 for r in review if r["correct_letter"] and not r["is_correct"]),
        elapsed_str=f"{elapsed // 60} min {elapsed % 60} s" if elapsed is not None else None,
    )


@app.route("/train/retry", methods=["POST"])
def train_retry():
    """New round with only the questions answered wrong / left blank."""
    graded = _grade_training()
    if not graded:
        return redirect(url_for("train_view"))
    review, _, _ = graded
    wrong = [r for r in review if r["correct_letter"] and not r["is_correct"]]
    if not wrong:
        flash("Valesti vastatud küsimusi pole — tubli!")
        return redirect(url_for("train_results"))
    # Keep linked questions together: a question that continues the previous
    # one ("eelmise küsimuse ...") brings that question along, in order.
    groups = []
    for r in wrong:
        group = [[r["set_id"], int(r["id"])]]
        if r.get("linked_prev"):
            group.insert(0, [r["set_id"], int(r["id"]) - 1])
        groups.append(group)
    random.shuffle(groups)
    items, seen = [], set()
    for g in groups:
        for it in g:
            if tuple(it) not in seen:
                seen.add(tuple(it))
                items.append(it)
    return _start_training(items, get_training() or {})


# --------------------------------------------------------------------------
# "Minu sõnad" — personal list of words/terms the student doesn't know yet
# --------------------------------------------------------------------------
def load_vocab():
    if not VOCAB_PATH.exists():
        return {"words": []}
    with VOCAB_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_vocab(vocab):
    VOCAB_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = VOCAB_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(vocab, f, ensure_ascii=False, indent=2)
    tmp.replace(VOCAB_PATH)


def _clean_term(text):
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return text.strip(" .,;:!?()[]{}\"'«»„“”")[:120]


@app.route("/api/words", methods=["GET"])
def api_words_list():
    return jsonify(load_vocab()["words"])


@app.route("/api/words", methods=["POST"])
def api_words_add():
    data = request.get_json(silent=True) or {}
    term = _clean_term(data.get("term"))
    if not term:
        return jsonify({"error": "Tühi sõna"}), 400

    context = {
        "set_id": data.get("set_id"),
        "question_id": data.get("question_id"),
        "snippet": re.sub(r"\s+", " ", data.get("context") or "").strip()[:400],
    }
    vocab = load_vocab()
    for w in vocab["words"]:
        if w["term"].lower() == term.lower():
            if context["question_id"] and not any(
                c.get("set_id") == context["set_id"] and c.get("question_id") == context["question_id"]
                for c in w["contexts"]
            ):
                w["contexts"].append(context)
            w["learned"] = False
            save_vocab(vocab)
            return jsonify({"word": w, "existed": True})

    word = {
        "id": uuid.uuid4().hex[:10],
        "term": term,
        "note": "",
        "learned": False,
        "added_at": datetime.now().isoformat(timespec="seconds"),
        "contexts": [context] if context["question_id"] or context["snippet"] else [],
    }
    vocab["words"].append(word)
    save_vocab(vocab)
    return jsonify({"word": word, "existed": False}), 201


@app.route("/api/words/<word_id>", methods=["PATCH"])
def api_words_update(word_id):
    data = request.get_json(silent=True) or {}
    vocab = load_vocab()
    for w in vocab["words"]:
        if w["id"] == word_id:
            if "note" in data:
                w["note"] = str(data["note"])[:2000]
            if "learned" in data:
                w["learned"] = bool(data["learned"])
            save_vocab(vocab)
            return jsonify(w)
    return jsonify({"error": "not found"}), 404


@app.route("/api/words/<word_id>", methods=["DELETE"])
def api_words_delete(word_id):
    vocab = load_vocab()
    before = len(vocab["words"])
    vocab["words"] = [w for w in vocab["words"] if w["id"] != word_id]
    if len(vocab["words"]) == before:
        return jsonify({"error": "not found"}), 404
    save_vocab(vocab)
    return jsonify({"ok": True})


@app.route("/words")
def words_view():
    vocab = load_vocab()
    index_data = load_index()
    set_labels = {sid: meta.get("year", sid) for sid, meta in index_data["sets"].items()}
    words = sorted(vocab["words"], key=lambda w: (w["learned"], w["term"].lower()))
    return render_template(
        "words.html",
        words=words,
        set_labels=set_labels,
        num_open=sum(1 for w in words if not w["learned"]),
    )


@app.context_processor
def inject_preload():
    return {"preload_running": PRELOAD["running"]}


@app.context_processor
def inject_vocab_count():
    try:
        n = sum(1 for w in load_vocab()["words"] if not w["learned"])
    except Exception:
        n = 0
    return {"vocab_open_count": n}


if __name__ == "__main__":
    app.run(debug=True)
