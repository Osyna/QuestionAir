"""Bounded bank discovery and reproducible, unpublished selection recipes."""

import json
from contextlib import closing

from .errors import ConflictError, NotFoundError
from .interchange import question_record
from .services import _cursor_decode, _cursor_encode


def search(bank, query="", *, tags=(), subject=None, after=None, limit=25):
    rows, cursor = bank.search_page(
        query, tags=tags, subject=subject, after=after, limit=limit
    )
    return {
        "items": [question_record(q) | {"uid": q.uid} for q in rows],
        "next_cursor": cursor,
    }


def save_recipe(store, recipe):
    document = json.dumps(
        recipe,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    with closing(store._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute(
            "INSERT INTO recipes(id,document_json) VALUES (?,?) ON CONFLICT(id) DO NOTHING",
            (recipe["id"], document),
        ).rowcount:
            if (
                conn.execute(
                    "SELECT document_json FROM recipes WHERE id=?", (recipe["id"],)
                ).fetchone()[0]
                != document
            ):
                raise ConflictError("Recipe ID already exists", "id")
    return recipe


def get_recipe(store, recipe_id):
    with closing(store._connect()) as conn:
        row = conn.execute(
            "SELECT document_json FROM recipes WHERE id=?", (recipe_id,)
        ).fetchone()
    if row is None:
        raise NotFoundError("Recipe not found")
    return json.loads(row[0])


def recipes(store, after, limit):
    key = _cursor_decode(after, 1)[0] if after is not None else ""
    with closing(store._connect()) as conn:
        rows = conn.execute(
            "SELECT id,document_json FROM recipes WHERE id>? ORDER BY id LIMIT ?",
            (key, limit + 1),
        ).fetchall()
    return {
        "items": [json.loads(row[1]) for row in rows[:limit]],
        "next_cursor": _cursor_encode([rows[limit - 1][0]])
        if len(rows) > limit
        else None,
    }


def instantiate(services, recipe_id):
    from .attempts import bank_questions_document

    recipe = get_recipe(services.store, recipe_id)
    selection = services.store.select_questions(
        {key: recipe[key] for key in ("query", "tags", "subject")},
        count=recipe["count"],
        seed=recipe["seed"],
    )
    document = bank_questions_document(selection)
    document["title"] = recipe["title"]
    saved = services.save_form(document)
    return {"form_id": saved["form_id"], "revision": saved["revision"]}
