import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from QuestionGenerator.keyword_extractor import KeywordExtractor
from QuestionGenerator.qcm_generator import QCMGenerator
from QuestionGenerator.main import main


def response(count=1):
    return json.dumps(
        {
            "questions": [
                {
                    "subject": "Cloud",
                    "keywords": ["aws"],
                    "question_id": f"Q{i}",
                    "question_text": "What is S3?",
                    "choices": {
                        "A": "storage",
                        "B": "compute",
                        "C": "database",
                        "D": "network",
                    },
                    "answers": ["A"],
                }
                for i in range(count)
            ]
        }
    )


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.generator = QCMGenerator.__new__(QCMGenerator)
        self.generator.logger = logging.getLogger(__name__)
        self.generator.keyword_extractor = KeywordExtractor()
        self.generator.model = "test"
        self.generator.count = 1
        self.generator.language = "English"
        self.generator.db_manager = Mock()
        self.generator.client = Mock()

    def test_generation_uses_schema_count_language_and_saves_batch(self):
        self.generator.count = 2
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "note.md"
            path.write_text("S3 stores objects.", encoding="utf-8")
            self.generator.client.chat.return_value = {
                "message": {"content": response(2)}
            }
            self.assertTrue(self.generator.process_folder(str(path)))
        request = self.generator.client.chat.call_args.kwargs
        self.assertEqual(request["format"]["properties"]["questions"]["minItems"], 2)
        self.assertIn("English", request["messages"][0]["content"])
        saved = self.generator.db_manager.insert_questions.call_args.args[0]
        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0].answers, ["A"])

    def test_malformed_or_incomplete_batches_never_save(self):
        malformed = json.loads(response())
        malformed["questions"][0]["answers"] = ["Z"]
        for content in ("not json", response(0), json.dumps(malformed)):
            with (
                self.subTest(content=content),
                tempfile.TemporaryDirectory() as directory,
            ):
                path = Path(directory) / "note.md"
                path.write_text("S3 stores objects.", encoding="utf-8")
                self.generator.client.chat.return_value = {
                    "message": {"content": content}
                }
                self.assertFalse(self.generator.process_folder(str(path)))
                self.generator.db_manager.insert_questions.assert_not_called()

    def test_batch_failure_returns_nonzero_from_cli(self):
        self.generator.db_manager.insert_questions.side_effect = RuntimeError(
            "database unavailable"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "note.md"
            path.write_text("S3 stores objects.", encoding="utf-8")
            self.generator.client.chat.return_value = {
                "message": {"content": response()}
            }
            with patch(
                "QuestionGenerator.qcm_generator.QCMGenerator",
                return_value=self.generator,
            ):
                self.assertEqual(main([str(path), "--count", "1"]), 1)
        self.generator.db_manager.insert_questions.assert_called_once()

    def test_count_out_of_range_is_rejected(self):
        with self.assertRaises(SystemExit) as result:
            main([".", "--count", "26"])
        self.assertEqual(result.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
