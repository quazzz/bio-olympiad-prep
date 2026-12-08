"""
storage.py
==========
Where the app keeps its data. Two setups, same code:

* Supabase / any Postgres  (set DATABASE_URL)
    Everything lives in one Postgres database, in its own schema "bioprep":
    the exams (years, questions, answer keys, pictures) AND every visitor's
    word list and training rounds. Nothing is lost when the web server
    restarts or redeploys, and changes made on the admin pages are kept.
    Fill it with:  python build_db.py         (downloads + parses all exams)
               or: python push_db.py          (copies your local data/content.db)

* Local SQLite  (no DATABASE_URL — for development)
    data/content.db      the exams (kept in git)
    instance/users.db    visitors' word lists and training rounds (not in git)

All functions return plain dicts/lists, so the rest of the app doesn't care
which database is used.
"""

import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONTENT_DB = Path(os.environ.get("BIOPREP_CONTENT_DB", BASE_DIR / "data" / "content.db"))
USER_DB = Path(os.environ.get("BIOPREP_USER_DB", BASE_DIR / "instance" / "users.db"))
LEGACY_SETS_DIR = BASE_DIR / "data" / "sets"
PG_SCHEMA = "bioprep"


def _load_dotenv():
    """Read KEY=VALUE lines from a .env file next to the app (if present) into
    the environment, without overriding variables that are already set.
    Keep secrets like DATABASE_URL there; .env is in .gitignore."""
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


class DatabaseConfigError(RuntimeError):
    pass


def explain_connection_error(exc):
    """Human explanation for a failed database connection."""
    url = os.environ.get("DATABASE_URL", "")
    msg = str(exc)
    if re.search(r"@db\.[a-z0-9]+\.supabase\.co", url) and (
            "resolve host" in msg or "getaddrinfo" in msg or "Network is unreachable" in msg):
        return ("This is Supabase's 'Direct connection' address, which only works over IPv6 - "
                "your network (and Render) use IPv4. In Supabase click 'Connect', switch the method "
                "to 'Session pooler' and use that string instead: the user looks like "
                "postgres.<project> and the host ends in pooler.supabase.com.")
    if "password authentication failed" in msg:
        return "Wrong database password in DATABASE_URL (reset it under Project Settings > Database)."
    if "resolve host" in msg or "getaddrinfo" in msg:
        return "The database host name in DATABASE_URL can't be found - check it for typos."
    return "Check the password in DATABASE_URL and that the Supabase project isn't paused."


def database_url():
    url = os.environ.get("DATABASE_URL", "").strip().strip('"').strip("'")
    if not url:
        return ""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if re.match(r"https?://", url):
        raise DatabaseConfigError(
            "DATABASE_URL is the Supabase project web address (" + url + "), but the app needs "
            "the DATABASE connection string. In Supabase: open your project, click 'Connect' "
            "(top of the page), choose 'Session pooler', and copy the string that starts with "
            "postgresql://postgres.<project>:[YOUR-PASSWORD]@...pooler.supabase.com:5432/postgres "
            "- then replace [YOUR-PASSWORD] with your database password."
        )
    if not url.startswith("postgresql://"):
        raise DatabaseConfigError("DATABASE_URL must start with postgresql:// (got: " + url[:40] + "...)")
    if "[YOUR-PASSWORD]" in url or "[YOUR_PASSWORD]" in url:
        raise DatabaseConfigError("Replace [YOUR-PASSWORD] in DATABASE_URL with your Supabase database password.")
    return url


# --------------------------------------------------------------------------
# Schema. "{p}" = table prefix ("bioprep." on Postgres, "" on SQLite),
# "{blob}" / "{float}" = column types that differ between the two.
# --------------------------------------------------------------------------
CONTENT_TABLES = """
CREATE TABLE IF NOT EXISTS {p}sets (
    id TEXT PRIMARY KEY,
    year TEXT NOT NULL,
    label TEXT NOT NULL,
    title TEXT,
    questions_url TEXT,
    answers_url TEXT,
    time_limit_minutes INTEGER DEFAULT 120,
    parser_version INTEGER DEFAULT 1,
    figures_extracted INTEGER DEFAULT 0,
    key_official INTEGER DEFAULT 0,
    key_source TEXT
);
CREATE TABLE IF NOT EXISTS {p}questions (
    set_id TEXT NOT NULL REFERENCES {p}sets(id) ON DELETE CASCADE,
    qid INTEGER NOT NULL,
    section TEXT,
    section_roman TEXT,
    question TEXT NOT NULL,
    options TEXT NOT NULL,
    has_figure_reference INTEGER DEFAULT 0,
    PRIMARY KEY (set_id, qid)
);
CREATE TABLE IF NOT EXISTS {p}answers (
    set_id TEXT NOT NULL REFERENCES {p}sets(id) ON DELETE CASCADE,
    qid INTEGER NOT NULL,
    letter TEXT NOT NULL,
    PRIMARY KEY (set_id, qid)
);
CREATE TABLE IF NOT EXISTS {p}figures (
    set_id TEXT NOT NULL REFERENCES {p}sets(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    qid INTEGER NOT NULL,
    position INTEGER NOT NULL,
    png {blob} NOT NULL,
    PRIMARY KEY (set_id, name)
);
CREATE TABLE IF NOT EXISTS {p}settings (key TEXT PRIMARY KEY, value TEXT);
"""

USER_TABLES = """
CREATE TABLE IF NOT EXISTS {p}words (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    term TEXT NOT NULL,
    note TEXT DEFAULT '',
    learned INTEGER DEFAULT 0,
    added_at TEXT,
    contexts TEXT DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS words_user ON {p}words(user_id);
CREATE TABLE IF NOT EXISTS {p}trainings (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    data TEXT NOT NULL,
    updated_at {float}
);
CREATE INDEX IF NOT EXISTS trainings_updated ON {p}trainings(updated_at);
"""

ALL_TABLES = ("sets", "questions", "answers", "figures", "settings", "words", "trainings")


# --------------------------------------------------------------------------
# Database wrapper: one connection per thread, "?" placeholders everywhere
# --------------------------------------------------------------------------
class Database:
    def __init__(self, kind, target):
        self.kind = kind            # "sqlite" or "postgres"
        self.target = target        # file path or connection URL
        self.prefix = f"{PG_SCHEMA}." if kind == "postgres" else ""
        self._local = threading.local()

    # -- connections -------------------------------------------------------
    def _connect(self):
        if self.kind == "sqlite":
            path = Path(self.target)
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False,
                                   isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            # content.db goes into git -> one self-contained file (no -wal files)
            wal = Path(self.target) != CONTENT_DB
            conn.execute(f"PRAGMA journal_mode = {'WAL' if wal else 'DELETE'}")
            return conn
        import psycopg
        from psycopg.rows import dict_row

        url = self.target
        if "sslmode=" not in url and not re.search(r"@(localhost|127\.0\.0\.1)[:/]", url):
            url += ("&" if "?" in url else "?") + "sslmode=require"
        # prepare_threshold=None: works through Supabase's connection pooler
        return psycopg.connect(url, autocommit=True, row_factory=dict_row,
                               prepare_threshold=None, connect_timeout=15)

    def conn(self):
        c = getattr(self._local, "conn", None)
        if c is None or (self.kind == "postgres" and c.closed):
            c = self._local.conn = self._connect()
            self._local.depth = 0
        return c

    def _drop_conn(self):
        c = getattr(self._local, "conn", None)
        self._local.conn = None
        try:
            if c is not None:
                c.close()
        except Exception:
            pass

    # -- queries -----------------------------------------------------------
    def _sql(self, sql):
        sql = sql.replace("{p}", self.prefix)
        return sql.replace("?", "%s") if self.kind == "postgres" else sql

    def _run(self, sql, params):
        sql = self._sql(sql)
        params = tuple(params)
        if self.kind == "sqlite":
            return self.conn().execute(sql, params)
        try:
            return self.conn().execute(sql, params)
        except Exception as exc:
            # A dropped connection (idle timeout, pooler restart): reconnect
            # once, but never in the middle of a transaction.
            if getattr(self._local, "depth", 0) == 0 and _is_connection_error(exc):
                self._drop_conn()
                return self.conn().execute(sql, params)
            raise

    def all(self, sql, params=()):
        return [dict(r) for r in self._run(sql, params).fetchall()]

    def one(self, sql, params=()):
        r = self._run(sql, params).fetchone()
        return dict(r) if r is not None else None

    def run(self, sql, params=()):
        return self._run(sql, params).rowcount

    def blob(self, data):
        return sqlite3.Binary(data) if self.kind == "sqlite" else bytes(data)

    @contextmanager
    def transaction(self):
        conn = self.conn()
        depth = getattr(self._local, "depth", 0)
        if depth:                      # already inside one
            yield self
            return
        self._local.depth = 1
        try:
            if self.kind == "sqlite":
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield self
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
            else:
                with conn.transaction():
                    yield self
        finally:
            self._local.depth = 0

    def create_tables(self, ddl):
        ddl = ddl.replace("{blob}", "BLOB" if self.kind == "sqlite" else "BYTEA")
        ddl = ddl.replace("{float}", "REAL" if self.kind == "sqlite" else "DOUBLE PRECISION")
        ddl = ddl.replace("{p}", self.prefix)
        conn = self.conn()
        if self.kind == "sqlite":
            conn.executescript(ddl)
            return
        with conn.transaction():
            conn.execute(f"CREATE SCHEMA IF NOT EXISTS {PG_SCHEMA}")
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                conn.execute(stmt)
            # Defence in depth: Supabase's auto-generated web API must never
            # reach these tables (our server connects as the owner, so RLS
            # doesn't affect the app itself).
            for t in ALL_TABLES:
                exists = conn.execute(
                    "SELECT to_regclass(%s) AS r", (f"{PG_SCHEMA}.{t}",)
                ).fetchone()
                if exists and exists["r"]:
                    conn.execute(f"ALTER TABLE {PG_SCHEMA}.{t} ENABLE ROW LEVEL SECURITY")


def _is_connection_error(exc):
    try:
        import psycopg
        return isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError))
    except ImportError:
        return False


_init_lock = threading.Lock()
_content_db = None
_user_db = None


def init():
    """Open the database(s) and create the tables (idempotent)."""
    global _content_db, _user_db
    if _content_db is not None:
        return
    with _init_lock:
        if _content_db is not None:
            return
        url = database_url()
        if url:
            db = Database("postgres", url)
            db.create_tables(CONTENT_TABLES)
            db.create_tables(USER_TABLES)
            content_db = user_db = db
        else:
            content_db = Database("sqlite", CONTENT_DB)
            content_db.create_tables(CONTENT_TABLES)
            user_db = Database("sqlite", USER_DB)
            user_db.create_tables(USER_TABLES)
            if content_db.one("SELECT COUNT(*) AS n FROM sets")["n"] == 0:
                _migrate_legacy_json(content_db)
        _user_db = user_db
        _content_db = content_db


def content():
    init()
    return _content_db


def users():
    init()
    return _user_db


def backend_name():
    return "Supabase/Postgres" if database_url() else "SQLite"


# --------------------------------------------------------------------------
# Sets ("index")
# --------------------------------------------------------------------------
def _meta(row):
    return {
        "label": row["label"],
        "year": row["year"],
        "questions_source_url": row["questions_url"],
        "answer_key_source_url": row["answers_url"],
    }


def load_index():
    """{"active": <default set id>, "sets": {id: meta}} — newest year first."""
    rows = content().all("SELECT * FROM {p}sets ORDER BY year DESC, id")
    sets = {r["id"]: _meta(r) for r in rows}
    active = get_setting("default_set")
    if active not in sets:
        active = next(iter(sets), None)
    return {"active": active, "sets": sets}


def save_index(index_data):
    """Update the year/label/links of existing sets (rows are created by save_quiz)."""
    db = content()
    with db.transaction():
        for sid, m in index_data.get("sets", {}).items():
            db.run(
                "UPDATE {p}sets SET year=?, label=?, questions_url=?, answers_url=? WHERE id=?",
                (m.get("year") or sid, m.get("label") or sid,
                 m.get("questions_source_url"), m.get("answer_key_source_url"), sid),
            )


def upsert_set(set_id, year, label, questions_url=None, answers_url=None):
    content().run(
        """INSERT INTO {p}sets (id, year, label, questions_url, answers_url) VALUES (?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET year=excluded.year, label=excluded.label,
           questions_url=excluded.questions_url,
           answers_url=COALESCE(excluded.answers_url, {p}sets.answers_url)""",
        (set_id, year, label, questions_url, answers_url),
    )


def set_exists(set_id):
    return content().one("SELECT 1 AS x FROM {p}sets WHERE id=?", (set_id,)) is not None


def get_setting(key, default=None):
    row = content().one("SELECT value FROM {p}settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key, value):
    content().run(
        "INSERT INTO {p}settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


# --------------------------------------------------------------------------
# Questions and pictures
# --------------------------------------------------------------------------
def load_quiz(set_id):
    db = content()
    s = db.one("SELECT * FROM {p}sets WHERE id=?", (set_id,))
    if s is None:
        raise FileNotFoundError(f"unknown set {set_id}")
    figs = {}
    for f in db.all("SELECT qid, name FROM {p}figures WHERE set_id=? ORDER BY qid, position", (set_id,)):
        figs.setdefault(f["qid"], []).append(f["name"])
    questions = []
    for q in db.all("SELECT * FROM {p}questions WHERE set_id=? ORDER BY qid", (set_id,)):
        item = {
            "id": q["qid"],
            "section": q["section"],
            "section_roman": q["section_roman"],
            "question": q["question"],
            "options": json.loads(q["options"]),
            "has_figure_reference": bool(q["has_figure_reference"]),
        }
        if s["figures_extracted"]:
            item["figures"] = figs.get(q["qid"], [])
        questions.append(item)
    return {
        "title": s["title"],
        "source_url": s["questions_url"],
        "time_limit_minutes": s["time_limit_minutes"] or 120,
        "parser_version": s["parser_version"] or 1,
        "questions": questions,
    }


def save_quiz(set_id, quiz, year=None, label=None, figure_images=None):
    """
    Store a set's questions (replacing the old ones). `figure_images` is
    {qnum: [(name, png_bytes), ...]}; when given, the set's pictures are
    replaced too.
    """
    db = content()
    with db.transaction():
        row = db.one("SELECT year, label FROM {p}sets WHERE id=?", (set_id,))
        year = year or (row["year"] if row else set_id)
        label = label or (row["label"] if row else year)
        db.run(
            """INSERT INTO {p}sets (id, year, label, title, questions_url, time_limit_minutes, parser_version)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET title=excluded.title, questions_url=excluded.questions_url,
               time_limit_minutes=excluded.time_limit_minutes, parser_version=excluded.parser_version,
               year=excluded.year, label=excluded.label""",
            (set_id, year, label, quiz.get("title"), quiz.get("source_url"),
             quiz.get("time_limit_minutes", 120), quiz.get("parser_version", 1)),
        )
        db.run("DELETE FROM {p}questions WHERE set_id=?", (set_id,))
        for q in quiz["questions"]:
            db.run(
                "INSERT INTO {p}questions (set_id, qid, section, section_roman, question, options,"
                " has_figure_reference) VALUES (?,?,?,?,?,?,?)",
                (set_id, int(q["id"]), q.get("section"), q.get("section_roman"), q["question"],
                 json.dumps(q["options"], ensure_ascii=False), int(bool(q.get("has_figure_reference")))),
            )
        if figure_images is not None:
            _write_figures(db, set_id, figure_images)


def _write_figures(db, set_id, figure_images):
    db.run("DELETE FROM {p}figures WHERE set_id=?", (set_id,))
    for qnum, items in figure_images.items():
        for pos, (name, png) in enumerate(items):
            db.run(
                "INSERT INTO {p}figures (set_id, name, qid, position, png) VALUES (?,?,?,?,?)",
                (set_id, name, int(qnum), pos, db.blob(png)),
            )
    db.run("UPDATE {p}sets SET figures_extracted=1 WHERE id=?", (set_id,))


def save_figures(set_id, figure_images):
    db = content()
    with db.transaction():
        _write_figures(db, set_id, figure_images)


def get_figure(set_id, name):
    row = content().one("SELECT png FROM {p}figures WHERE set_id=? AND name=?", (set_id, name))
    return bytes(row["png"]) if row else None


# --------------------------------------------------------------------------
# Answer keys
# --------------------------------------------------------------------------
def load_answer_key(set_id):
    db = content()
    s = db.one("SELECT key_official, key_source FROM {p}sets WHERE id=?", (set_id,))
    if s is None:
        return {"official": False, "source": None, "answers": {}}
    answers = {
        str(r["qid"]): r["letter"]
        for r in db.all("SELECT qid, letter FROM {p}answers WHERE set_id=? ORDER BY qid", (set_id,))
    }
    return {"official": bool(s["key_official"]), "source": s["key_source"], "answers": answers}


def save_answer_key(set_id, key_data):
    db = content()
    with db.transaction():
        db.run("DELETE FROM {p}answers WHERE set_id=?", (set_id,))
        for k, v in key_data.get("answers", {}).items():
            db.run("INSERT INTO {p}answers (set_id, qid, letter) VALUES (?,?,?)", (set_id, int(k), v))
        db.run(
            "UPDATE {p}sets SET key_official=?, key_source=? WHERE id=?",
            (int(bool(key_data.get("official"))), key_data.get("source"), set_id),
        )


# --------------------------------------------------------------------------
# Per-visitor data: word lists
# --------------------------------------------------------------------------
def _word(row):
    return {
        "id": row["id"], "term": row["term"], "note": row["note"] or "",
        "learned": bool(row["learned"]), "added_at": row["added_at"],
        "contexts": json.loads(row["contexts"] or "[]"),
    }


def list_words(user_id):
    return [_word(r) for r in users().all(
        "SELECT * FROM {p}words WHERE user_id=? ORDER BY added_at, id", (user_id,))]


def find_word(user_id, term):
    row = users().one(
        "SELECT * FROM {p}words WHERE user_id=? AND lower(term)=lower(?)", (user_id, term))
    return _word(row) if row else None


def save_word(user_id, word):
    users().run(
        """INSERT INTO {p}words (id, user_id, term, note, learned, added_at, contexts) VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET note=excluded.note, learned=excluded.learned,
           contexts=excluded.contexts""",
        (word["id"], user_id, word["term"], word.get("note", ""), int(bool(word.get("learned"))),
         word.get("added_at"), json.dumps(word.get("contexts", []), ensure_ascii=False)),
    )


def get_word(user_id, word_id):
    row = users().one("SELECT * FROM {p}words WHERE user_id=? AND id=?", (user_id, word_id))
    return _word(row) if row else None


def delete_word(user_id, word_id):
    return users().run("DELETE FROM {p}words WHERE user_id=? AND id=?", (user_id, word_id)) > 0


def count_open_words(user_id):
    return users().one(
        "SELECT COUNT(*) AS n FROM {p}words WHERE user_id=? AND learned=0", (user_id,))["n"]


# --------------------------------------------------------------------------
# Per-visitor data: training rounds
# --------------------------------------------------------------------------
def load_training(tid, user_id):
    row = users().one(
        "SELECT data FROM {p}trainings WHERE id=? AND (user_id=? OR user_id IS NULL)", (tid, user_id))
    return json.loads(row["data"]) if row else None


def save_training(tid, user_id, data, now):
    db = users()
    with db.transaction():
        db.run(
            "INSERT INTO {p}trainings (id, user_id, data, updated_at) VALUES (?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
            (tid, user_id, json.dumps(data, ensure_ascii=False), now),
        )
        db.run("DELETE FROM {p}trainings WHERE updated_at < ?", (now - 30 * 86400,))


# --------------------------------------------------------------------------
# Copying all exams from one database to another (push_db.py)
# --------------------------------------------------------------------------
def copy_content(src, dst):
    """Copy every set (questions, answers, pictures, settings) from Database
    `src` into Database `dst`, replacing what dst has for those sets.
    Returns a list of (year, questions, answers, pictures)."""
    summary = []
    for s in src.all("SELECT * FROM {p}sets ORDER BY year DESC"):
        sid = s["id"]
        qs = src.all("SELECT * FROM {p}questions WHERE set_id=?", (sid,))
        ans = src.all("SELECT * FROM {p}answers WHERE set_id=?", (sid,))
        figs = src.all("SELECT * FROM {p}figures WHERE set_id=?", (sid,))
        with dst.transaction():
            dst.run("DELETE FROM {p}sets WHERE id=?", (sid,))  # cascades
            cols = ["id", "year", "label", "title", "questions_url", "answers_url", "time_limit_minutes",
                    "parser_version", "figures_extracted", "key_official", "key_source"]
            dst.run(f"INSERT INTO {{p}}sets ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    tuple(s[c] for c in cols))
            for q in qs:
                dst.run("INSERT INTO {p}questions (set_id, qid, section, section_roman, question, options,"
                        " has_figure_reference) VALUES (?,?,?,?,?,?,?)",
                        (sid, q["qid"], q["section"], q["section_roman"], q["question"], q["options"],
                         q["has_figure_reference"]))
            for a in ans:
                dst.run("INSERT INTO {p}answers (set_id, qid, letter) VALUES (?,?,?)",
                        (sid, a["qid"], a["letter"]))
            for f in figs:
                dst.run("INSERT INTO {p}figures (set_id, name, qid, position, png) VALUES (?,?,?,?,?)",
                        (sid, f["name"], f["qid"], f["position"], dst.blob(bytes(f["png"]))))
        summary.append((s["year"], len(qs), len(ans), len(figs)))
    for st in src.all("SELECT key, value FROM {p}settings"):
        dst.run("INSERT INTO {p}settings (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (st["key"], st["value"]))
    return summary


# --------------------------------------------------------------------------
# One-time migration from the old JSON files (data/sets/)
# --------------------------------------------------------------------------
def _migrate_legacy_json(db):
    index_path = LEGACY_SETS_DIR / "index.json"
    if not index_path.exists():
        return
    with index_path.open(encoding="utf-8") as f:
        index = json.load(f)
    with db.transaction():
        for sid, meta in index.get("sets", {}).items():
            qpath = LEGACY_SETS_DIR / sid / "questions.json"
            if not qpath.exists():
                continue
            with qpath.open(encoding="utf-8") as f:
                quiz = json.load(f)
            db.run(
                "INSERT INTO {p}sets (id, year, label, title, questions_url, answers_url,"
                " time_limit_minutes, parser_version, figures_extracted) VALUES (?,?,?,?,?,?,?,?,?)",
                (sid, meta.get("year") or sid, meta.get("label") or sid, quiz.get("title"),
                 meta.get("questions_source_url") or quiz.get("source_url"),
                 meta.get("answer_key_source_url"), quiz.get("time_limit_minutes", 120),
                 quiz.get("parser_version", 1),
                 int(bool(quiz["questions"]) and "figures" in quiz["questions"][0])),
            )
            for q in quiz["questions"]:
                db.run("INSERT INTO {p}questions VALUES (?,?,?,?,?,?,?)",
                       (sid, int(q["id"]), q.get("section"), q.get("section_roman"), q["question"],
                        json.dumps(q["options"], ensure_ascii=False), int(bool(q.get("has_figure_reference")))))
                for pos, name in enumerate(q.get("figures", [])):
                    png = LEGACY_SETS_DIR / sid / "figures" / name
                    if png.exists():
                        db.run("INSERT INTO {p}figures VALUES (?,?,?,?,?)",
                               (sid, name, int(q["id"]), pos, db.blob(png.read_bytes())))
            kpath = LEGACY_SETS_DIR / sid / "answer_key.json"
            if kpath.exists():
                with kpath.open(encoding="utf-8") as f:
                    key = json.load(f)
                for k, v in key.get("answers", {}).items():
                    db.run("INSERT INTO {p}answers VALUES (?,?,?)", (sid, int(k), v))
                db.run("UPDATE {p}sets SET key_official=?, key_source=? WHERE id=?",
                       (int(bool(key.get("official"))), key.get("source"), sid))
