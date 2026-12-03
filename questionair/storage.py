"""Transactional SQLite schema migrations."""

import hashlib
import json
import sqlite3
import uuid

SCHEMA_VERSION = 3


def question_fingerprint(subject, text, choices, answers):
    value = {
        "subject": subject,
        "text": text,
        "choices": choices,
        "answers": sorted(answers),
    }
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def migrate(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise ValueError("database schema version is newer than supported")
        if version == 0:
            conn.execute("""CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, subject TEXT NOT NULL,
                keywords TEXT NOT NULL, question_id TEXT NOT NULL, question_text TEXT NOT NULL,
                question_type TEXT NOT NULL, choices TEXT NOT NULL, answers TEXT NOT NULL,
                source_file TEXT NOT NULL, created_at TEXT NOT NULL)""")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(questions)")}
            if "uid" not in columns:
                conn.execute("ALTER TABLE questions ADD COLUMN uid TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS questions_uid ON questions(uid)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS questions_subject_created ON questions(subject, created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS questions_created ON questions(created_at DESC)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS question_tags (question_uid TEXT NOT NULL REFERENCES questions(uid) ON DELETE CASCADE, tag TEXT NOT NULL, PRIMARY KEY(question_uid, tag))"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS question_tags_tag ON question_tags(tag, question_uid)"
            )
            for rowid, uid, keywords in conn.execute(
                "SELECT id, uid, keywords FROM questions ORDER BY id"
            ):
                uid = uid or str(uuid.uuid4())
                conn.execute("UPDATE questions SET uid=? WHERE id=?", (uid, rowid))
                conn.executemany(
                    "INSERT OR IGNORE INTO question_tags VALUES (?,?)",
                    ((uid, tag) for tag in json.loads(keywords)),
                )
            conn.execute(
                "CREATE TABLE forms (form_id TEXT NOT NULL, revision TEXT NOT NULL, document_json TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('draft','published')), created_at TEXT NOT NULL, PRIMARY KEY(form_id, revision))"
            )
            conn.execute(
                "CREATE TABLE publications (form_id TEXT PRIMARY KEY, revision TEXT NOT NULL, FOREIGN KEY(form_id, revision) REFERENCES forms(form_id, revision))"
            )
            conn.execute("""CREATE TABLE attempts (id TEXT PRIMARY KEY, form_id TEXT NOT NULL, revision TEXT NOT NULL,
                token_hash TEXT NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL, checkpoint_json TEXT NOT NULL,
                assessment_json TEXT, result_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deadline TEXT,
                FOREIGN KEY(form_id, revision) REFERENCES forms(form_id, revision))""")
            conn.execute("CREATE INDEX attempts_deadline ON attempts(status, deadline)")
            conn.execute(
                "CREATE TABLE attempt_events (attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE, seq INTEGER NOT NULL, kind TEXT NOT NULL, field_id TEXT, occurred_at TEXT NOT NULL, PRIMARY KEY(attempt_id,seq))"
            )
            conn.execute(
                "CREATE TABLE generation_batches (id TEXT PRIMARY KEY, state TEXT NOT NULL, source_hash TEXT NOT NULL, metadata_json TEXT NOT NULL, candidates_json TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0)"
            )
            conn.execute(
                "CREATE TABLE recipes (id TEXT PRIMARY KEY, document_json TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE question_fingerprints (fingerprint TEXT PRIMARY KEY, question_uid TEXT NOT NULL REFERENCES questions(uid) ON DELETE CASCADE)"
            )
            for uid, subject, text, choices, answers in conn.execute(
                "SELECT uid, subject, question_text, choices, answers FROM questions ORDER BY id"
            ):
                fingerprint = question_fingerprint(
                    subject, text, json.loads(choices), json.loads(answers)
                )
                conn.execute(
                    "INSERT OR IGNORE INTO question_fingerprints VALUES (?,?)",
                    (fingerprint, uid),
                )
            conn.execute(
                "CREATE TABLE legacy_imports (source_hash TEXT PRIMARY KEY, imported_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE legacy_summaries (id INTEGER PRIMARY KEY, source_hash TEXT NOT NULL REFERENCES legacy_imports(source_hash), summary_json TEXT NOT NULL)"
            )
        if version < 2:
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE questions_fts USING fts5(question_text, subject, tokenize='unicode61')"
                )
            except sqlite3.OperationalError as error:
                if "no such module" not in str(error).lower():
                    raise
            else:
                conn.execute(
                    "INSERT INTO questions_fts(rowid,question_text,subject) SELECT id,question_text,subject FROM questions"
                )
                conn.execute("""CREATE TRIGGER questions_fts_insert AFTER INSERT ON questions BEGIN
                    INSERT INTO questions_fts(rowid,question_text,subject) VALUES (new.id,new.question_text,new.subject); END""")
                conn.execute("""CREATE TRIGGER questions_fts_delete AFTER DELETE ON questions BEGIN
                    DELETE FROM questions_fts WHERE rowid=old.id; END""")
                conn.execute("""CREATE TRIGGER questions_fts_update AFTER UPDATE OF question_text,subject ON questions BEGIN
                    DELETE FROM questions_fts WHERE rowid=old.id;
                    INSERT INTO questions_fts(rowid,question_text,subject) VALUES (new.id,new.question_text,new.subject); END""")
        if 0 < version < 3:
            conn.execute("DELETE FROM question_fingerprints")
            for uid, subject, text, choices, answers in conn.execute(
                "SELECT uid, subject, question_text, choices, answers FROM questions ORDER BY id"
            ):
                conn.execute(
                    "INSERT OR IGNORE INTO question_fingerprints VALUES (?,?)",
                    (
                        question_fingerprint(
                            subject, text, json.loads(choices), json.loads(answers)
                        ),
                        uid,
                    ),
                )
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
