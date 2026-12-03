import tempfile
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock

from QuestionGenerator.qcm_generator import QCMGenerator
from QuestionGenerator.test_generator import response
from questionair.bank import DatabaseManager
from questionair.errors import ConflictError, DefinitionError
from questionair.generation import GenerationService


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = DatabaseManager(str(Path(self.directory.name) / "bank.sqlite"))
        self.client = Mock()
        self.client.chat.return_value = {"message": {"content": response(2)}}
        self.generator = QCMGenerator(
            count=2, client=self.client, db_manager=self.store
        )
        self.path = Path(self.directory.name) / "note.md"
        self.path.write_text("Source text", encoding="utf-8")
        self.service = GenerationService(self.store)

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def test_review_edit_accept_and_idempotent_deduplication(self):
        batch = self.service.stage(self.generator.generate_file(str(self.path)))
        self.assertEqual(list(self.store.iter_questions()), [])
        first, second = batch["candidates"]
        invalid = dict(first["question"], answers=["missing"])
        with self.assertRaises(DefinitionError):
            self.service.edit_candidate(batch["id"], first["id"], 0, invalid, "pending")
        self.assertEqual(self.service.get(batch["id"])["version"], 0)
        batch = self.service.edit_candidate(
            batch["id"], second["id"], 0, second["question"], "rejected"
        )
        with self.assertRaises(DefinitionError):
            self.service.accept(batch["id"], 1, [second["id"]])
        batch = self.service.accept(batch["id"], 1, [first["id"]])
        self.assertEqual(batch["version"], 2)
        retried = self.service.accept(batch["id"], 1, [first["id"]])
        self.assertEqual(batch, retried)
        with self.assertRaises(ConflictError):
            self.service.accept(batch["id"], 2, [second["id"]])
        another = self.service.stage(self.generator.generate_file(str(self.path)))
        accepted = self.service.accept(
            another["id"], 0, [another["candidates"][0]["id"]]
        )
        self.assertEqual(
            list(accepted["metadata"]["accepted_uids"].values()),
            list(batch["metadata"]["accepted_uids"].values()),
        )
        self.assertEqual(len(list(self.store.iter_questions())), 1)

    def test_acceptance_rolls_back_all_candidates_on_insert_failure(self):
        batch = self.service.stage(self.generator.generate_file(str(self.path)))
        second = batch["candidates"][1]
        question = dict(second["question"], question_text="A different question?")
        batch = self.service.edit_candidate(
            batch["id"], second["id"], 0, question, "pending"
        )
        with self.store._connect() as conn:
            conn.execute(
                "CREATE TRIGGER reject_second BEFORE INSERT ON questions "
                "WHEN (SELECT COUNT(*) FROM questions) = 1 BEGIN SELECT RAISE(ABORT, 'rejected'); END"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.accept(
                batch["id"], 1, [item["id"] for item in batch["candidates"]]
            )
        self.assertEqual(list(self.store.iter_questions()), [])
        self.assertEqual(self.service.get(batch["id"])["state"], "pending")

    def test_pagination_and_stale_edits(self):
        batches = [
            self.service.stage(self.generator.generate_file(str(self.path)))
            for _ in range(2)
        ]
        first = self.service.list(limit=1)
        second = self.service.list(after=first["next_cursor"], limit=1)
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
        self.assertIsNone(second["next_cursor"])
        with self.assertRaises(DefinitionError):
            self.service.list(after=first["next_cursor"] + "!")
        batch = batches[0]
        candidate = batch["candidates"][0]
        self.service.edit_candidate(
            batch["id"], candidate["id"], 0, candidate["question"], "pending"
        )
        with self.assertRaises(ConflictError):
            self.service.edit_candidate(
                batch["id"], candidate["id"], 0, candidate["question"], "rejected"
            )

    def test_timeout_keeps_prior_file_and_cancel_stops_between_files(self):
        second = Path(self.directory.name) / "other.md"
        second.write_text("Another source", encoding="utf-8")
        self.client.chat.side_effect = [
            {"message": {"content": response(2)}},
            TimeoutError(),
        ]
        self.assertFalse(
            self.generator.process_folder(self.directory.name, review=True)
        )
        self.assertEqual(len(self.service.list()["items"]), 1)
        self.assertEqual(len(list(self.store.iter_questions())), 0)
        self.assertFalse(
            self.generator.process_folder(
                self.directory.name, review=True, cancelled=lambda: True
            )
        )
        self.assertEqual(len(self.service.list()["items"]), 1)


if __name__ == "__main__":
    unittest.main()
