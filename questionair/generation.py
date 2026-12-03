"""Reviewable generation batches and atomic deduplicated acceptance."""

import base64
import binascii
import json
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass

from .errors import ConflictError, DefinitionError, NotFoundError
from .model import Question, validate_question
from .storage import question_fingerprint


def _question(value):
    if not isinstance(value, dict):
        raise DefinitionError("Invalid candidate question", path="question")
    try:
        question = Question(**value)
        validate_question(question)
    except (TypeError, ValueError) as exc:
        raise DefinitionError("Invalid candidate question", path="question") from exc
    return question


def _fingerprint(question):
    return question_fingerprint(
        question.subject, question.question_text, question.choices, question.answers
    )


@dataclass(frozen=True)
class GenerationBatch:
    source_hash: str
    model: str
    count: int
    language: str
    candidates: list[Question]


class GenerationService:
    def __init__(self, store):
        self.store = store

    def stage(self, batch):
        batch_id = str(uuid.uuid4())
        candidates = []
        for question in batch.candidates:
            validate_question(question)
            document = asdict(question)
            document.pop("id")
            document.pop("uid")
            candidates.append(
                {
                    "id": str(uuid.uuid4()),
                    "state": "pending",
                    "question": document,
                    "fingerprint": _fingerprint(question),
                }
            )
        metadata = {
            "model": batch.model,
            "count": batch.count,
            "language": batch.language,
        }
        with closing(self.store._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO generation_batches (id,state,source_hash,metadata_json,candidates_json,version) VALUES (?, 'pending', ?, ?, ?, 0)",
                (
                    batch_id,
                    batch.source_hash,
                    json.dumps(metadata),
                    json.dumps(candidates),
                ),
            )
        return self.get(batch_id)

    @staticmethod
    def _get(conn, batch_id):
        row = conn.execute(
            "SELECT id,state,source_hash,metadata_json,candidates_json,version FROM generation_batches WHERE id=?",
            (batch_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError("Generation batch not found", code="not_found")
        return {
            "id": row[0],
            "state": row[1],
            "source_hash": row[2],
            "metadata": json.loads(row[3]),
            "candidates": json.loads(row[4]),
            "version": row[5],
        }

    def get(self, batch_id):
        with closing(self.store._connect()) as conn:
            return self._get(conn, batch_id)

    def list(self, after=None, limit=25):
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise DefinitionError("Invalid limit", path="limit")
        if after is not None:
            try:
                value = json.loads(
                    base64.b64decode(
                        after + "=" * (-len(after) % 4), altchars=b"-_", validate=True
                    )
                )
                if (
                    not isinstance(value, list)
                    or len(value) != 1
                    or not isinstance(value[0], str)
                ):
                    raise ValueError
                after = value[0]
            except (ValueError, TypeError, UnicodeDecodeError, binascii.Error):
                raise DefinitionError("Invalid cursor", path="after") from None
        with closing(self.store._connect()) as conn:
            ids = [
                row[0]
                for row in conn.execute(
                    "SELECT id FROM generation_batches WHERE id > ? ORDER BY id LIMIT ?",
                    (after or "", limit + 1),
                )
            ]
            items = [self._get(conn, batch_id) for batch_id in ids[:limit]]
        cursor = (
            base64.urlsafe_b64encode(
                json.dumps([ids[limit - 1]], separators=(",", ":")).encode()
            )
            .decode()
            .rstrip("=")
            if len(ids) > limit
            else None
        )
        return {"items": items, "next_cursor": cursor}

    def edit_candidate(self, batch_id, candidate_id, version, question, state):
        if state not in ("pending", "rejected"):
            raise DefinitionError("Invalid candidate state", path="state")
        question = _question(question)
        with closing(self.store._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                batch = self._get(conn, batch_id)
                if batch["state"] != "pending" or batch["version"] != version:
                    raise ConflictError("Generation batch version or state conflict")
                candidate = next(
                    (
                        item
                        for item in batch["candidates"]
                        if item["id"] == candidate_id
                    ),
                    None,
                )
                if candidate is None:
                    raise NotFoundError("Candidate not found", code="not_found")
                if question.source_file != candidate["question"]["source_file"]:
                    raise DefinitionError(
                        "Source provenance cannot be changed",
                        path="question.source_file",
                    )
                candidate.update(
                    question={
                        key: value
                        for key, value in asdict(question).items()
                        if key not in ("id", "uid")
                    },
                    state=state,
                    fingerprint=_fingerprint(question),
                )
                conn.execute(
                    "UPDATE generation_batches SET candidates_json=?, version=version+1 WHERE id=?",
                    (json.dumps(batch["candidates"]), batch_id),
                )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return self.get(batch_id)

    def accept(self, batch_id, version, candidate_ids):
        if (
            not isinstance(candidate_ids, list)
            or not candidate_ids
            or not all(isinstance(item, str) for item in candidate_ids)
            or len(set(candidate_ids)) != len(candidate_ids)
        ):
            raise DefinitionError("Select distinct candidate IDs", path="candidate_ids")
        selection = sorted(candidate_ids)
        with closing(self.store._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                batch = self._get(conn, batch_id)
                metadata = batch["metadata"]
                if batch["state"] == "accepted":
                    if metadata["selection"] != selection:
                        raise ConflictError(
                            "Generation batch already accepted with a different selection"
                        )
                    conn.commit()
                    return batch
                if batch["version"] != version:
                    raise ConflictError("Generation batch version conflict")
                by_id = {
                    candidate["id"]: candidate for candidate in batch["candidates"]
                }
                if any(
                    item not in by_id or by_id[item]["state"] != "pending"
                    for item in selection
                ):
                    raise DefinitionError(
                        "Selection contains unknown or rejected candidates",
                        path="candidate_ids",
                    )
                accepted = {}
                for candidate_id in selection:
                    question = _question(by_id[candidate_id]["question"])
                    fingerprint = _fingerprint(question)
                    row = conn.execute(
                        "SELECT question_uid FROM question_fingerprints WHERE fingerprint=?",
                        (fingerprint,),
                    ).fetchone()
                    uid = (
                        row[0]
                        if row
                        else self.store._insert_question(
                            conn, question, str(uuid.uuid4())
                        )
                    )
                    accepted[candidate_id] = uid
                metadata.update(
                    selection=selection,
                    accepted_uids=accepted,
                    result_version=batch["version"] + 1,
                )
                conn.execute(
                    "UPDATE generation_batches SET state='accepted', metadata_json=?, version=version+1 WHERE id=?",
                    (json.dumps(metadata), batch_id),
                )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return self.get(batch_id)
