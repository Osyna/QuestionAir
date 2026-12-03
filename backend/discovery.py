from fastapi import Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from questionair import discovery


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    title: str = Field(min_length=1)
    query: str = Field(default="", max_length=256)
    subject: str | None = None
    tags: list[str] = Field(default_factory=list)
    count: int = Field(ge=1, le=100)
    seed: int


class BankQuestion(BaseModel):
    uid: str
    question_id: str
    subject: str
    keywords: list[str]
    question_text: str
    question_type: str
    choices: dict[str, str]
    answers: list[str]
    source_file: str
    created_at: str


class QuestionPage(BaseModel):
    items: list[BankQuestion]
    next_cursor: str | None


class RecipePage(BaseModel):
    items: list[Recipe]
    next_cursor: str | None


class DraftRef(BaseModel):
    form_id: str
    revision: str


def register(router):
    @router.get("/questions", response_model=QuestionPage)
    def questions(
        request: Request,
        q: str = Query("", max_length=256),
        tag: list[str] | None = Query(None),
        subject: str | None = None,
        after: str | None = None,
        limit: int = Query(25, ge=1, le=100),
    ):
        return discovery.search(
            request.app.state.services.store,
            q,
            tags=tag or (),
            subject=subject,
            after=after,
            limit=limit,
        )

    @router.post("/recipes", response_model=Recipe, status_code=201)
    def save(request: Request, recipe: Recipe, response: Response):
        saved = discovery.save_recipe(
            request.app.state.services.store, recipe.model_dump()
        )
        response.headers["Location"] = f"/api/v1/recipes/{recipe.id}"
        return saved

    @router.get("/recipes", response_model=RecipePage)
    def recipes(
        request: Request, after: str | None = None, limit: int = Query(25, ge=1, le=100)
    ):
        return discovery.recipes(request.app.state.services.store, after, limit)

    @router.get("/recipes/{recipe_id}", response_model=Recipe)
    def recipe(request: Request, recipe_id: str):
        return discovery.get_recipe(request.app.state.services.store, recipe_id)

    @router.post(
        "/recipes/{recipe_id}/drafts", response_model=DraftRef, status_code=201
    )
    def draft(request: Request, recipe_id: str, response: Response):
        created = discovery.instantiate(request.app.state.services, recipe_id)
        response.headers["Location"] = (
            f"/api/v1/forms/{created['form_id']}/revisions/{created['revision']}"
        )
        return created
