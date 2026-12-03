"""Seed a disposable E2E database; never open a user's database."""

import json
import sys
from pathlib import Path

import hashlib

from questionair.bank import DatabaseManager
from questionair.generation import GenerationBatch, GenerationService
from questionair.model import Question
from questionair.services import Services

store = DatabaseManager(sys.argv[1])
try:
    services = Services(store)
    document = json.loads(
        Path("tests/fixtures/v2-intake.json").read_text(encoding="utf-8")
    )
    form = services.save_form(document)
    services.publish_form(form["form_id"], form["revision"])
    store.insert_questions(
        [
            Question(
                subject="Field notes",
                keywords=["measurements"],
                question_id=f"fixture-{i}",
                question_text=f"Which unit measures illuminance? ({i})",
                question_type="QCM",
                choices={"A": "Lux", "B": "Hertz", "C": "Kelvin"},
                answers=["A"],
                source_file="fixture",
                created_at="2026-01-01T00:00:00+00:00",
            )
            for i in range(1, 6)
        ]
    )
    candidate = Question(
        subject="Field notes",
        keywords=["measurements"],
        question_id="review-candidate",
        question_text="Review candidate illuminance",
        question_type="QCM",
        choices={"A": "Lux", "B": "Hertz", "C": "Kelvin"},
        answers=["A"],
        source_file="fixture",
        created_at="2026-01-01T00:00:00+00:00",
    )
    GenerationService(store).stage(
        GenerationBatch(
            source_hash=hashlib.sha256(b"synthetic e2e source").hexdigest(),
            model="fixture",
            count=1,
            language="English",
            candidates=[candidate],
        )
    )
finally:
    store.close()
