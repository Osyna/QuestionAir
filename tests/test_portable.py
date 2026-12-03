import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from questionair.__main__ import main
from questionair.forms import Form

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class FormTests(unittest.TestCase):
    def setUp(self):
        self.form = Form(json.loads((EXAMPLES / "intake.json").read_text()))

    def test_routes_exclude_skipped_fields(self):
        short = {"track": "Talk", "feedback": "Examples"}
        self.assertEqual(list(self.form.validate(short)), ["track", "feedback"])
        with self.assertRaisesRegex(ValueError, "unexpected answers"):
            self.form.validate({**short, "seats": 1})
        with self.assertRaisesRegex(ValueError, "feedback: missing"):
            self.form.validate({"track": "Talk"})

    def test_types_and_fallthrough(self):
        full = {
            "track": "Workshop",
            "tools": ["Tablet", "Laptop"],
            "seats": 3,
            "feedback": "Practice",
        }
        self.assertEqual(self.form.validate(full), full)
        for field, invalid in [
            ("tools", ["Tablet", "Tablet"]),
            ("tools", ["Unknown"]),
            ("seats", True),
            ("feedback", " "),
        ]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.form.validate({**full, field: invalid})

    def test_resume_rejects_gaps_and_keeps_invalid_edits_out(self):
        session = self.form.resume({"track": "Workshop"})
        with self.assertRaises(ValueError):
            session.submit(["Unknown"])
        self.assertEqual(session.current.id, "tools")
        tools = ["Laptop"]
        session.submit(tools)
        tools.clear()
        draft = session.snapshot()
        draft["tools"].append("Tablet")
        self.assertEqual(session.snapshot()["tools"], ["Laptop"])
        self.assertEqual(self.form.resume(session.snapshot()).current.id, "seats")
        with self.assertRaisesRegex(ValueError, "unexpected answers"):
            self.form.resume({"track": "Workshop", "seats": 3})

    def test_routes_are_checked_at_compile_time(self):
        field = {
            "id": "a",
            "prompt": "Continue?",
            "type": "single",
            "choices": ["stop"],
        }
        self.assertEqual(
            Form(
                [
                    {**field, "routes": {"stop": None}},
                    {"id": "b", "type": "text", "prompt": "Why?"},
                ]
            ).validate({"a": "stop"}),
            {"a": "stop"},
        )
        for route in [{"stop": "a"}, {"stop": "missing"}, {"wrong": None}]:
            with self.subTest(route=route), self.assertRaisesRegex(ValueError, "route"):
                Form([{**field, "routes": route}])


class CommandTests(unittest.TestCase):
    def cli(self, *args, stdin=None, ok=True):
        stdout, stderr = StringIO(), StringIO()
        with (
            patch("sys.stdin", StringIO(stdin or "")),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            if ok:
                main([str(arg) for arg in args])
                return stdout.getvalue()
            with self.assertRaises(SystemExit) as failure:
                main([str(arg) for arg in args])
            self.assertNotEqual(failure.exception.code, 0)
            return stderr.getvalue()

    def test_interactive_and_saved_forms_agree(self):
        with tempfile.TemporaryDirectory() as directory:
            saved = Path(directory) / "answers.json"
            answers = self.cli(
                "form", EXAMPLES / "intake.json", stdin="Talk\nMore examples\n"
            )
            saved.write_text(answers)
            self.assertEqual(
                json.loads(answers), {"track": "Talk", "feedback": "More examples"}
            )
            self.assertEqual(
                self.cli("form", EXAMPLES / "intake.json", "--answers", saved), answers
            )
            saved.write_text('{"track":"Workshop","tools":["Laptop"]}')
            resumed = self.cli(
                "form",
                EXAMPLES / "intake.json",
                "--resume",
                saved,
                stdin="oops\n3\nPractice\n",
            )
            self.assertEqual(json.loads(resumed)["seats"], 3)

    def test_atomic_import_and_portable_export(self):
        with tempfile.TemporaryDirectory() as directory:
            db = ["--db", Path(directory) / "a.db"]
            other = ["--db", Path(directory) / "b.db"]
            transfer = Path(directory) / "bank.jsonl"
            self.cli(*db, "import", EXAMPLES / "bank.jsonl")
            rows = self.cli(*db, "export")
            transfer.write_text(rows)
            self.cli(*other, "import", transfer)
            self.assertEqual(self.cli(*other, "export"), rows)
            transfer.write_text(rows + "not-json\n")
            self.assertIn(
                "bank.jsonl:3:", self.cli(*other, "import", transfer, ok=False)
            )
            self.assertEqual(
                json.loads(self.cli(*other, "stats"))["total_questions"], 2
            )
