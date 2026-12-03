import json
import os
import random
import re
import sqlite3
import uuid
from collections.abc import Iterable
from contextlib import closing
from itertools import islice
from pathlib import Path
from typing import Optional

from .errors import DefinitionError, QuestionAirError
from .model import Question, validate_question
from .storage import migrate, question_fingerprint


class DatabaseManager:
    def __init__(self, db_path=None):
        self.db_path = os.fspath(
            db_path
            if db_path is not None
            else os.environ.get("QUESTIONAIR_DB", "data/qcm_database.db")
        )
        self._memory_uri = (
            f"file:questionair-{id(self)}?mode=memory&cache=shared"
            if self.db_path == ":memory:"
            else None
        )
        self._keeper = (
            sqlite3.connect(self._memory_uri, uri=True) if self._memory_uri else None
        )
        if not self._memory_uri:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.init_database()

    def _connect(self):
        conn = sqlite3.connect(
            self._memory_uri or self.db_path, uri=bool(self._memory_uri), timeout=5
        )
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def close(self):
        if self._keeper is not None:
            self._keeper.close()
            self._keeper = None

    def init_database(self):
        with closing(self._connect()) as conn:
            migrate(conn)
            if not self._memory_uri:
                conn.execute("PRAGMA journal_mode=WAL")
            self._search_backend = (
                "fts5"
                if conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='questions_fts'"
                ).fetchone()
                else "like"
            )

    @staticmethod
    def _row_to_question(row):
        question = Question(
            row[1],
            json.loads(row[2]),
            row[3],
            row[4],
            row[5],
            json.loads(row[6]),
            json.loads(row[7]),
            row[8],
            row[9],
        )
        question.id = row[0]
        question.uid = row[10]
        return question

    def insert_question(self, question):
        self.insert_questions([question])

    @staticmethod
    def _insert_question(conn, question, uid):
        """Insert one question and its indexes in the caller's transaction."""
        validate_question(question)
        conn.execute(
            """INSERT INTO questions
            (subject, keywords, question_id, question_text, question_type, choices, answers, source_file, created_at, uid)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                question.subject,
                json.dumps(question.keywords),
                question.question_id,
                question.question_text,
                question.question_type,
                json.dumps(question.choices),
                json.dumps(question.answers),
                question.source_file,
                question.created_at,
                uid,
            ),
        )
        conn.executemany(
            "INSERT OR IGNORE INTO question_tags (question_uid, tag) VALUES (?, ?)",
            ((uid, tag) for tag in question.keywords),
        )
        conn.execute(
            "INSERT OR IGNORE INTO question_fingerprints VALUES (?, ?)",
            (
                question_fingerprint(
                    question.subject,
                    question.question_text,
                    question.choices,
                    question.answers,
                ),
                uid,
            ),
        )
        return uid

    def insert_questions(self, questions: Iterable[Question]):
        with closing(self._connect()) as conn, conn:
            for question in questions:
                self._insert_question(conn, question, str(uuid.uuid4()))

    @property
    def search_backend(self):
        return self._search_backend

    @staticmethod
    def _normalize_tags(tags):
        if isinstance(tags, (str, bytes)):
            raise DefinitionError("tags must be an iterable of strings", "tags")
        try:
            tags = tuple(tags)
        except TypeError as error:
            raise DefinitionError(
                "tags must be an iterable of strings", "tags"
            ) from error
        if not all(isinstance(tag, str) for tag in tags):
            raise DefinitionError("tags must be an iterable of strings", "tags")
        return tags

    def _matching_ids(self, conn, query, tags, subject, after=None):
        if not isinstance(query, str) or len(query) > 256:
            raise DefinitionError(
                "search query must be a string of at most 256 characters", "query"
            )
        if subject is not None and not isinstance(subject, str):
            raise DefinitionError("subject must be a string", "subject")
        if after is not None:
            try:
                valid_cursor = isinstance(after, str) and str(uuid.UUID(after)) == after
            except ValueError:
                valid_cursor = False
            if not valid_cursor:
                raise DefinitionError(
                    "cursor must be a canonical UUID", "after", code="invalid_cursor"
                )
        conditions, params = [], []
        if subject is not None:
            conditions.append("q.subject = ?")
            params.append(subject)
        if tags:
            conditions.append(
                "EXISTS (SELECT 1 FROM question_tags t WHERE t.question_uid=q.uid AND t.tag IN (SELECT value FROM json_each(?)))"
            )
            params.append(json.dumps(tags, ensure_ascii=False))
        if after is not None:
            conditions.append("q.uid > ?")
            params.append(after)
        tokens = re.findall(r"[^\W_]+", query, flags=re.UNICODE)
        if query.strip() and not tokens:
            conditions.append("0")
        elif tokens and self._search_backend == "fts5":
            conditions.append(
                "q.id IN (SELECT rowid FROM questions_fts WHERE questions_fts MATCH ?)"
            )
            params.append(
                " AND ".join('"' + token.replace('"', '""') + '"' for token in tokens)
            )
        else:
            for token in tokens:
                token = (
                    token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                )
                conditions.append(
                    "(q.question_text LIKE ? ESCAPE '\\' OR q.subject LIKE ? ESCAPE '\\')"
                )
                params.extend((f"%{token}%", f"%{token}%"))
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        return conn.execute(
            f"SELECT q.id, q.uid FROM questions q{where} ORDER BY q.uid", params
        )

    @staticmethod
    def _hydrate(conn, ids):
        rows = {}
        for start in range(0, len(ids), 900):
            batch = ids[start : start + 900]
            placeholders = ",".join("?" for _ in batch)
            for row in conn.execute(
                f"SELECT * FROM questions WHERE id IN ({placeholders})", batch
            ):
                rows[row[0]] = DatabaseManager._row_to_question(row)
        return [rows[rowid] for rowid in ids]

    def search_page(self, query, *, tags=(), subject=None, after=None, limit=25):
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise DefinitionError("limit must be a positive integer", "limit")
        limit = min(limit, 100)
        tags = self._normalize_tags(tags)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            cursor = self._matching_ids(conn, query, tags, subject, after)
            rows = list(islice(cursor, limit + 1))
            next_cursor = rows[limit - 1][1] if len(rows) > limit else None
            return self._hydrate(conn, [row[0] for row in rows[:limit]]), next_cursor

    def select_questions(self, filter, *, count, seed):
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or not 1 <= count <= 100
        ):
            raise DefinitionError("count must be an integer between 1 and 100", "count")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise DefinitionError("seed must be an integer", "seed")
        if not isinstance(filter, dict) or set(filter) - {"query", "subject", "tags"}:
            raise DefinitionError("invalid question filter", "filter")
        raw_tags = filter.get("tags")
        tags = self._normalize_tags(() if raw_tags is None else raw_tags)
        randomizer = random.Random(seed)
        selected = []
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            for index, (rowid, _) in enumerate(
                self._matching_ids(
                    conn,
                    "" if filter.get("query") is None else filter["query"],
                    tags,
                    filter.get("subject"),
                )
            ):
                if index < count:
                    selected.append(rowid)
                else:
                    replacement = randomizer.randrange(index + 1)
                    if replacement < count:
                        selected[replacement] = rowid
            if len(selected) < count:
                raise QuestionAirError(
                    f"insufficient questions: {len(selected)} available, {count} requested",
                    code="insufficient_questions",
                )
            return self._hydrate(conn, selected)

    def load_question(self, question_id):
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM questions WHERE id = ?", (question_id,)
            ).fetchone()
            return self._row_to_question(row) if row else None

    def load_questions_by_ids(self, ids: Iterable[int]):
        result = {}
        ids = iter(ids)
        with closing(self._connect()) as conn:
            while batch := list(islice(ids, 900)):
                placeholders = ",".join("?" for _ in batch)
                for row in conn.execute(
                    f"SELECT * FROM questions WHERE id IN ({placeholders})", batch
                ):
                    result[row[0]] = self._row_to_question(row)
        return result

    def iter_questions(self):
        with closing(self._connect()) as conn:
            for row in conn.execute("SELECT * FROM questions ORDER BY id"):
                yield self._row_to_question(row)

    def load_random_question(self, subject: Optional[str] = None, keywords=None):
        questions = self.load_questions(
            limit=1, subject=subject, keywords=keywords, shuffle=True
        )
        return questions[0] if questions else None

    def load_questions(
        self, limit=10, offset=0, subject=None, keywords=None, shuffle=False
    ):
        conditions = []
        params = []
        if subject:
            conditions.append("subject = ?")
            params.append(subject)
        if keywords:
            conditions.append(
                "(" + " OR ".join("keywords LIKE ?" for _ in keywords) + ")"
            )
            params.extend(f"%{keyword}%" for keyword in keywords)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        if shuffle:
            # Sort IDs first so random quizzes do not sort complete question payloads.
            sql = f"""SELECT questions.* FROM questions JOIN
                (SELECT id, RANDOM() AS ordering FROM questions{where}
                 ORDER BY ordering LIMIT ? OFFSET ?) selected
                ON questions.id = selected.id ORDER BY selected.ordering"""
        else:
            sql = f"SELECT * FROM questions{where} ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        with closing(self._connect()) as conn:
            return [self._row_to_question(row) for row in conn.execute(sql, params)]

    def get_subjects(self):
        with closing(self._connect()) as conn:
            return [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT subject FROM questions ORDER BY subject"
                )
            ]

    @staticmethod
    def _keywords(conn):
        return {
            keyword
            for row in conn.execute("SELECT keywords FROM questions")
            for keyword in json.loads(row[0])
        }

    def get_keywords(self):
        with closing(self._connect()) as conn:
            return sorted(self._keywords(conn))

    def get_stats(self):
        with closing(self._connect()) as conn:
            latest = conn.execute("SELECT MAX(created_at) FROM questions").fetchone()[0]
            per_subject = dict(
                conn.execute("SELECT subject, COUNT(*) FROM questions GROUP BY subject")
            )
            return {
                "total_questions": sum(per_subject.values()),
                "total_subjects": len(per_subject),
                "questions_per_subject": per_subject,
                "latest_question": latest,
                "total_keywords": len(self._keywords(conn)),
            }

    def search_questions(self, query):
        pattern = f"%{query}%"
        with closing(self._connect()) as conn:
            return [
                self._row_to_question(row)
                for row in conn.execute(
                    """SELECT * FROM questions
                WHERE question_text LIKE ? OR subject LIKE ? OR keywords LIKE ?
                ORDER BY created_at DESC""",
                    (pattern, pattern, pattern),
                )
            ]
