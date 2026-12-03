import io
import hashlib
import json
import sqlite3
import tempfile
import unittest
from questionair.forms import Form
from pathlib import Path

from questionair.bank import DatabaseManager
from questionair.interchange import archive_export, archive_import
from questionair.model import Question
from questionair.storage import question_fingerprint


def sample():
    return Question(
        "math",
        ["algebra"],
        "one",
        "Question?",
        "QCM",
        {"A": "Yes"},
        ["A"],
        "source",
        "2025",
    )


class FingerprintTests(unittest.TestCase):
    def test_answer_order_and_migration_owner(self):
        first = sample()
        first.choices = {"A": "Yes", "B": "No"}
        first.answers = ["B", "A"]
        second = sample()
        second.choices = first.choices.copy()
        second.answers = ["A", "B"]
        self.assertEqual(
            question_fingerprint(
                first.subject, first.question_text, first.choices, first.answers
            ),
            question_fingerprint(
                second.subject, second.question_text, second.choices, second.answers
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bank.db"
            bank = DatabaseManager(path)
            bank.insert_questions([first, second])
            with bank._connect() as conn:
                first_uid = conn.execute(
                    "SELECT uid FROM questions ORDER BY id LIMIT 1"
                ).fetchone()[0]
                conn.execute("DELETE FROM question_fingerprints")
                conn.execute(
                    "INSERT INTO question_fingerprints VALUES (?,?)", ("old", first_uid)
                )
                conn.execute("PRAGMA user_version=2")
            bank.close()
            bank = DatabaseManager(path)
            with bank._connect() as conn:
                rows = conn.execute(
                    "SELECT fingerprint, question_uid FROM question_fingerprints"
                ).fetchall()
            self.assertEqual(
                rows,
                [
                    (
                        question_fingerprint(
                            first.subject,
                            first.question_text,
                            first.choices,
                            first.answers,
                        ),
                        first_uid,
                    )
                ],
            )
            bank.close()


class StorageArchiveTests(unittest.TestCase):
    def test_archive_roundtrip_and_truncation_rollback(self):
        source = DatabaseManager(":memory:")
        source.insert_question(sample())
        stream = io.BytesIO()
        archive_export(source, stream)
        target = DatabaseManager(":memory:")
        with self.assertRaises(ValueError):
            archive_import(
                target,
                io.BytesIO(
                    stream.getvalue().splitlines(keepends=True)[0]
                    + stream.getvalue().splitlines(keepends=True)[1]
                ),
            )
        self.assertEqual(target.get_stats()["total_questions"], 0)
        archive_import(target, io.BytesIO(stream.getvalue()))
        archive_import(target, io.BytesIO(stream.getvalue()))
        self.assertEqual(target.get_stats()["total_questions"], 1)
        self.assertEqual(
            next(source.iter_questions()).uid, next(target.iter_questions()).uid
        )
        source.close()
        target.close()

    def test_published_form_archive_roundtrip(self):
        source = DatabaseManager(":memory:")
        form = Form(
            {
                "schema_version": 2,
                "id": "sample",
                "title": "Sample",
                "fields": [{"id": "name", "type": "text", "prompt": "Name?"}],
            }
        )
        with source._connect() as connection:
            connection.execute(
                "INSERT INTO forms VALUES (?,?,?,?,?)",
                (
                    form.id,
                    form.revision,
                    json.dumps(form.to_dict()),
                    "published",
                    "2025",
                ),
            )
            connection.execute(
                "INSERT INTO publications VALUES (?,?)", (form.id, form.revision)
            )
        stream = io.BytesIO()
        archive_export(source, stream)
        target = DatabaseManager(":memory:")
        archive_import(target, io.BytesIO(stream.getvalue()))
        with target._connect() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT form_id,revision FROM publications"
                ).fetchone(),
                (form.id, form.revision),
            )
            self.assertEqual(
                json.loads(
                    connection.execute("SELECT document_json FROM forms").fetchone()[0]
                ),
                form.to_dict(),
            )
        source.close()
        target.close()

    def test_future_database_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "future.db"
            with sqlite3.connect(path) as connection:
                connection.execute("PRAGMA user_version=9999")
            with self.assertRaises(ValueError):
                DatabaseManager(path)

    def test_bad_legacy_row_rolls_back_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            with sqlite3.connect(path) as connection:
                connection.execute(
                    "CREATE TABLE questions (id INTEGER PRIMARY KEY, subject TEXT NOT NULL, keywords TEXT NOT NULL, question_id TEXT NOT NULL, question_text TEXT NOT NULL, question_type TEXT NOT NULL, choices TEXT NOT NULL, answers TEXT NOT NULL, source_file TEXT NOT NULL, created_at TEXT NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO questions VALUES (1,'math','invalid','q','Q','QCM','{}','[]','source','2025')"
                )
            with self.assertRaises(ValueError):
                DatabaseManager(path)
            with sqlite3.connect(path) as connection:
                self.assertEqual(
                    connection.execute("PRAGMA user_version").fetchone()[0], 0
                )
                self.assertNotIn(
                    "uid",
                    [
                        row[1]
                        for row in connection.execute("PRAGMA table_info(questions)")
                    ],
                )
                self.assertEqual(
                    connection.execute("SELECT keywords FROM questions").fetchone()[0],
                    "invalid",
                )

    def test_conflicting_uid_rolls_back_all_archive_records(self):
        source = DatabaseManager(":memory:")
        source.insert_questions([sample(), sample()])
        target = DatabaseManager(":memory:")
        stream = io.BytesIO()
        archive_export(source, stream)
        lines = stream.getvalue().splitlines(keepends=True)
        conflicting = json.loads(lines[2])
        conflicting["payload"]["uid"] = json.loads(lines[1])["payload"]["uid"]
        conflicting["payload"]["question_text"] = "Different"
        lines[2] = (json.dumps(conflicting) + "\n").encode()
        digest = hashlib.sha256(b"".join(lines[:-1])).hexdigest()
        lines[-1] = (
            json.dumps(
                {
                    "kind": "end",
                    "payload": {"records": len(lines) - 1, "sha256": digest},
                }
            )
            + "\n"
        ).encode()
        with self.assertRaisesRegex(ValueError, "UID conflict"):
            archive_import(target, io.BytesIO(b"".join(lines)))
        self.assertEqual(target.get_stats()["total_questions"], 0)
        source.close()
        target.close()

    def test_migration_preserves_legacy_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            with sqlite3.connect(path) as connection:
                connection.execute(
                    "CREATE TABLE questions (id INTEGER PRIMARY KEY, subject TEXT NOT NULL, keywords TEXT NOT NULL, question_id TEXT NOT NULL, question_text TEXT NOT NULL, question_type TEXT NOT NULL, choices TEXT NOT NULL, answers TEXT NOT NULL, source_file TEXT NOT NULL, created_at TEXT NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO questions VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        42,
                        "math",
                        json.dumps(["algebra"]),
                        "one",
                        "Question?",
                        "QCM",
                        json.dumps({"A": "Yes"}),
                        json.dumps(["A"]),
                        "source",
                        "2025",
                    ),
                )
            bank = DatabaseManager(path)
            self.assertEqual(bank.load_question(42).id, 42)
            self.assertTrue(bank.load_question(42).uid)
            with bank._connect() as connection:
                self.assertEqual(
                    connection.execute("SELECT tag FROM question_tags").fetchone()[0],
                    "algebra",
                )
            bank.close()
