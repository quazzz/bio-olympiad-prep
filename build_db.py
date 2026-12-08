"""
build_db.py
===========
Downloads every exam listed in archive.py (question + answer PDFs), parses
them, renders the pictures and stores it all in the database:

* with DATABASE_URL set -> straight into Supabase/Postgres
* without it (or with --local) -> into data/content.db

    python build_db.py            # add what's missing / outdated
    python build_db.py --force    # re-import every exam from scratch
    python build_db.py --local    # build data/content.db even if DATABASE_URL is set

Takes a few minutes. Safe to run again any time.
"""

import argparse
import os
import sys

import parser as question_parser
import storage
from archive import ARCHIVE_EXAMS


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="re-import all exams")
    ap.add_argument("--local", action="store_true", help="build data/content.db, ignore DATABASE_URL")
    args = ap.parse_args()
    if args.local:
        os.environ.pop("DATABASE_URL", None)
    try:
        print(f"Database: {storage.backend_name()}")
        storage.init()
    except storage.DatabaseConfigError as exc:
        sys.exit(f"\nProblem with DATABASE_URL:\n{exc}")
    except Exception as exc:
        sys.exit(f"\nCould not connect to the database: {exc}\n"
                 f"{storage.explain_connection_error(exc)}")

    import app as webapp  # reuses the app's import logic

    if args.force:
        for exam in ARCHIVE_EXAMS:
            year = exam["year"]
            print(f"{year}: importing...", flush=True)
            sid = webapp._find_set_for(exam, storage.load_index())
            try:
                _, n, notes = webapp.import_exam(year, exam["questions_url"], exam["answers_url"], set_id=sid)
                print(f"  {n} questions" + "".join(f"; {x}" for x in notes))
            except Exception as exc:
                print(f"  FAILED: {exc}")
    else:
        print("Importing missing / outdated exams from the archive...", flush=True)
        webapp.preload_archive()
        for entry in webapp.PRELOAD["log"]:
            print(f"  {'OK ' if entry['ok'] else 'FAIL'} {entry['year']}: {entry['msg']}")

    print("\nDatabase now contains:")
    failed = False
    for sid, meta in storage.load_index()["sets"].items():
        quiz = storage.load_quiz(sid)
        key = storage.load_answer_key(sid)
        nfig = sum(len(q.get("figures", [])) for q in quiz["questions"])
        ok = len(quiz["questions"]) >= 45 and len(key["answers"]) >= 45
        failed |= not ok
        print(f"  {'✓' if ok else '!'} {meta['year']:8} {len(quiz['questions']):3} questions, "
              f"{len(key['answers']):3} answers, {nfig:3} pictures, parser v{quiz['parser_version']}")
    missing = [e["year"] for e in ARCHIVE_EXAMS if webapp._find_set_for(e, storage.load_index()) is None]
    if missing:
        print("  missing:", ", ".join(missing))
        failed = True
    if failed:
        print("\nSome exams are missing or incomplete (see above). Run again to retry.")
    elif storage.database_url():
        print("\nAll exams are now in Supabase.")
    else:
        print(f"\n{storage.CONTENT_DB} — commit it, or copy it to Supabase with `python push_db.py`.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
