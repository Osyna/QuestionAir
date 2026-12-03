"""Author-only, in-memory previews using the respondent session engine."""

import json
import time
import uuid
from collections import OrderedDict
from threading import RLock

from fastapi import Request, Response
from pydantic import BaseModel, StrictInt, StrictStr

from backend.respondent import (
    AnswerMutation,
    AttemptRead,
    AttemptState,
    Navigation,
    PublicDefinition,
    Submission,
)

from questionair.attempts import _public, _state, apply_action, finalize
from questionair.diagnostics import diagnostics
from questionair.errors import ConflictError, DefinitionError, NotFoundError


class PreviewStore:
    def __init__(self, capacity=64, ttl=1800, clock=time.monotonic):
        self.capacity, self.ttl, self.clock = capacity, ttl, clock
        self.entries = OrderedDict()
        self.lock = RLock()

    def put(self, key, value):
        with self.lock:
            self.entries[key] = (self.clock(), value)
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)

    def get(self, key):
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            now = self.clock()
            if now - entry[0] >= self.ttl:
                del self.entries[key]
                return None
            self.entries[key] = (now, entry[1])
            self.entries.move_to_end(key)
            return entry[1]

    def delete(self, key):
        with self.lock:
            if self.get(key) is None:
                return False
            del self.entries[key]
            return True


class PreviewCreate(BaseModel):
    definition: dict
    locale: StrictStr | None = None
    seed: StrictInt | None = None


class Diagnostic(BaseModel):
    code: str
    path: str | None
    message: str
    severity: str


class PreviewCreated(BaseModel):
    id: str
    state: AttemptState
    definition: PublicDefinition
    diagnostics: list[Diagnostic]


def register(router):
    store = PreviewStore()

    def find(preview_id):
        preview = store.get(preview_id)
        if preview is None:
            raise NotFoundError("Preview not found", code="not_found")
        return preview

    def state(preview):
        return _state(preview["row"], preview["form"], preview["session"])

    def check(preview, version, submission=False):
        row = preview["row"]
        if submission and row["status"] == "submitted":
            result = json.loads(row["result_json"])
            if version in (row["version"], result["submitted_version"]):
                return False
        if row["version"] != version or row["status"] != "active":
            raise ConflictError("Preview version or state does not match")
        return True

    @router.post(
        "/previews",
        status_code=201,
        response_model=PreviewCreated,
        response_model_exclude_unset=True,
    )
    def create_preview(request: Request, response: Response, body: PreviewCreate):
        if body.definition.get("schema_version") != 2:
            raise DefinitionError(
                "Preview requires a version 2 definition", "schema_version"
            )
        form = request.app.state.services.compile_form(body.definition)
        session = form.session(locale=body.locale, seed=body.seed)
        preview_id = str(uuid.uuid4())
        row = {
            "id": preview_id,
            "form_id": form.id,
            "revision": form.revision,
            "version": 0,
            "status": "active",
            "deadline": None,
            "result_json": None,
        }
        preview = {"row": row, "form": form, "session": session}
        store.put(preview_id, preview)
        response.headers["Location"] = f"/api/v1/previews/{preview_id}"
        return {
            "id": preview_id,
            "state": state(preview),
            "definition": _public(form, session),
            "diagnostics": diagnostics(form),
        }

    @router.get(
        "/previews/{preview_id}",
        response_model=AttemptRead,
        response_model_exclude_unset=True,
    )
    def get_preview(preview_id: str):
        with store.lock:
            preview = find(preview_id)
            return {
                "state": state(preview),
                "definition": _public(preview["form"], preview["session"]),
            }

    @router.delete("/previews/{preview_id}", status_code=204)
    def delete_preview(preview_id: str):
        if not store.delete(preview_id):
            raise NotFoundError("Preview not found", code="not_found")
        return Response(status_code=204)

    @router.post(
        "/previews/{preview_id}/answers",
        response_model=AttemptState,
        response_model_exclude_unset=True,
    )
    def answer_preview(preview_id: str, body: AnswerMutation):
        with store.lock:
            preview = find(preview_id)
            check(preview, body.version)
            apply_action(
                preview["session"],
                body.operation,
                field_id=body.field_id,
                value=body.value,
            )
            preview["row"]["version"] += 1
            return state(preview)

    @router.post(
        "/previews/{preview_id}/navigation",
        response_model=AttemptState,
        response_model_exclude_unset=True,
    )
    def navigate_preview(preview_id: str, body: Navigation):
        with store.lock:
            preview = find(preview_id)
            check(preview, body.version)
            apply_action(preview["session"], body.direction)
            preview["row"]["version"] += 1
            return state(preview)

    @router.post(
        "/previews/{preview_id}/submission",
        response_model=AttemptState,
        response_model_exclude_unset=True,
    )
    def submit_preview(preview_id: str, body: Submission):
        with store.lock:
            preview = find(preview_id)
            if check(preview, body.version, submission=True):
                form, session, row = preview["form"], preview["session"], preview["row"]
                grade = finalize(form, session)
                row["result_json"] = json.dumps(
                    {
                        "grade": grade,
                        "submitted_version": row["version"],
                    }
                )
                row["status"] = "submitted"
                row["version"] += 1
            return state(preview)
