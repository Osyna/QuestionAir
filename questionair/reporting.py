"""Reporting over durable attempts; exports do not include capabilities."""

import csv
import io
import json
from contextlib import closing

from .errors import DefinitionError, NotFoundError
from .services import _cursor_decode, _cursor_encode


_COLUMNS = "id, form_id, revision, status, checkpoint_json, result_json, created_at, updated_at, assessment_json"


def _prepare(services, form_id):
    services.reconcile_expired(services.clock(), form_id=form_id)
    with closing(services.store._connect()) as conn:
        row = conn.execute(
            "SELECT 1 FROM forms WHERE form_id = ? LIMIT 1", (form_id,)
        ).fetchone()
    if row is None:
        raise NotFoundError("Form not found", code="not_found")


def _where(form_id, revision, terminal=False):
    conditions = ["form_id = ?"]
    args = [form_id]
    if revision is not None:
        conditions.append("revision = ?")
        args.append(revision)
    if terminal:
        conditions.append("status IN ('submitted', 'expired')")
    return " AND ".join(conditions), args


def _record(row):
    checkpoint = json.loads(row[4])
    metadata = json.loads(row[5]) if row[5] else {}
    return {
        "id": row[0],
        "form_id": row[1],
        "revision": row[2],
        "status": row[3],
        "answers": checkpoint.get("answers", {}),
        "result": metadata.get("grade"),
        "created_at": row[6],
        "updated_at": row[7],
    }


def results(services, form_id, *, revision=None, after=None, limit=25):
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise DefinitionError("Limit must be between 1 and 100", path="limit")
    cursor = _cursor_decode(after) if after is not None else ["", ""]
    _prepare(services, form_id)
    where, args = _where(form_id, revision, terminal=True)
    with closing(services.store._connect()) as conn:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM attempts WHERE {where} AND (created_at, id) > (?, ?) ORDER BY created_at, id LIMIT ?",
            (*args, *cursor, limit + 1),
        ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [_record(row) for row in rows],
        "next_cursor": _cursor_encode([rows[-1][6], rows[-1][0]]) if more else None,
    }


def analytics(services, form_id, *, revision=None):
    _prepare(services, form_id)
    where, args = _where(form_id, revision)
    counts = {"active": 0, "submitted": 0, "expired": 0}
    fields = {}
    histogram = [0] * 5
    percentage_sum = 0
    percentage_count = 0
    with closing(services.store._connect()) as conn:
        for row in conn.execute(f"SELECT {_COLUMNS} FROM attempts WHERE {where}", args):
            counts[row[3]] += 1
            if row[3] == "active":
                continue
            item = _record(row)
            for field_id in item["answers"]:
                fields.setdefault(
                    field_id,
                    {"responses": 0, "scored": 0, "correct": 0, "accuracy": None},
                )["responses"] += 1
            grade = item["result"]
            if grade and grade.get("percentage") is not None:
                percentage = grade["percentage"]
                percentage_sum += percentage
                percentage_count += 1
                histogram[min(int(percentage // 20), 4)] += 1
            if row[8]:
                from .scoring import score

                form = services.compile_form(json.loads(row[8]))
                detail = score(form, item["answers"], allow_incomplete=True)
                if detail is not None:
                    for field_id, earned, possible, _, _ in detail.items:
                        entry = fields.setdefault(
                            field_id,
                            {
                                "responses": 0,
                                "scored": 0,
                                "correct": 0,
                                "accuracy": None,
                            },
                        )
                        entry["scored"] += 1
                        entry["correct"] += earned == possible
    for entry in fields.values():
        entry["accuracy"] = (
            entry["correct"] / entry["scored"] if entry["scored"] else None
        )
    total = sum(counts.values())
    return {
        "counts": counts,
        "completion_rate": counts["submitted"] / total if total else None,
        "mean_percentage": percentage_sum / percentage_count
        if percentage_count
        else None,
        "score_histogram": histogram,
        "fields": fields,
    }


def _csv_cell(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        value = "'" + value
    return value


def export_rows(services, form_id, format, *, revision=None):
    if format not in ("csv", "jsonl"):
        raise DefinitionError("Format must be csv or jsonl", path="format")
    _prepare(services, form_id)
    where, args = _where(form_id, revision, terminal=True)

    def generate():
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        columns = (
            "id",
            "form_id",
            "revision",
            "status",
            "created_at",
            "updated_at",
            "earned",
            "possible",
            "percentage",
            "passed",
            "field_id",
            "answer",
        )
        if format == "csv":
            writer.writerow(columns)
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
        with closing(services.store._connect()) as conn:
            for row in conn.execute(
                f"SELECT {_COLUMNS} FROM attempts WHERE {where} ORDER BY created_at, id",
                args,
            ):
                item = _record(row)
                if format == "jsonl":
                    yield (
                        json.dumps(item, ensure_ascii=False, separators=(",", ":"))
                        + "\n"
                    )
                    continue
                grade = item["result"] or {}
                base = [item[key] for key in columns[:6]] + [
                    grade.get(key) for key in columns[6:10]
                ]
                for field_id, answer in (
                    item["answers"].items() if item["answers"] else [(None, None)]
                ):
                    writer.writerow(
                        [_csv_cell(value) for value in (*base, field_id, answer)]
                    )
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate()

    return generate()
