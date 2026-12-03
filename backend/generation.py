"""Author-only generation batch endpoints; authorization belongs to the router."""

from typing import Literal

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

from questionair.generation import GenerationService


class CandidateQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: StrictStr
    keywords: list[StrictStr]
    question_id: StrictStr
    question_text: StrictStr
    question_type: StrictStr
    choices: dict[StrictStr, StrictStr]
    answers: list[StrictStr]
    source_file: StrictStr
    created_at: StrictStr


class GenerationCandidate(BaseModel):
    id: str
    state: Literal["pending", "rejected"]
    question: CandidateQuestion
    fingerprint: str


class GenerationMetadata(BaseModel):
    model: str
    count: int
    language: str
    selection: list[str] | None = None
    accepted_uids: dict[str, str] | None = None
    result_version: int | None = None


class GenerationBatchRecord(BaseModel):
    id: str
    state: Literal["pending", "accepted"]
    source_hash: str
    metadata: GenerationMetadata
    candidates: list[GenerationCandidate]
    version: int


class GenerationBatchPage(BaseModel):
    items: list[GenerationBatchRecord]
    next_cursor: str | None


class CandidateEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictInt = Field(ge=0)
    question: CandidateQuestion
    state: Literal["pending", "rejected"]


class Acceptance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictInt = Field(ge=0)
    candidate_ids: list[StrictStr]


def register(router):
    @router.get("/generation-batches", response_model=GenerationBatchPage)
    def list_batches(request: Request, after: str | None = None, limit: int = 25):
        return GenerationService(request.app.state.services.store).list(after, limit)

    @router.get("/generation-batches/{batch_id}", response_model=GenerationBatchRecord)
    def get_batch(batch_id: str, request: Request):
        return GenerationService(request.app.state.services.store).get(batch_id)

    @router.patch(
        "/generation-batches/{batch_id}/candidates/{candidate_id}",
        response_model=GenerationBatchRecord,
    )
    def edit_candidate(
        batch_id: str, candidate_id: str, body: CandidateEdit, request: Request
    ):
        return GenerationService(request.app.state.services.store).edit_candidate(
            batch_id, candidate_id, body.version, body.question.model_dump(), body.state
        )

    @router.post(
        "/generation-batches/{batch_id}/acceptance",
        response_model=GenerationBatchRecord,
    )
    def accept(batch_id: str, body: Acceptance, request: Request):
        return GenerationService(request.app.state.services.store).accept(
            batch_id, body.version, body.candidate_ids
        )
