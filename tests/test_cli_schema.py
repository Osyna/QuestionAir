import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class TerminalSchemaTests(unittest.TestCase):
    def test_typed_input_retry_skip_and_lint(self):
        fields = [
            {"id": "note", "type": "text", "prompt": "Note", "required": False},
            {"id": "stars", "type": "rating", "prompt": "Rating"},
            {"id": "yes", "type": "boolean", "prompt": "Agree?"},
            {"id": "n", "type": "number", "prompt": "Measure"},
            {"id": "day", "type": "date", "prompt": "Date"},
        ]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "form.json"
            path.write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "id": "trial",
                        "title": "Trial",
                        "fields": fields,
                    }
                )
            )
            cmd = [sys.executable, "-m", "questionair"]
            lint = subprocess.check_output([*cmd, "form-lint", path, "--json"])
            self.assertEqual(json.loads(lint)["id"], "trial")
            self.assertTrue(json.loads(lint)["valid"])
            result = subprocess.run(
                [*cmd, "form", path],
                text=True,
                capture_output=True,
                check=True,
                input="\n6\n4\ntrue\n2.5\n2026-02-30\n2026-02-28\n",
            )
            self.assertEqual(
                json.loads(result.stdout),
                {"stars": 4, "yes": True, "n": 2.5, "day": "2026-02-28"},
            )
            self.assertIn("invalid_answer", result.stderr)
            path.write_text("{}")
            invalid = subprocess.run(
                [*cmd, "form-lint", path, "--json"], text=True, capture_output=True
            )
            self.assertEqual(invalid.returncode, 1)
            self.assertEqual(
                json.loads(invalid.stdout)["diagnostics"][0]["code"],
                "invalid_definition",
            )
