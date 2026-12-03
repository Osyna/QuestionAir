"""Streaming legacy question records and revision-preserving archives."""

import hashlib
import json
import uuid
from contextlib import closing
from dataclasses import fields
from datetime import datetime, timezone

from .errors import ConflictError
from .model import Question, validate_question

_FIELDS = tuple(field.name for field in fields(Question) if field.init)
_MAX_LINE = 10 * 1024 * 1024


def question_record(question):
    return {name: getattr(question, name) for name in _FIELDS}


def records(path):
    created = datetime.now(timezone.utc).isoformat()
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or "id" in row or "uid" in row:
                    raise ValueError("expected a question object without a database id")
                question = Question(
                    **(
                        {
                            "question_type": "QCM",
                            "keywords": [],
                            "source_file": path.name,
                            "created_at": created,
                        }
                        | row
                    )
                )
                validate_question(question)
                yield question
            except (TypeError, ValueError) as error:
                raise ValueError(f"{path}:{number}: {error}") from error


def _encoded(kind, payload):
    return (
        json.dumps(
            {"kind": kind, "payload": payload},
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def archive_export(bank, stream):
    digest = hashlib.sha256()
    count = 0

    def emit(kind, payload):
        nonlocal count
        line = _encoded(kind, payload)
        if len(line) > _MAX_LINE:
            raise ValueError("archive record exceeds 10 MiB")
        stream.write(line)
        digest.update(line)
        count += 1

    with closing(bank._connect()) as conn:
        conn.execute("BEGIN")
        emit("header", {"format": "questionair-archive", "version": 1})
        for row in conn.execute("SELECT * FROM questions ORDER BY id"):
            question = bank._row_to_question(row)
            emit("question", question_record(question) | {"uid": question.uid})
        for form_id, revision, document, state in conn.execute(
            "SELECT form_id,revision,document_json,state FROM forms ORDER BY form_id,revision"
        ):
            emit(
                "form",
                {
                    "form_id": form_id,
                    "revision": revision,
                    "document": json.loads(document),
                    "state": state,
                },
            )
        for form_id, revision in conn.execute(
            "SELECT form_id,revision FROM publications ORDER BY form_id"
        ):
            emit("publication", {"form_id": form_id, "revision": revision})
    stream.write(_encoded("end", {"records": count, "sha256": digest.hexdigest()}))


def archive_import(bank, stream):
    from .forms import Form

    digest = hashlib.sha256()
    count = 0
    phase = 0
    with closing(bank._connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            number = 0
            while True:
                line = stream.readline(_MAX_LINE + 1)
                if not line:
                    raise ValueError(
                        f"archive line {number + 1}: missing archive end record"
                    )
                number += 1
                if len(line) > _MAX_LINE or not line.endswith(b"\n"):
                    raise ValueError(
                        f"archive line {number}: oversized or unterminated record"
                    )
                try:
                    record = json.loads(line)
                    if (
                        not isinstance(record, dict)
                        or set(record) != {"kind", "payload"}
                        or not isinstance(record["payload"], dict)
                    ):
                        raise ValueError("invalid archive record")
                    kind, payload = record["kind"], record["payload"]
                    if kind == "end":
                        if (
                            phase == 0
                            or payload
                            != {"records": count, "sha256": digest.hexdigest()}
                            or stream.read(1)
                        ):
                            raise ValueError("invalid archive end record")
                        break
                    digest.update(line)
                    count += 1
                    if phase == 0:
                        if kind != "header" or payload != {
                            "format": "questionair-archive",
                            "version": 1,
                        }:
                            raise ValueError("unsupported archive header")
                        phase = 1
                    elif kind == "question" and phase <= 1:
                        if set(payload) != set(_FIELDS) | {"uid"}:
                            raise ValueError("invalid question record")
                        uid = payload["uid"]
                        if not isinstance(uid, str) or str(uuid.UUID(uid)) != uid:
                            raise ValueError("invalid question UID")
                        question = Question(**{name: payload[name] for name in _FIELDS})
                        validate_question(question)
                        old = conn.execute(
                            "SELECT * FROM questions WHERE uid=?", (uid,)
                        ).fetchone()
                        if old:
                            if question_record(
                                bank._row_to_question(old)
                            ) != question_record(question):
                                raise ConflictError("question UID conflict")
                        else:
                            bank._insert_question(conn, question, uid)
                    elif kind == "form" and phase <= 2:
                        phase = 2
                        if set(payload) != {
                            "form_id",
                            "revision",
                            "document",
                            "state",
                        } or payload["state"] not in ("draft", "published"):
                            raise ValueError("invalid form record")
                        form = Form(payload["document"])
                        if (
                            form.id != payload["form_id"]
                            or form.revision != payload["revision"]
                        ):
                            raise ValueError("form identity or revision mismatch")
                        document = json.dumps(
                            form.to_dict(),
                            sort_keys=True,
                            separators=(",", ":"),
                            ensure_ascii=False,
                            allow_nan=False,
                        )
                        old = conn.execute(
                            "SELECT document_json,state FROM forms WHERE form_id=? AND revision=?",
                            (form.id, form.revision),
                        ).fetchone()
                        if old:
                            if (
                                json.loads(old[0]) != json.loads(document)
                                or old[1] != payload["state"]
                            ):
                                raise ConflictError(
                                    "form revision conflict", code="revision_conflict"
                                )
                        else:
                            conn.execute(
                                "INSERT INTO forms VALUES (?,?,?,?,?)",
                                (
                                    form.id,
                                    form.revision,
                                    document,
                                    payload["state"],
                                    datetime.now(timezone.utc).isoformat(),
                                ),
                            )
                    elif kind == "publication" and phase <= 3:
                        phase = 3
                        if set(payload) != {"form_id", "revision"}:
                            raise ValueError("invalid publication record")
                        form = conn.execute(
                            "SELECT state FROM forms WHERE form_id=? AND revision=?",
                            (payload["form_id"], payload["revision"]),
                        ).fetchone()
                        if not form or form[0] != "published":
                            raise ValueError(
                                "publication must reference published form"
                            )
                        old = conn.execute(
                            "SELECT revision FROM publications WHERE form_id=?",
                            (payload["form_id"],),
                        ).fetchone()
                        if old and old[0] != payload["revision"]:
                            raise ConflictError(
                                "publication conflict", code="revision_conflict"
                            )
                        if not old:
                            conn.execute(
                                "INSERT INTO publications VALUES (?,?)",
                                (payload["form_id"], payload["revision"]),
                            )
                    else:
                        raise ValueError("unexpected archive record")
                except ConflictError as error:
                    raise ConflictError(
                        f"archive line {number}: {error}", code=error.code
                    ) from error
                except (TypeError, KeyError, ValueError, UnicodeDecodeError) as error:
                    raise ValueError(f"archive line {number}: {error}") from error
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
