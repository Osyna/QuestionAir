"""Revision-bound durable respondent attempts."""

import hashlib
import json
import secrets
import sqlite3
import uuid
from collections.abc import Callable
from contextlib import closing
from datetime import datetime, timedelta

from .bank import DatabaseManager
from .errors import AnswerError, ConflictError, DefinitionError, NotFoundError
from .forms import Form


def _json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def bank_questions_document(questions):
    fields, items = [], {}
    for question in questions:
        field_id = "q_" + question.uid.replace("-", "_")
        fields.append(
            {
                "id": field_id,
                "type": "single" if len(question.answers) == 1 else "multiple",
                "prompt": question.question_text,
                "choices": [
                    {"value": value, "label": label}
                    for value, label in question.choices.items()
                ],
            }
        )
        items[field_id] = {"answers": question.answers, "points": 1}
    return {
        "schema_version": 2,
        "id": "quiz_" + uuid.uuid4().hex,
        "title": "Quiz",
        "fields": fields,
        "assessment": {
            "items": items,
            "mode": "exact",
            "feedback": "after_submit",
            "pass_percent": 100,
        },
    }


def _field(field):
    result = {
        "id": field.id,
        "type": field.kind,
        "prompt": field.prompt,
        "required": field.required,
    }
    if field.choices:
        result["choices"] = [
            {
                "value": value,
                "label": label,
                **(
                    {"help": field.choice_help[value]}
                    if value in field.choice_help
                    else {}
                ),
            }
            for value, label in field.choices.items()
        ]
    for name in ("help", "placeholder"):
        value = getattr(field, name)
        if value is not None:
            result[name] = value
    if field.constraints:
        result["constraints"] = dict(field.constraints)
    if field.has_default:
        result["default"] = field.default
    if field.kind == "repeat":
        result.update(
            fields=[_field(child) for child in field.fields],
            min_items=field.min_items,
            max_items=field.max_items,
        )
    return result


def _public(form, session):
    authored = form.to_dict()
    return {
        "schema_version": 2,
        "id": form.id,
        "title": form.locales.get(session.locale, {}).get("title", authored["title"]),
        "default_locale": form.default_locale,
        "fields": [_field(f) for f in session._fields],
        "pages": session.pages,
    }


def _state(row, form, session):
    result = json.loads(row["result_json"]) if row["result_json"] else None
    return {
        "id": row["id"],
        "form_id": row["form_id"],
        "revision": row["revision"],
        "version": row["version"],
        "status": row["status"],
        "current": _field(session.current)
        if row["status"] == "active" and session.current
        else None,
        "answers": session.snapshot(),
        "computed": session.computed,
        "pages": session.pages,
        "progress": session.progress,
        "deadline": row["deadline"],
        "result": result["grade"] if result else None,
    }


def _not_found():
    return NotFoundError("Attempt not found", code="not_found")


def apply_action(session, operation, *, field_id=None, value=None):
    if operation in ("submit", "skip") and (
        session.current is None or session.current.id != field_id
    ):
        raise AnswerError("Field is not current", field_id, code="unknown_field")
    if operation == "submit":
        session.submit(value)
    elif operation == "revise":
        session.revise(field_id, value)
    elif operation == "skip":
        session.skip()
    elif operation == "clear":
        session.clear(field_id)
    elif operation == "previous":
        session.previous()
    else:
        raise AnswerError("Unknown operation")


def finalize(form, session, *, allow_incomplete=False):
    from .scoring import score

    if form.assessment is None and not allow_incomplete:
        form.validate(session.snapshot())
    grade = score(form, session.snapshot(), allow_incomplete=allow_incomplete)
    return grade.to_dict() if grade else None


class AttemptOperations:
    store: DatabaseManager
    clock: Callable[[], datetime]
    compile_form: Callable[[object], Form]

    def _row(self, conn, attempt_id, token=None):
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM attempts WHERE id = ?", (attempt_id,)
        ).fetchone()
        if row is None or (
            token is not None
            and not secrets.compare_digest(
                row["token_hash"], hashlib.sha256(token.encode()).hexdigest()
            )
        ):
            raise _not_found()
        return row

    def _session(self, row):
        form = self.compile_form(json.loads(row["assessment_json"]))
        return form, form.restore(json.loads(row["checkpoint_json"]))

    def _terminal(self, conn, row, status, now):
        form, session = self._session(row)
        grade = finalize(form, session, allow_incomplete=status == "expired")
        payload = {
            "grade": grade,
            "submitted_version": row["version"],
        }
        version = row["version"] + 1
        updated = conn.execute(
            "UPDATE attempts SET status=?,version=?,result_json=?,updated_at=? WHERE id=? AND version=? AND status='active'",
            (
                status,
                version,
                _json(payload),
                now.isoformat(),
                row["id"],
                row["version"],
            ),
        ).rowcount
        if updated:
            conn.execute(
                "INSERT INTO attempt_events (attempt_id,seq,kind,field_id,occurred_at) VALUES (?,?,?,?,?)",
                (row["id"], version, status, None, now.isoformat()),
            )
        return bool(updated)

    def reconcile_expired(self, now, *, form_id=None):
        with closing(self.store._connect()) as conn:
            sql = "SELECT id FROM attempts WHERE status='active' AND deadline IS NOT NULL AND deadline <= ?"
            args = [now.isoformat()]
            if form_id is not None:
                sql += " AND form_id=?"
                args.append(form_id)
            ids = [row[0] for row in conn.execute(sql, args)]
        for attempt_id in ids:
            with closing(self.store._connect()) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = self._row(conn, attempt_id)
                except NotFoundError:
                    continue
                if (
                    row["status"] == "active"
                    and row["deadline"]
                    and datetime.fromisoformat(row["deadline"]) <= now
                ):
                    self._terminal(conn, row, "expired", now)

    def _create_attempt(self, conn, form, locale, seed, now):
        session = form.session(locale=locale, seed=seed)
        attempt_id, token = str(uuid.uuid4()), secrets.token_urlsafe(32)
        assessment = form.to_dict().get("assessment")
        seconds = assessment.get("time_limit_seconds") if assessment else None
        deadline = (
            (now + timedelta(seconds=seconds)).isoformat()
            if seconds is not None
            else None
        )
        conn.execute(
            "INSERT INTO attempts (id,form_id,revision,token_hash,version,status,checkpoint_json,assessment_json,result_json,created_at,updated_at,deadline) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                attempt_id,
                form.id,
                form.revision,
                hashlib.sha256(token.encode()).hexdigest(),
                0,
                "active",
                _json(session.checkpoint()),
                _json(form.to_dict()),
                None,
                now.isoformat(),
                now.isoformat(),
                deadline,
            ),
        )
        row = self._row(conn, attempt_id)
        return {
            "id": attempt_id,
            "token": token,
            "state": _state(row, form, session),
            "definition": _public(form, session),
        }

    def start_attempt(self, form_id, revision=None, locale=None, seed=None):
        now = self.clock()
        with closing(self.store._connect()) as conn, conn:
            if revision is None:
                row = conn.execute(
                    "SELECT f.document_json FROM publications p JOIN forms f ON f.form_id=p.form_id AND f.revision=p.revision WHERE p.form_id=?",
                    (form_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT document_json FROM forms WHERE form_id=? AND revision=? AND state='published'",
                    (form_id, revision),
                ).fetchone()
            if row is None:
                raise NotFoundError("Published form not found", code="not_found")
            return self._create_attempt(
                conn, self.compile_form(json.loads(row[0])), locale, seed, now
            )

    def start_quiz(self, *, subject=None, tags=(), count, seed=None, locale=None):
        if type(count) is not int or not 1 <= count <= 100:
            raise DefinitionError("Count must be between 1 and 100", "count")
        if seed is not None and type(seed) is not int:
            raise DefinitionError("Seed must be an integer", "seed")
        seed = seed if seed is not None else secrets.randbits(64)
        questions = self.store.select_questions(
            {"subject": subject, "tags": tags}, count=count, seed=seed
        )
        if len(questions) < count:
            raise DefinitionError(
                f"Only {len(questions)} questions available",
                "count",
                code="insufficient_questions",
            )
        form = self.compile_form(bank_questions_document(questions))
        now = self.clock()
        with closing(self.store._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO forms (form_id,revision,document_json,state,created_at) VALUES (?,?,?,?,?)",
                (
                    form.id,
                    form.revision,
                    _json(form.to_dict()),
                    "draft",
                    now.isoformat(),
                ),
            )
            return self._create_attempt(conn, form, locale, seed, now)

    def get_attempt(self, attempt_id, token):
        with closing(self.store._connect()) as conn:
            self._row(conn, attempt_id, token)
        self.reconcile_expired(self.clock())
        with closing(self.store._connect()) as conn:
            row = self._row(conn, attempt_id, token)
            form, session = self._session(row)
            return {
                "state": _state(row, form, session),
                "definition": _public(form, session),
            }

    def mutate_attempt(
        self,
        attempt_id,
        token,
        version,
        operation,
        *,
        field_id=None,
        value=None,
        checkpoint=None,
    ):
        with closing(self.store._connect()) as conn:
            original = self._row(conn, attempt_id, token)
        now = self.clock()
        self.reconcile_expired(now)
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._row(conn, attempt_id, token)
            now = self.clock()
            if (
                row["status"] == "active"
                and row["deadline"]
                and datetime.fromisoformat(row["deadline"]) <= now
            ):
                self._terminal(conn, row, "expired", now)
                conn.commit()
                row = self._row(conn, attempt_id, token)
            if operation == "submission" and row["status"] in ("submitted", "expired"):
                result = json.loads(row["result_json"])
                if version == row["version"] or (
                    (row["status"] == "submitted" or original["status"] == "active")
                    and version == result["submitted_version"]
                ):
                    form, session = self._session(row)
                    return _state(row, form, session)
            if row["version"] != version:
                raise ConflictError(
                    "Attempt version does not match", code="state_conflict"
                )
            if row["status"] != "active":
                raise ConflictError(
                    "Attempt is already terminal", code="state_conflict"
                )
            form, session = self._session(row)
            if operation == "submission":
                self._terminal(conn, row, "submitted", now)
            else:
                if operation == "checkpoint":
                    session = form.restore(checkpoint)
                    original = json.loads(row["checkpoint_json"])
                    if (
                        session.seed != original["seed"]
                        or session.locale != original["locale"]
                    ):
                        raise ConflictError(
                            "Checkpoint changes attempt configuration",
                            code="revision_conflict",
                        )
                else:
                    apply_action(session, operation, field_id=field_id, value=value)
                updated = conn.execute(
                    "UPDATE attempts SET version=version+1,checkpoint_json=?,updated_at=? WHERE id=? AND version=? AND status='active'",
                    (_json(session.checkpoint()), now.isoformat(), attempt_id, version),
                ).rowcount
                if not updated:
                    raise ConflictError(
                        "Attempt version does not match", code="state_conflict"
                    )
                conn.execute(
                    "INSERT INTO attempt_events (attempt_id,seq,kind,field_id,occurred_at) VALUES (?,?,?,?,?)",
                    (attempt_id, version + 1, operation, field_id, now.isoformat()),
                )
            row = self._row(conn, attempt_id, token)
            form, session = self._session(row)
            return _state(row, form, session)

    def delete_attempt(self, attempt_id, token=None):
        with closing(self.store._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._row(conn, attempt_id, token)
            conn.execute("DELETE FROM attempts WHERE id = ?", (attempt_id,))
