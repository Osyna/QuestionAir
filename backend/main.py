import os
import logging
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import uvicorn
from fastapi import (
    APIRouter,
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt, StrictStr
from starlette.exceptions import HTTPException as StarletteHTTPException

from questionair.bank import DatabaseManager
from questionair.errors import ConflictError, NotFoundError, QuestionAirError
from questionair.services import Services
from questionair.services import _cursor_decode, _cursor_encode
from questionair.storage import SCHEMA_VERSION
from backend import discovery, generation, previews, reporting, respondent


@dataclass(frozen=True)
class Settings:
    db_path: str | None = "data/qcm_database.db"
    origins: tuple[str, ...] = ("http://localhost:3000", "http://127.0.0.1:3000")
    admin_token: str | None = None
    enable_legacy_api: bool = False

    @classmethod
    def from_env(cls):
        return cls(
            db_path=os.environ.get("QUESTIONAIR_DB", "data/qcm_database.db"),
            origins=tuple(
                origin.strip()
                for origin in os.environ.get(
                    "QUESTIONAIR_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
                ).split(",")
                if origin.strip()
            ),
            admin_token=os.environ.get("QUESTIONAIR_ADMIN_TOKEN"),
            enable_legacy_api=os.environ.get("QUESTIONAIR_ENABLE_LEGACY_API", "0")
            == "1",
        )


def error_response(status, code, message, path=None, headers=None):
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "path": path}},
        headers=headers,
    )


class BodyLimit:
    def __init__(self, app, limit=1024 * 1024):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            length = 0
        if length > self.limit:
            return await error_response(
                413, "body_too_large", "Request body is too large"
            )(scope, receive, send)
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.limit:
                return await error_response(
                    413, "body_too_large", "Request body is too large"
                )(scope, receive, send)
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


class QuizQuestion(BaseModel):
    id: int
    subject: str
    question_text: str
    choices: Dict[str, str]


class SubmittedAnswer(BaseModel):
    question_id: StrictInt = Field(gt=0, le=2**63 - 1)
    selected_answers: List[StrictStr]


class QuizSubmission(BaseModel):
    answers: List[SubmittedAnswer]


class AuthoredField(BaseModel):
    model_config = {"extra": "allow"}
    id: str
    type: str
    prompt: str


class AuthoredDefinition(BaseModel):
    model_config = {"extra": "allow"}
    schema_version: int
    id: str
    title: str
    fields: list[AuthoredField]
    default_locale: str
    locales: dict
    pages: list[respondent.Page]
    assessment: dict | None


class FormRevision(BaseModel):
    form_id: str
    revision: str
    document: AuthoredDefinition
    state: str
    created_at: str


class FormRevisionPage(BaseModel):
    items: list[FormRevision]
    next_cursor: str | None


class FacetPage(BaseModel):
    items: list[str]
    next_cursor: str | None


def create_app(
    settings: Settings | None = None, *, services: Services | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        if not settings.admin_token or len(settings.admin_token) < 32:
            raise RuntimeError(
                "QUESTIONAIR_ADMIN_TOKEN must contain at least 32 characters"
            )
        owned = services is None
        app.state.services = (
            services
            if services is not None
            else Services(
                DatabaseManager(
                    settings.db_path
                    if settings.db_path is not None
                    else "data/qcm_database.db"
                )
            )
        )
        try:
            yield
        finally:
            if owned:
                app.state.services.store.close()

    app = FastAPI(title="QuestionAir", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.origins),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(BodyLimit)

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        started = time.monotonic()
        request_id = uuid.uuid4().hex
        response = await call_next(request)
        route = request.scope.get("route")
        logging.getLogger("questionair.http").info(
            "request_id=%s route=%s status=%s elapsed_ms=%.1f",
            request_id,
            getattr(route, "path", "<unmatched>"),
            response.status_code,
            (time.monotonic() - started) * 1000,
        )
        response.headers["X-Request-ID"] = request_id
        return response

    @app.get("/health/live")
    def health_live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def health_ready():
        try:
            store = app.state.services.store
            connection = (
                store._connect()
                if store._memory_uri
                else sqlite3.connect(
                    Path(store.db_path).resolve().as_uri() + "?mode=ro",
                    uri=True,
                    timeout=5,
                )
            )
            with closing(connection) as conn:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                conn.execute("SELECT 1").fetchone()
                if version != SCHEMA_VERSION:
                    return error_response(503, "not_ready", "Service unavailable")
        except (sqlite3.Error, AttributeError):
            return error_response(503, "not_ready", "Service unavailable")
        return {"status": "ok"}

    def facet_page(query, cursor, limit):
        after = _cursor_decode(cursor, size=1)[0] if cursor is not None else ""
        with closing(app.state.services.store._connect()) as conn:
            values = [row[0] for row in conn.execute(query, (after, limit + 1))]
        more = len(values) > limit
        values = values[:limit]
        return {
            "items": values,
            "next_cursor": _cursor_encode([values[-1]]) if more else None,
        }

    @app.get("/api/v1/subjects", response_model=FacetPage)
    def public_subjects(
        cursor: str | None = None, limit: int = Query(25, ge=1, le=100)
    ):
        return facet_page(
            "SELECT DISTINCT subject FROM questions WHERE subject > ? ORDER BY subject LIMIT ?",
            cursor,
            limit,
        )

    @app.get("/api/v1/tags", response_model=FacetPage)
    def public_tags(cursor: str | None = None, limit: int = Query(25, ge=1, le=100)):
        return facet_page(
            "SELECT DISTINCT tag FROM question_tags WHERE tag > ? ORDER BY tag LIMIT ?",
            cursor,
            limit,
        )

    respondent.register(app, settings.admin_token)

    @app.exception_handler(QuestionAirError)
    async def domain_error(request: Request, exc: QuestionAirError):
        status = (
            404
            if isinstance(exc, NotFoundError)
            else 409
            if isinstance(exc, ConflictError)
            else 422
        )
        return error_response(status, exc.code, str(exc), exc.path)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return error_response(422, "invalid_request", "Invalid request")

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request: Request, exc: sqlite3.OperationalError):
        if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) in (
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED,
        ):
            return error_response(
                503, "database_busy", "Database temporarily unavailable"
            )
        return error_response(500, "internal_error", "Internal server error")

    def admin(authorization: str | None = Header(default=None)):
        scheme, _, token = (authorization or "").partition(" ")
        if (
            scheme.lower() != "bearer"
            or not token
            or not settings.admin_token
            or not secrets.compare_digest(token.encode(), settings.admin_token.encode())
        ):
            raise HTTPException(
                status_code=401,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return error_response(
            exc.status_code,
            "unauthorized"
            if exc.status_code == 401
            else "not_found"
            if exc.status_code == 404
            else "rate_limit_exceeded"
            if exc.status_code == 429
            else "invalid_request",
            str(exc.detail),
            headers=exc.headers,
        )

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(admin)])

    @router.post(
        "/forms",
        status_code=201,
        response_model=FormRevision,
        response_model_exclude_unset=True,
    )
    def save_form(response: Response, document: dict = Body(...)):
        result = app.state.services.save_form(document)
        response.headers["Location"] = (
            f"/api/v1/forms/{result['form_id']}/revisions/{result['revision']}"
        )
        return result

    @router.get(
        "/forms", response_model=FormRevisionPage, response_model_exclude_unset=True
    )
    def list_forms(cursor: str | None = None, limit: int = Query(25, ge=1, le=100)):
        return app.state.services.list_forms(cursor, limit)

    @router.get(
        "/forms/{form_id}/revisions/{revision}",
        response_model=FormRevision,
        response_model_exclude_unset=True,
    )
    def get_form(form_id: str, revision: str):
        return app.state.services.get_form(form_id, revision)

    @router.post(
        "/forms/{form_id}/revisions/{revision}/publication",
        status_code=201,
        response_model=FormRevision,
        response_model_exclude_unset=True,
    )
    def publish_form(form_id: str, revision: str, response: Response):
        result = app.state.services.publish_form(form_id, revision)
        response.headers["Location"] = f"/api/v1/forms/{form_id}/revisions/{revision}"
        return result

    for extension in (discovery, generation, reporting, previews):
        extension.register(router)

    app.include_router(router)

    if settings.enable_legacy_api:
        legacy = APIRouter()

        @legacy.get("/quiz/generate")
        @legacy.get("/quiz/questions", response_model=List[QuizQuestion])
        def generate_quiz(
            num_questions: int = Query(10, gt=0, le=50),
            subject: Optional[str] = None,
            keywords: Optional[List[str]] = Query(None),
            shuffle: bool = True,
        ):
            questions = app.state.services.store.load_questions(
                limit=num_questions, subject=subject, keywords=keywords, shuffle=shuffle
            )
            return [vars(question) for question in questions]

        @legacy.get("/subjects")
        def get_subjects():
            return app.state.services.store.get_subjects()

        @legacy.get("/keywords")
        def get_keywords():
            return app.state.services.store.get_keywords()

        @legacy.get("/questions/random")
        def get_random_question(
            subject: Optional[str] = None, keywords: Optional[List[str]] = Query(None)
        ):
            question = app.state.services.store.load_random_question(subject, keywords)
            if not question:
                raise HTTPException(
                    status_code=404, detail="No matching questions found"
                )
            return vars(question)

        @legacy.post("/quiz/grade")
        def grade_quiz(submission: QuizSubmission):
            answers = submission.answers
            ids = [answer.question_id for answer in answers]
            if not ids or len(ids) > 50 or len(set(ids)) != len(ids):
                raise HTTPException(
                    status_code=422, detail="Submit 1 to 50 distinct questions"
                )
            questions = app.state.services.store.load_questions_by_ids(ids)
            if len(questions) != len(ids):
                raise HTTPException(status_code=404, detail="Question not found")
            results = []
            for answer in answers:
                question = questions[answer.question_id]
                selected = answer.selected_answers
                keys = set(selected)
                if len(keys) != len(selected) or not keys.issubset(question.choices):
                    raise HTTPException(
                        status_code=422, detail="Invalid selected answers"
                    )
                results.append(
                    {
                        "question_id": answer.question_id,
                        "correct": keys == set(question.answers),
                        "answers": question.answers,
                    }
                )
            return {
                "score": sum(result["correct"] for result in results),
                "total": len(results),
                "results": results,
            }

        @legacy.get("/stats")
        def get_stats():
            return app.state.services.store.get_stats()

        app.include_router(legacy)
    return app


app = create_app()

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
