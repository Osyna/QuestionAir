"""Capability-protected respondent endpoints and public transport models."""

import math
import secrets
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictInt, model_validator


class Choice(BaseModel):
    value: str
    label: str
    help: str | None = None


class Constraints(BaseModel):
    min: float | None = None
    max: float | None = None
    min_length: int | None = None
    max_length: int | None = None
    min_selected: int | None = None
    max_selected: int | None = None


class PublicField(BaseModel):
    id: str
    type: str
    prompt: str
    required: bool = True
    choices: list[Choice] | None = None
    help: str | None = None
    placeholder: str | None = None
    constraints: Constraints | None = None
    default: Any = None
    fields: list["PublicField"] | None = None
    min_items: int | None = None
    max_items: int | None = None


class Page(BaseModel):
    id: str
    title: str
    field_ids: list[str]


class PublicDefinition(BaseModel):
    schema_version: int
    id: str
    title: str
    default_locale: str
    fields: list[PublicField]
    pages: list[Page]


class Progress(BaseModel):
    answered: int
    visible: int
    total_known: int


class GradeItem(BaseModel):
    field_id: str
    earned: float
    possible: float
    answers: list[str] | None = None
    selected: Any = None
    explanation: str | None = None
    correct: bool | None = None


class Result(BaseModel):
    earned: float
    possible: float
    percentage: float | None
    passed: bool | None
    items: list[GradeItem] | None = None


class AttemptState(BaseModel):
    id: str
    form_id: str
    revision: str
    version: int
    status: Literal["active", "submitted", "expired"]
    current: PublicField | None
    answers: dict[str, Any]
    computed: dict[str, Any]
    pages: list[Page]
    progress: Progress
    deadline: str | None
    result: Result | None


class AttemptCreated(BaseModel):
    id: str
    token: str
    state: AttemptState
    definition: PublicDefinition


class AttemptRead(BaseModel):
    state: AttemptState
    definition: PublicDefinition


class AttemptCreate(BaseModel):
    revision: str | None = None
    locale: str | None = None
    seed: StrictInt | None = None


class QuizCreate(BaseModel):
    subject: str | None = None
    tags: list[str] = Field(default_factory=list)
    count: StrictInt = Field(ge=1, le=100)
    seed: StrictInt | None = None
    locale: str | None = None


class AnswerMutation(BaseModel):
    version: StrictInt = Field(ge=0)
    field_id: str
    operation: Literal["submit", "revise", "skip", "clear"] = "submit"
    value: Any = None

    @model_validator(mode="after")
    def validate_value(self):
        if (self.operation in ("submit", "revise")) != (
            "value" in self.model_fields_set
        ):
            raise ValueError("value is required only for submit or revise")
        return self


class Navigation(BaseModel):
    version: StrictInt = Field(ge=0)
    direction: Literal["previous"]


class Submission(BaseModel):
    version: StrictInt = Field(ge=0)


class Cursor(BaseModel):
    next_id: str | None
    display_id: str | None


class Checkpoint(BaseModel):
    schema_version: StrictInt
    form_id: str
    revision: str
    locale: str
    seed: StrictInt
    answers: dict[str, Any]
    skipped: list[str]
    computed: dict[str, Any]
    cursor: Cursor


class CheckpointMutation(BaseModel):
    version: StrictInt = Field(ge=0)
    checkpoint: Checkpoint


def register(app, admin_token):
    router = APIRouter(prefix="/api/v1")
    attempts = OrderedDict()
    lock = threading.Lock()

    def limit(request: Request):
        now = time.monotonic()
        ip = request.client.host if request.client else ""
        with lock:
            entries = attempts.setdefault(ip, deque())
            attempts.move_to_end(ip)
            if len(attempts) > 10000:
                attempts.popitem(last=False)
            while entries and entries[0] <= now - 60:
                entries.popleft()
            if len(entries) >= 30:
                raise HTTPException(
                    429,
                    "Too many requests",
                    headers={
                        "Retry-After": str(max(1, math.ceil(entries[0] + 60 - now)))
                    },
                )
            entries.append(now)

    def bearer(authorization: str | None = Header(default=None)):
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(
                401, "Authentication required", headers={"WWW-Authenticate": "Bearer"}
            )
        return token

    @router.post(
        "/forms/{form_id}/attempts",
        response_model=AttemptCreated,
        response_model_exclude_unset=True,
        status_code=201,
        dependencies=[Depends(limit)],
    )
    def create_attempt(
        form_id: str, data: AttemptCreate, request: Request, response: Response
    ):
        result = request.app.state.services.start_attempt(
            form_id, data.revision, data.locale, data.seed
        )
        response.headers["Location"] = "/api/v1/attempts/" + result["id"]
        return result

    @router.post(
        "/quiz-attempts",
        response_model=AttemptCreated,
        response_model_exclude_unset=True,
        status_code=201,
        dependencies=[Depends(limit)],
    )
    def create_quiz(data: QuizCreate, request: Request, response: Response):
        result = request.app.state.services.start_quiz(
            subject=data.subject,
            tags=data.tags,
            count=data.count,
            seed=data.seed,
            locale=data.locale,
        )
        response.headers["Location"] = "/api/v1/attempts/" + result["id"]
        return result

    @router.get(
        "/attempts/{attempt_id}",
        response_model=AttemptRead,
        response_model_exclude_unset=True,
    )
    def get_attempt(attempt_id: str, request: Request, token: str = Depends(bearer)):
        return request.app.state.services.get_attempt(attempt_id, token)

    @router.put(
        "/attempts/{attempt_id}/answers",
        response_model=AttemptState,
        response_model_exclude_unset=True,
    )
    def answer(
        attempt_id: str,
        data: AnswerMutation,
        request: Request,
        token: str = Depends(bearer),
    ):
        return request.app.state.services.mutate_attempt(
            attempt_id,
            token,
            data.version,
            data.operation,
            field_id=data.field_id,
            value=data.value,
        )

    @router.post(
        "/attempts/{attempt_id}/navigation",
        response_model=AttemptState,
        response_model_exclude_unset=True,
    )
    def navigate(
        attempt_id: str,
        data: Navigation,
        request: Request,
        token: str = Depends(bearer),
    ):
        return request.app.state.services.mutate_attempt(
            attempt_id, token, data.version, "previous"
        )

    @router.put(
        "/attempts/{attempt_id}/checkpoint",
        response_model=AttemptState,
        response_model_exclude_unset=True,
    )
    def checkpoint(
        attempt_id: str,
        data: CheckpointMutation,
        request: Request,
        token: str = Depends(bearer),
    ):
        return request.app.state.services.mutate_attempt(
            attempt_id,
            token,
            data.version,
            "checkpoint",
            checkpoint=data.checkpoint.model_dump(),
        )

    @router.post(
        "/attempts/{attempt_id}/submission",
        response_model=AttemptState,
        response_model_exclude_unset=True,
    )
    def submit(
        attempt_id: str,
        data: Submission,
        request: Request,
        token: str = Depends(bearer),
    ):
        return request.app.state.services.mutate_attempt(
            attempt_id, token, data.version, "submission"
        )

    @router.delete("/attempts/{attempt_id}", status_code=204)
    def delete(attempt_id: str, request: Request, token: str = Depends(bearer)):
        is_admin = bool(admin_token) and secrets.compare_digest(
            token.encode(), admin_token.encode()
        )
        request.app.state.services.delete_attempt(
            attempt_id, None if is_admin else token
        )
        return Response(status_code=204)

    app.include_router(router)
