import json
import unittest
from pathlib import Path

from questionair.forms import Form
from questionair.errors import AnswerError, ConflictError


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.form = Form(
            json.loads((Path(__file__).parent / "fixtures/v2-intake.json").read_text())
        )

    def test_skip_checkpoint_and_revision_prunes_hidden_answers(self):
        session = self.form.session(locale="fr", seed=2)
        session.skip()
        session.submit(20)
        session.submit(True)
        members = [{"birthday": "2000-01-01"}]
        session.submit(members)
        members[0]["birthday"] = "2001-01-01"
        self.assertEqual(session.snapshot()["household"][0]["birthday"], "2000-01-01")
        checkpoint = session.checkpoint()
        restored = self.form.restore(checkpoint)
        self.assertEqual(restored.snapshot(), session.snapshot())
        restored.revise("sharing", False)
        self.assertNotIn("household", restored.snapshot())
        self.assertEqual(restored.checkpoint()["skipped"], ["nickname"])

    def test_checkpoint_rejects_forged_cursor(self):
        session = self.form.session()
        session.skip()
        checkpoint = session.checkpoint()
        checkpoint["cursor"]["next_id"] = "sharing"
        with self.assertRaises(AnswerError):
            self.form.restore(checkpoint)

    def test_previous_revision_and_events(self):
        session = self.form.session()
        events = []
        session.subscribe(events.append)
        session.skip()
        session.submit(20)
        self.assertEqual(session.previous().id, "age")
        session.submit(21)
        self.assertEqual(session.snapshot()["age"], 21)
        self.assertEqual(
            [event["type"] for event in events],
            ["field_skipped", "answer_changed", "answer_changed"],
        )

    def test_group_validation_is_atomic_and_computed_recalculates(self):
        session = self.form.session()
        session.skip()
        with self.assertRaises(AnswerError):
            session.submit(17)
        self.assertEqual(session.current.id, "age")
        session.submit(20)
        session.submit(True)
        with self.assertRaises(AnswerError):
            session.submit([{"birthday": "2026-02-30"}])
        self.assertNotIn("household", session.snapshot())
        session.submit([{"birthday": "2000-01-01"}])
        self.assertEqual(session.computed["members"], 1)
        snapshot = session.snapshot()
        snapshot["household"][0]["birthday"] = "changed"
        self.assertEqual(session.snapshot()["household"][0]["birthday"], "2000-01-01")
        session.revise("household", [])
        self.assertEqual(session.computed["members"], 0)

    def test_required_skip_and_callback_exception(self):
        session = self.form.session()
        session.skip()
        with self.assertRaises(AnswerError):
            session.skip()

        def fail(event):
            raise RuntimeError("callback failed")

        session.subscribe(fail)
        with self.assertRaises(RuntimeError):
            session.submit(20)
        self.assertEqual(session.snapshot()["age"], 20)
        self.assertEqual(session.current.id, "sharing")

    def test_revising_outer_dependency_invalidates_group(self):
        definition = {
            "schema_version": 2,
            "id": "test",
            "title": "Test",
            "fields": [
                {"id": "switch", "type": "boolean", "prompt": "Switch"},
                {
                    "id": "group",
                    "type": "repeat",
                    "prompt": "Group",
                    "max_items": 2,
                    "fields": [
                        {
                            "id": "detail",
                            "type": "text",
                            "prompt": "Detail",
                            "visible_when": {
                                "field": "switch",
                                "op": "eq",
                                "value": True,
                            },
                        }
                    ],
                },
            ],
        }
        session = Form(definition).session()
        session.submit(True)
        session.submit([{"detail": "answer"}])
        session.revise("switch", False)
        self.assertEqual(session.current.id, "group")
        self.assertNotIn("group", session.snapshot())

    def test_checkpoint_identity_and_display_cursor_are_checked(self):
        session = self.form.session(locale="fr", seed=3)
        self.assertEqual(session.current.prompt, "Votre surnom")
        session.skip()
        session.submit(20)
        session.previous()
        checkpoint = session.checkpoint()
        self.assertEqual(self.form.restore(checkpoint).current.id, "age")
        checkpoint["cursor"]["display_id"] = "household"
        with self.assertRaises(AnswerError):
            self.form.restore(checkpoint)
        checkpoint = session.checkpoint()
        checkpoint["skipped"] = ["age"]
        with self.assertRaises(AnswerError):
            self.form.restore(checkpoint)
        checkpoint = session.checkpoint()
        checkpoint["revision"] = "different"
        with self.assertRaises(ConflictError):
            self.form.restore(checkpoint)

    def test_forward_calculation_failure_does_not_commit_answer(self):
        form = Form(
            {
                "schema_version": 2,
                "id": "calc",
                "title": "Calculation",
                "fields": [
                    {"id": "a", "type": "number", "prompt": "A"},
                    {"id": "b", "type": "number", "prompt": "B"},
                    {
                        "id": "total",
                        "type": "calculated",
                        "prompt": "Total",
                        "expression": {"op": "multiply", "fields": ["a", "b"]},
                    },
                ],
            }
        )
        session = form.session()
        session.submit(1e308)
        with self.assertRaises(AnswerError):
            session.submit(1e308)
        self.assertEqual(session.snapshot(), {"a": 1e308})
        self.assertEqual(session.current.id, "b")

    def test_page_data_does_not_mutate_form(self):
        session = self.form.session()
        pages = session.pages
        original = pages[0]["field_ids"][0]
        pages[0]["field_ids"][0] = "changed"
        self.assertEqual(session.pages[0]["field_ids"][0], original)
