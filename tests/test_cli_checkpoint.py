import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CheckpointCliTests(unittest.TestCase):
    def test_interruption_invalid_input_and_revision_conflict_preserve_draft(self):
        fixture = Path(__file__).parent / "fixtures" / "v2-intake.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            saved, form = root / "draft.json", root / "form.json"
            form.write_bytes(fixture.read_bytes())
            cmd = [sys.executable, "-m", "questionair", "form", form, "--save", saved]

            def run(args, data):
                return subprocess.run(
                    [*cmd, *args],
                    input=data,
                    text=True,
                    capture_output=True,
                    check=False,
                )

            partial = run(["--locale", "fr"], "\n18\n")
            self.assertNotEqual(partial.returncode, 0)
            self.assertIn("Votre âge", partial.stderr)
            before = saved.read_bytes()
            self.assertEqual(json.loads(before)["skipped"], ["nickname"])
            resume = ["--resume", saved]
            failed = run(resume, '"invalid"\n')
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(saved.read_bytes(), before)
            success = run(resume, 'true\n[{"birthday":"2026-02-28"}]\n')
            self.assertEqual(success.returncode, 0, success.stderr)
            self.assertEqual(
                json.loads(success.stdout),
                {"age": 18, "sharing": True, "household": [{"birthday": "2026-02-28"}]},
            )
            finished = saved.read_bytes()
            document = json.loads(form.read_bytes())
            document["title"] += "!"
            form.write_text(json.dumps(document))
            conflict = run(resume, "")
            self.assertNotEqual(conflict.returncode, 0)
            self.assertIn("revision_conflict", conflict.stderr)
            self.assertEqual(saved.read_bytes(), finished)
