import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ArchiveCommandTests(unittest.TestCase):
    def test_pipe_binary_archive_and_atomic_import(self):
        fixture = Path(__file__).resolve().parents[1] / "examples" / "bank.jsonl"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cmd = [sys.executable, "-m", "questionair", "--db"]
            first, second = root / "first", root / "second"
            subprocess.run([*cmd, first, "import", fixture], check=True)
            data = subprocess.check_output([*cmd, first, "archive-export"])
            path = root / "archive.jsonl"
            path.write_bytes(data.rsplit(b"\n", 2)[0] + b"\n")
            failed = subprocess.run(
                [*cmd, second, "archive-import", path], capture_output=True
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(
                json.loads(subprocess.check_output([*cmd, second, "stats"]))[
                    "total_questions"
                ],
                0,
            )
            path.write_bytes(data)
            for _ in range(2):
                subprocess.run([*cmd, second, "archive-import", path], check=True)
            self.assertEqual(
                subprocess.check_output([*cmd, second, "export"]),
                subprocess.check_output([*cmd, first, "export"]),
            )
