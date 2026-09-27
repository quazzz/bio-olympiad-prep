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

Run:
    pip install -r requirements.txt --break-system-packages
    python app.py
Then open http://127.0.0.1:5000
"""

import json
import re
import time
from pathlib import Path

from flask import Flask, render_template, request, redirect, url_for, session, flash

import parser as question_parser
import answer_key_parser
from downloader import download_pdf, DownloadError

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
SETS_DIR = DATA_DIR / "sets"
INDEX_PATH = SETS_DIR / "index.json"
IMPORTS_TMP_DIR = DATA_DIR / "imports_tmp"

app = Flask(__name__)
app.secret_key = "dev-secret-key-change-me"  # fine for local/personal use


# --------------------------------------------------------------------------
# Set index / storage helpers
# --------------------------------------------------------------------------
def load_index():
    with INDEX_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def save_index(index_data):
    with INDEX_PATH.open("w", encoding="utf-8") as f:
        json.dump(index_data, f, ensure_ascii=False, indent=2)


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
    quiz = load_quiz(active_id)
    sections = ordered_sections(quiz["questions"])
    session["quiz_started_at"] = time.time()
    return render_template(
        "quiz.html",
        quiz=quiz,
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
            }
        )
    return render_template("sets.html", sets_info=sets_info, active_id=active_id)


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


# --------------------------------------------------------------------------
# Routes: import a new year's questions PDF from a URL
# --------------------------------------------------------------------------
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

        set_id = slugify_set_id(year_label)

        # --- Download + parse the questions PDF ---
        try:
            local_pdf = download_pdf(questions_url, IMPORTS_TMP_DIR)
            full_text = question_parser.extract_text_from_pdf(local_pdf)
            questions = question_parser.parse_full_text(full_text)
        except DownloadError as exc:
            flash(f"Could not fetch the questions PDF: {exc}")
            return redirect(url_for("import_set"))
        except SystemExit as exc:
            flash(f"Could not parse the questions PDF: {exc}")
            return redirect(url_for("import_set"))

        if not questions:
            flash(
                "No questions could be found in that PDF. It may use a "
                "different layout than expected — check parser.py."
            )
            return redirect(url_for("import_set"))

        question_set = question_parser.build_question_set(
            questions,
            source_url=questions_url,
            title=f"Eesti koolinoorte bioloogiaolümpiaad — Piirkonnavoor ({year_label}, gümnaasium)",
        )

        set_dir(set_id).mkdir(parents=True, exist_ok=True)
        with (set_dir(set_id) / "questions.json").open("w", encoding="utf-8") as f:
            json.dump(question_set, f, ensure_ascii=False, indent=2)

        # --- Optionally download + parse the answer key too ---
        key_result_msg = ""
        answer_key_source = None
        answers = {}
        if answer_key_url:
            try:
                local_key_pdf = download_pdf(answer_key_url, IMPORTS_TMP_DIR)
                key_text = question_parser.extract_text_from_pdf(local_key_pdf)
                answers = answer_key_parser.parse_answer_key_text(
                    key_text, num_questions=len(questions)
                )
                answer_key_source = answer_key_url
                if len(answers) < len(questions):
                    key_result_msg = (
                        f" Warning: only found {len(answers)} of "
                        f"{len(questions)} answers in the key PDF — check it manually."
                    )
                else:
                    key_result_msg = f" Answer key imported ({len(answers)} answers)."
            except DownloadError as exc:
                key_result_msg = f" (Answer key not imported: {exc})"

        save_answer_key(
            set_id,
            {
                "official": bool(answers),
                "source": answer_key_source,
                "answers": answers,
            },
        )

        # --- Register the set in the index and make it active ---
        index_data = load_index()
        index_data["sets"][set_id] = {
            "label": f"{year_label} — Piirkonnavoor, gümnaasium",
            "year": year_label,
            "questions_source_url": questions_url,
            "answer_key_source_url": answer_key_source,
        }
        index_data["active"] = set_id
        save_index(index_data)
        session["active_set"] = set_id

        flash(f"Imported {len(questions)} questions for {year_label}.{key_result_msg}")
        return redirect(url_for("sets_view"))

    return render_template("import.html")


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
                    key_text, num_questions=len(quiz["questions"])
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
            if val in ("A", "B", "C", "D", "E"):
                new_answers[qid] = val
        key_data = {
            "official": bool(new_answers),
            "source": request.form.get("source_note", "").strip() or None,
            "answers": new_answers,
        }
        save_answer_key(active_id, key_data)
        flash("Answer key saved.")
        return redirect(url_for("answer_key_admin"))

    return render_template(
        "answer_key_admin.html",
        quiz=quiz,
        key_data=key_data,
        active_meta=index_data["sets"][active_id],
    )


if __name__ == "__main__":
    app.run(debug=True)
