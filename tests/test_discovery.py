import unittest

from questionair.bank import DatabaseManager
from questionair.errors import DefinitionError, QuestionAirError
from questionair.model import Question


def question(text, tags, subject="math"):
    return Question(
        subject, tags, text, text, "QCM", {"A": "yes"}, ["A"], "source", "2025"
    )


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.bank = DatabaseManager(":memory:")
        self.bank.insert_questions(
            [
                question("Linear algebra", ["linear-algebra"]),
                question("Algebra basics", ["algebra"]),
                question("Algebra geometry", ["algebra"], "geometry"),
            ]
        )

    def tearDown(self):
        self.bank.close()

    def test_exact_tags_and_cursor(self):
        first, cursor = self.bank.search_page("", tags=["algebra"], limit=1)
        second, end = self.bank.search_page("", tags=["algebra"], after=cursor, limit=1)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0].uid, second[0].uid)
        self.assertIsNone(end)
        self.assertEqual(
            {q.question_text for q in first + second},
            {"Algebra basics", "Algebra geometry"},
        )
        self.assertEqual(len(self.bank.load_questions(keywords=["algebra"])), 3)

    def test_invalid_cursor_and_discovery_inputs_are_typed(self):
        for value in ("bad", "", "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA", 123):
            with self.subTest(cursor=value):
                with self.assertRaises(DefinitionError) as error:
                    self.bank.search_page("", after=value)
                self.assertEqual(error.exception.code, "invalid_cursor")
        for args in (
            {"query": 123},
            {"query": "", "tags": 123},
            {"query": "", "limit": 0},
        ):
            with self.subTest(args=args), self.assertRaises(DefinitionError):
                self.bank.search_page(**args)
        with self.assertRaises(DefinitionError):
            self.bank.select_questions({}, count=1, seed=True)

    def test_large_tag_filter(self):
        tags = [f"not-present-{i}" for i in range(1200)] + ["algebra"]
        rows, _ = self.bank.search_page("", tags=tags)
        self.assertEqual(
            {q.question_text for q in rows}, {"Algebra basics", "Algebra geometry"}
        )

    def test_literal_search_and_filters(self):
        for backend in (
            ("fts5", "like") if self.bank.search_backend == "fts5" else ("like",)
        ):
            with self.subTest(backend=backend):
                self.bank._search_backend = backend
                found, _ = self.bank.search_page(
                    'algebra "basics"', subject="math", tags=["algebra"]
                )
                self.assertEqual([q.question_text for q in found], ["Algebra basics"])
                self.assertEqual(self.bank.search_page("not-present-ever")[0], [])

    def test_seeded_selection_is_reproducible_and_bounded(self):
        selected = self.bank.select_questions({"tags": ["algebra"]}, count=1, seed=10)
        again = self.bank.select_questions({"tags": ["algebra"]}, count=1, seed=10)
        self.assertEqual([q.uid for q in selected], [q.uid for q in again])
        with self.assertRaises(QuestionAirError) as error:
            self.bank.select_questions({"subject": "missing"}, count=5, seed=3)
        self.assertEqual(error.exception.code, "insufficient_questions")
        self.assertIn("0 available", str(error.exception))
        with self.assertRaises(ValueError):
            self.bank.search_page("", limit=0)

    def test_page_cap_and_index_updates(self):
        self.bank.insert_questions(
            question(f"topic {i}", ["topic"]) for i in range(110)
        )
        page, cursor = self.bank.search_page("topic", tags=["topic"], limit=1000)
        self.assertEqual(len(page), 100)
        self.assertIsNotNone(cursor)
        with self.bank._connect() as conn:
            conn.execute(
                "UPDATE questions SET question_text=? WHERE uid=?",
                ("renamed item", page[0].uid),
            )
        self.assertEqual(
            [q.uid for q in self.bank.search_page("renamed")[0]], [page[0].uid]
        )
