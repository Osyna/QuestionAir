import unittest
from contextlib import closing

from questionair import discovery
from questionair.bank import DatabaseManager
from questionair.errors import ConflictError, DefinitionError, NotFoundError
from questionair.model import Question
from questionair.services import Services


class SelectionRecipeTests(unittest.TestCase):
    def setUp(self):
        self.bank = DatabaseManager(":memory:")
        self.addCleanup(self.bank.close)
        self.services = Services(self.bank)
        self.recipe = {
            "id": "algebra",
            "title": "Quiz",
            "query": "",
            "subject": "math",
            "tags": ["algebra"],
            "count": 1,
            "seed": 7,
        }

    def test_paged_recipes_idempotency_and_conflict(self):
        for name in ["b", "a", "c", "c"]:
            discovery.save_recipe(self.bank, self.recipe | {"id": name})
        page = discovery.recipes(self.bank, None, 2)
        self.assertEqual([r["id"] for r in page["items"]], ["a", "b"])
        self.assertEqual(
            [
                r["id"]
                for r in discovery.recipes(self.bank, page["next_cursor"], 2)["items"]
            ],
            ["c"],
        )
        with self.assertRaises(DefinitionError):
            discovery.recipes(self.bank, "invalid!", 2)
        with self.assertRaises(ConflictError):
            discovery.save_recipe(self.bank, self.recipe | {"id": "b", "count": 3})
        with self.assertRaises(NotFoundError):
            discovery.get_recipe(self.bank, "unknown")

    def test_draft_selection_retains_choice_keys_and_stays_unpublished(self):
        discovery.save_recipe(self.bank, self.recipe)
        with self.assertRaises(ValueError) as error:
            discovery.instantiate(self.services, "algebra")
        self.assertEqual(error.exception.code, "insufficient_questions")
        self.bank.insert_question(
            Question(
                "math",
                ["algebra"],
                "one",
                "Choose",
                "QCM",
                {"A.": "First", "2)": "Second"},
                ["2)"],
                "notes",
                "today",
            )
        )
        result = discovery.instantiate(self.services, "algebra")
        stored = self.services.get_form(result["form_id"], result["revision"])
        self.assertEqual(stored["state"], "draft")
        (item,) = stored["document"]["assessment"]["items"].values()
        self.assertEqual(item["answers"], ["2)"])
        with closing(self.bank._connect()) as conn:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM publications").fetchone()[0], 0
            )
