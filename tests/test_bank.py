import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from questionair.bank import DatabaseManager
from questionair.model import Question


def question(name, subject="math", keywords=None):
    return Question(
        subject,
        keywords or ["algebra"],
        name,
        name,
        "QCM",
        {"A": "yes", "B": "no"},
        ["A"],
        "source.md",
        "2025-01-01",
    )


class BankTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "bank.db")
        self.bank = DatabaseManager(self.path)

    def test_batch_filter_and_ids(self):
        self.bank.insert_questions(
            [question("one"), question("two", "science", ["atom"])]
        )
        found = self.bank.load_questions(subject="math", keywords=["alge"])
        self.assertEqual([q.question_id for q in found], ["one"])
        assert found[0].id is not None
        self.assertEqual(
            self.bank.load_questions_by_ids([found[0].id])[found[0].id].question_id,
            "one",
        )
        self.assertEqual(
            [q.question_id for q in self.bank.iter_questions()], ["one", "two"]
        )
        random_question = self.bank.load_random_question(subject="science")
        assert random_question is not None
        self.assertEqual(random_question.question_id, "two")
        self.assertIsNone(self.bank.load_random_question(subject="missing"))
        self.assertEqual(self.bank.load_questions_by_ids([999]), {})
        self.assertEqual(self.bank.get_keywords(), ["algebra", "atom"])
        stats = self.bank.get_stats()
        self.assertEqual(stats["questions_per_subject"], {"math": 1, "science": 1})
        self.assertEqual(stats["total_subjects"], 2)

    def test_blank_question_fields_and_choices_rejected(self):
        for field, value in (
            ("subject", " "),
            ("question_id", "\t"),
            ("question_text", "\n"),
            ("choices", {" ": "answer"}),
            ("choices", {"A": " "}),
        ):
            with self.subTest(field=field, value=value):
                bad = question("bad")
                setattr(bad, field, value)
                with self.assertRaises(ValueError):
                    self.bank.insert_question(bad)

    def test_in_memory_bank(self):
        bank = DatabaseManager(":memory:")
        self.addCleanup(bank.close)
        bank.insert_question(question("one"))
        loaded = bank.load_question(1)
        assert loaded is not None
        self.assertEqual(loaded.question_id, "one")

    def test_duplicate_answers_rejected(self):
        bad = question("bad")
        bad.answers = ["A", "A"]
        with self.assertRaises(ValueError):
            self.bank.insert_question(bad)

    def test_failed_batch_rolls_back(self):
        bad = question("bad")
        bad.answers = ["missing"]
        with self.assertRaises(ValueError):
            self.bank.insert_questions([question("good"), bad])
        self.assertEqual(self.bank.get_stats()["total_questions"], 0)

    def test_legacy_rows_are_preserved(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "INSERT INTO questions (subject, keywords, question_id, question_text, question_type, choices, answers, source_file, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "legacy",
                    json.dumps(["old"]),
                    "old",
                    "text",
                    "QCM",
                    json.dumps({"A": "x"}),
                    json.dumps(["A"]),
                    "f",
                    "2020",
                ),
            )
        bank = DatabaseManager(self.path)
        self.assertEqual(bank.load_questions(subject="legacy")[0].keywords, ["old"])
        self.assertEqual(bank.get_stats()["total_questions"], 1)


if __name__ == "__main__":
    unittest.main()
