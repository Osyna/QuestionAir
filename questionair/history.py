"""Import aggregate history only. Never infer respondents for question_stats."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .errors import ConflictError, DefinitionError


def import_progress(bank, path):
    path = Path(path).resolve(strict=True)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    fingerprint = digest.hexdigest()
    with (
        closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source,
        closing(bank._connect()) as target,
        target,
    ):
        source.execute("PRAGMA query_only=ON")
        source.execute("PRAGMA trusted_schema=OFF")
        source.execute("BEGIN")
        if (
            source.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='quiz_attempts'"
            ).fetchone()
            is None
        ):
            raise DefinitionError("legacy quiz_attempts table not found")
        target.execute("BEGIN IMMEDIATE")
        if target.execute(
            "SELECT 1 FROM legacy_imports WHERE source_hash=?", (fingerprint,)
        ).fetchone():
            raise ConflictError("legacy history already imported")
        target.execute(
            "INSERT INTO legacy_imports VALUES (?,?)",
            (fingerprint, datetime.now(timezone.utc).isoformat()),
        )
        count = 0
        for date, subject, score, total, correct in source.execute(
            "SELECT quiz_date,subject,score,total_questions,correct_answers FROM quiz_attempts ORDER BY id"
        ):
            record = {
                "origin": "legacy",
                "quiz_date": date,
                "subject": subject,
                "score": score,
                "total_questions": total,
                "correct_answers": correct,
            }
            target.execute(
                "INSERT INTO legacy_summaries(source_hash,summary_json) VALUES (?,?)",
                (fingerprint, json.dumps(record, allow_nan=False)),
            )
            count += 1
    return {"origin": "legacy", "imported": count}
