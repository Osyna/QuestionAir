from dataclasses import dataclass, field


@dataclass
class Question:
    subject: str
    keywords: list[str]
    question_id: str
    question_text: str
    question_type: str
    choices: dict[str, str]
    answers: list[str]
    source_file: str
    created_at: str
    id: int | None = field(default=None, init=False, repr=False, compare=False)
    uid: str | None = field(default=None, init=False, repr=False, compare=False)


def validate_question(question: Question) -> None:
    """Validate a question before writing it to the bank."""
    for name in (
        "subject",
        "question_id",
        "question_text",
        "question_type",
        "source_file",
        "created_at",
    ):
        if not isinstance(getattr(question, name), str):
            raise ValueError(f"{name} must be a string")
        if (
            name in ("subject", "question_id", "question_text")
            and not getattr(question, name).strip()
        ):
            raise ValueError(f"{name} must not be blank")
    if not isinstance(question.keywords, list) or not all(
        isinstance(item, str) for item in question.keywords
    ):
        raise ValueError("keywords must be a list of strings")
    if not isinstance(question.choices, dict) or not all(
        isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        for k, v in question.choices.items()
    ):
        raise ValueError("choices must map non-blank strings to non-blank strings")
    if (
        not isinstance(question.answers, list)
        or not question.answers
        or not all(isinstance(answer, str) for answer in question.answers)
        or len(set(question.answers)) != len(question.answers)
        or not all(answer in question.choices for answer in question.answers)
    ):
        raise ValueError("answers must be distinct keys in choices")
