"""Admin reporting endpoints."""

from typing import Any, Literal

from fastapi import Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from questionair import reporting


class ReportGradeItem(BaseModel):
    field_id: str
    earned: float
    possible: float
    answers: list[str]
    explanation: str | None = None


class ReportGrade(BaseModel):
    earned: float
    possible: float
    percentage: float | None
    passed: bool | None
    items: list[ReportGradeItem] | None = None


class AttemptSummary(BaseModel):
    id: str
    form_id: str
    revision: str
    status: Literal["submitted", "expired"]
    answers: dict[str, Any]
    result: ReportGrade | None
    created_at: str
    updated_at: str


class ResultsPage(BaseModel):
    items: list[AttemptSummary]
    next_cursor: str | None


class CompletionCounts(BaseModel):
    active: int
    submitted: int
    expired: int


class FieldAnalytics(BaseModel):
    responses: int
    scored: int
    correct: int
    accuracy: float | None


class FormAnalytics(BaseModel):
    counts: CompletionCounts
    completion_rate: float | None
    mean_percentage: float | None
    score_histogram: list[int]
    fields: dict[str, FieldAnalytics]


def register(router):
    @router.get(
        "/forms/{form_id}/results",
        response_model=ResultsPage,
        response_model_exclude_unset=True,
    )
    def results(
        form_id: str,
        request: Request,
        revision: str | None = None,
        after: str | None = None,
        limit: int = Query(25, ge=1, le=100),
    ):
        return reporting.results(
            request.app.state.services,
            form_id,
            revision=revision,
            after=after,
            limit=limit,
        )

    @router.get("/forms/{form_id}/analytics", response_model=FormAnalytics)
    def analytics(form_id: str, request: Request, revision: str | None = None):
        return reporting.analytics(
            request.app.state.services, form_id, revision=revision
        )

    @router.get("/forms/{form_id}/exports")
    def exports(
        form_id: str,
        request: Request,
        format: Literal["csv", "jsonl"],
        revision: str | None = None,
    ):
        rows = reporting.export_rows(
            request.app.state.services, form_id, format, revision=revision
        )
        return StreamingResponse(
            rows,
            media_type="text/csv" if format == "csv" else "application/x-ndjson",
            headers={
                "Content-Disposition": f'attachment; filename="responses.{format}"'
            },
        )
