"""
push_db.py
==========
Copies ALL exams (years, questions, answer keys, pictures) from your local
data/content.db into the Postgres/Supabase database given by DATABASE_URL.
Visitors' word lists are not touched.

    # Windows PowerShell
    $env:DATABASE_URL = "postgresql://postgres.xxxx:PASSWORD@aws-0-eu-central-1.pooler.supabase.com:5432/postgres"
    python build_db.py --local     # 1. build/refresh data/content.db
    python push_db.py              # 2. copy everything into Supabase

Safe to run again: each year is replaced as a whole.
"""

import os
import sys

import storage


def main():
    try:
        url = storage.database_url()
    except storage.DatabaseConfigError as exc:
        sys.exit(f"Problem with DATABASE_URL:\n{exc}")
    if not url:
        sys.exit("Set DATABASE_URL to your Supabase connection string first (see README).")
    if not storage.CONTENT_DB.exists():
        sys.exit(f"{storage.CONTENT_DB} not found — run `python build_db.py --local` first.")

    src = storage.Database("sqlite", storage.CONTENT_DB)
    dst = storage.Database("postgres", url)
    print("Creating tables in Supabase (schema 'bioprep') if needed...")
    try:
        dst.create_tables(storage.CONTENT_TABLES)
    except Exception as exc:
        sys.exit(f"Could not connect to the database: {exc}\n{storage.explain_connection_error(exc)}")
    dst.create_tables(storage.USER_TABLES)

    print("Copying exams...")
    for year, nq, na, nf in storage.copy_content(src, dst):
        print(f"  {year:8} {nq:3} questions, {na:3} answers, {nf:3} pictures")

    n = dst.one("SELECT COUNT(*) AS n FROM {p}questions")["n"]
    print(f"\nDone. Supabase now holds {n} questions in total.")


if __name__ == "__main__":
    main()
