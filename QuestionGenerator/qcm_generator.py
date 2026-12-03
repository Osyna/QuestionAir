import hashlib
import json
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from questionair.bank import DatabaseManager
from questionair.generation import GenerationBatch, GenerationService
from questionair.model import Question, validate_question

from .keyword_extractor import KeywordExtractor
from .logging_config import setup_logger
from .utils.utilities import scan_folder


CHOICES = ("A", "B", "C", "D")
CHOICE_KEYS = frozenset(CHOICES)


@lru_cache(maxsize=25)
def response_schema(count):
    text = {"type": "string", "minLength": 1}
    question = {
        "type": "object",
        "properties": {
            "subject": text,
            "keywords": {"type": "array", "minItems": 1, "items": text},
            "question_id": text,
            "question_text": text,
            "choices": {
                "type": "object",
                "properties": {key: text for key in CHOICES},
                "required": list(CHOICES),
                "additionalProperties": False,
            },
            "answers": {
                "type": "array",
                "minItems": 1,
                "maxItems": 1,
                "items": {"type": "string", "enum": list(CHOICES)},
            },
        },
        "additionalProperties": False,
    }
    question["required"] = list(question["properties"])
    return {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "items": question,
                "minItems": count,
                "maxItems": count,
            }
        },
        "required": ["questions"],
        "additionalProperties": False,
    }


class QCMGenerator:
    def __init__(
        self,
        model: str = "llama3.1:latest",
        count: int = 5,
        language: str = "French",
        *,
        client=None,
        db_manager=None,
    ):
        if not 1 <= count <= 25:
            raise ValueError("count must be between 1 and 25")
        if not language.strip():
            raise ValueError("language must not be empty")
        self.model = model
        self.count = count
        self.language = language
        self.db_manager = db_manager if db_manager is not None else DatabaseManager()
        if client is None:
            import ollama

            client = ollama.Client(timeout=120)
        self.client = client
        self.keyword_extractor = KeywordExtractor()
        self.logger = setup_logger("qcm_generator")

    def generate_file(self, file_path: str) -> GenerationBatch:
        raw = Path(file_path).read_bytes()
        content = raw.decode("utf-8")
        if not content.strip():
            raise ValueError("Source file is empty")
        keywords = self.keyword_extractor.extract_keywords(content, num_keywords=5)
        response = self.client.chat(
            model=self.model,
            format=response_schema(self.count),
            messages=[
                {
                    "role": "system",
                    "content": f"Generate {self.count} multiple-choice questions in {self.language} using only the supplied note. Each question must have four choices and one correct answer.",
                },
                {
                    "role": "user",
                    "content": f"Suggested keywords: {', '.join(keywords)}\n\nNote:\n{content}",
                },
            ],
        )
        questions = self.parse_response(
            response["message"]["content"], Path(file_path).name
        )
        return GenerationBatch(
            hashlib.sha256(raw).hexdigest(),
            self.model,
            self.count,
            self.language,
            questions,
        )

    def parse_response(self, response: str, source_file: str):
        payload = json.loads(response)
        if not isinstance(payload, dict) or set(payload) != {"questions"}:
            raise ValueError("expected a questions object")
        rows = payload["questions"]
        if not isinstance(rows, list) or len(rows) != self.count:
            raise ValueError(f"expected {self.count} questions")
        questions = []
        ids = set()
        created_at = datetime.now(timezone.utc).isoformat()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("invalid question fields")
            question = Question(
                **row,
                question_type="QCM",
                source_file=str(source_file),
                created_at=created_at,
            )
            validate_question(question)
            if (
                not question.keywords
                or not all(word.strip() for word in question.keywords)
                or question.choices.keys() != CHOICE_KEYS
                or len(question.answers) != 1
                or question.question_id in ids
            ):
                raise ValueError("invalid multiple-choice question")
            ids.add(question.question_id)
            questions.append(question)
        return questions

    def process_folder(self, folder_path: str, *, review=False, cancelled=None):
        files = scan_folder(folder_path)
        if not files:
            self.logger.error("No Markdown files found")
            return False
        total = 0
        failed = 0
        for file_path in files:
            if cancelled is not None and cancelled():
                return False
            try:
                batch = self.generate_file(file_path)
                if review:
                    GenerationService(self.db_manager).stage(batch)
                else:
                    self.db_manager.insert_questions(batch.candidates)
            except Exception:
                self.logger.error("Generation or save failed for a source file")
                failed += 1
                continue
            total += len(batch.candidates)
        self.logger.info(
            "%s %d questions from %d files; %d files failed",
            "Staged" if review else "Saved",
            total,
            len(files),
            failed,
        )
        return failed == 0
