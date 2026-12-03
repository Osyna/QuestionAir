"""Application operations shared by adapters."""

import base64
import binascii
import hashlib
import json
import math
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timezone
from threading import RLock

from .attempts import AttemptOperations
from .errors import DefinitionError, NotFoundError
from .forms import Form, _canonical
from .schema import FieldRegistry


def _cursor_decode(cursor, size=2):
    try:
        value = json.loads(
            base64.b64decode(
                cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True
            )
        )
        if (
            not isinstance(value, list)
            or len(value) != size
            or not all(isinstance(v, str) for v in value)
        ):
            raise ValueError
        return value
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error):
        raise DefinitionError("Invalid cursor", path="cursor") from None


def _cursor_encode(value):
    return (
        base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def _is_json(value, active=None):
    if value is None or type(value) in (str, bool, int):
        return True
    if type(value) is float:
        return math.isfinite(value)
    if type(value) not in (list, dict):
        return False
    active = set() if active is None else active
    identity = id(value)
    if identity in active:
        return False
    active.add(identity)
    try:
        if type(value) is list:
            return all(_is_json(item, active) for item in value)
        return all(
            type(key) is str and _is_json(item, active) for key, item in value.items()
        )
    finally:
        active.remove(identity)


class Services(AttemptOperations):
    def __init__(self, store, clock=None, *, registry=None):
        if registry is not None and not isinstance(registry, FieldRegistry):
            raise DefinitionError("expected a FieldRegistry", "registry")
        self.store = store
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.registry = registry if registry is not None else FieldRegistry()
        self._form_cache = OrderedDict()
        self._form_cache_lock = RLock()

    def compile_form(self, document):
        registry = self.registry
        if not _is_json(document):
            return Form(document, registry=registry)
        if isinstance(document, dict):
            normalized = dict(document)
            normalized.setdefault("default_locale", "en")
            normalized.setdefault("locales", {})
            normalized.setdefault("pages", [])
            normalized.setdefault("assessment", None)
            form_id = normalized.get("id")
            if not isinstance(form_id, str):
                return Form(document, registry=registry)
        else:
            normalized = document
            form_id = None
        try:
            revision = hashlib.sha256(
                _canonical(normalized).encode("utf-8")
            ).hexdigest()
        except UnicodeError as exc:
            raise DefinitionError("definition must contain valid Unicode") from exc
        key = (form_id or revision, revision, registry.version)
        with self._form_cache_lock:
            if key in self._form_cache:
                self._form_cache.move_to_end(key)
                return self._form_cache[key]
            form = Form(document, registry=registry)
            self._form_cache[key] = form
            if len(self._form_cache) > 128:
                self._form_cache.popitem(last=False)
            return form

    def save_form(self, document):
        if not isinstance(document, dict) or document.get("schema_version") != 2:
            raise DefinitionError("An authored form must use schema version 2")
        form = self.compile_form(document)
        authored = form.to_dict()
        encoded = json.dumps(
            authored,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        with closing(self.store._connect()) as conn, conn:
            conn.execute(
                "INSERT OR IGNORE INTO forms (form_id, revision, document_json, state, created_at) VALUES (?, ?, ?, ?, ?)",
                (form.id, form.revision, encoded, "draft", self.clock().isoformat()),
            )
        return self.get_form(form.id, form.revision)

    def get_form(self, form_id, revision):
        with closing(self.store._connect()) as conn:
            row = conn.execute(
                "SELECT document_json, state, created_at FROM forms WHERE form_id = ? AND revision = ?",
                (form_id, revision),
            ).fetchone()
        if row is None:
            raise NotFoundError("Form revision not found", code="not_found")
        return {
            "form_id": form_id,
            "revision": revision,
            "document": json.loads(row[0]),
            "state": row[1],
            "created_at": row[2],
        }

    def publish_form(self, form_id, revision):
        with closing(self.store._connect()) as conn, conn:
            row = conn.execute(
                "SELECT document_json FROM forms WHERE form_id = ? AND revision = ?",
                (form_id, revision),
            ).fetchone()
            if row is None:
                raise NotFoundError("Form revision not found", code="not_found")
            self.compile_form(json.loads(row[0]))
            conn.execute(
                "UPDATE forms SET state = 'published' WHERE form_id = ? AND revision = ?",
                (form_id, revision),
            )
            conn.execute(
                "INSERT INTO publications (form_id, revision) VALUES (?, ?) ON CONFLICT(form_id) DO UPDATE SET revision = excluded.revision",
                (form_id, revision),
            )
        return self.get_form(form_id, revision)

    def list_forms(self, cursor=None, limit=25):
        if (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= 100
        ):
            raise DefinitionError("Limit must be between 1 and 100", path="limit")
        after = _cursor_decode(cursor) if cursor is not None else ["", ""]
        with closing(self.store._connect()) as conn:
            rows = conn.execute(
                "SELECT form_id, revision, document_json, state, created_at FROM forms WHERE (form_id, revision) > (?, ?) ORDER BY form_id, revision LIMIT ?",
                (*after, limit + 1),
            ).fetchall()
        more = len(rows) > limit
        rows = rows[:limit]
        items = [
            {
                "form_id": row[0],
                "revision": row[1],
                "document": json.loads(row[2]),
                "state": row[3],
                "created_at": row[4],
            }
            for row in rows
        ]
        return {
            "items": items,
            "next_cursor": _cursor_encode([rows[-1][0], rows[-1][1]]) if more else None,
        }
