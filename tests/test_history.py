import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from questionair.bank import DatabaseManager
from questionair.errors import ConflictError
from questionair.history import import_progress


class HistoricalImportTests(unittest.TestCase):
    def test_summary_only_no_source_changes_or_double_import(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.db"
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute(
                    "CREATE TABLE quiz_attempts(id,user_id,quiz_date,subject,score,total_questions,correct_answers)"
                )
                conn.execute(
                    "INSERT INTO quiz_attempts VALUES(1,'private','2026-01-02','math',50,2,1)"
                )
            original = path.read_bytes()
            bank = DatabaseManager(Path(directory) / "bank.db")
            self.assertEqual(
                import_progress(bank, path), {"origin": "legacy", "imported": 1}
            )
            with self.assertRaises(ConflictError):
                import_progress(bank, path)
            with closing(bank._connect()) as conn:
                records = [
                    json.loads(row[0])
                    for row in conn.execute("SELECT summary_json FROM legacy_summaries")
                ]
                self.assertEqual(
                    records,
                    [
                        {
                            "origin": "legacy",
                            "quiz_date": "2026-01-02",
                            "subject": "math",
                            "score": 50,
                            "total_questions": 2,
                            "correct_answers": 1,
                        }
                    ],
                )
                self.assertEqual(
                    conn.execute("SELECT count(*) FROM attempts").fetchone()[0], 0
                )
            self.assertEqual(original, path.read_bytes())
