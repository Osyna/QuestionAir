"""Validation and scoring for authored questionnaire assessments."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .errors import AnswerError, DefinitionError


@dataclass(frozen=True, slots=True)
class AssessmentItem:
    answers: frozenset[str]
    points: int | float
    explanation: str | None = None


@dataclass(frozen=True, slots=True)
class Assessment:
    items: Mapping[str, AssessmentItem]
    mode: str
    feedback: str
    pass_percent: int | float
    time_limit_seconds: int | None
    shuffle_questions: bool


def _finite_number(value):
    return type(value) in (int, float) and (type(value) is int or math.isfinite(value))


def compile_assessment(spec, fields, *, path="assessment"):
    if spec is None:
        return None
    if not isinstance(spec, dict) or spec.keys() - {
        "items",
        "mode",
        "feedback",
        "pass_percent",
        "time_limit_seconds",
        "shuffle_questions",
    }:
        raise DefinitionError("invalid assessment attributes", path)
    items = spec.get("items")
    if not isinstance(items, dict) or not items:
        raise DefinitionError("assessment requires items", f"{path}.items")
    mode, feedback = spec.get("mode", "exact"), spec.get("feedback", "after_submit")
    if mode not in ("exact", "partial"):
        raise DefinitionError("invalid assessment mode", f"{path}.mode")
    if feedback not in ("after_submit", "none"):
        raise DefinitionError("invalid feedback policy", f"{path}.feedback")
    threshold = spec.get("pass_percent", 100)
    if not _finite_number(threshold) or not 0 <= threshold <= 100:
        raise DefinitionError(
            "pass percentage must be between 0 and 100", f"{path}.pass_percent"
        )
    limit = spec.get("time_limit_seconds")
    if "time_limit_seconds" in spec and (
        type(limit) is not int or not 1 <= limit <= 86400
    ):
        raise DefinitionError("invalid time limit", f"{path}.time_limit_seconds")
    shuffle = spec.get("shuffle_questions", False)
    if type(shuffle) is not bool:
        raise DefinitionError(
            "shuffle_questions must be boolean", f"{path}.shuffle_questions"
        )
    if shuffle and any(
        field.routes or field.visible_when or field.kind in ("repeat", "calculated")
        for field in fields
    ):
        raise DefinitionError(
            "question shuffling requires a flat unconditional form without routes or calculations",
            f"{path}.shuffle_questions",
        )
    by_id = {field.id: field for field in fields}
    compiled = {}
    for key, item in items.items():
        item_path = f"{path}.items.{key}"
        field = by_id.get(key)
        if field is None or field.kind not in ("single", "multiple"):
            raise DefinitionError(
                "assessment item must reference a top-level choice field", item_path
            )
        if not isinstance(item, dict) or item.keys() - {
            "answers",
            "points",
            "explanation",
        }:
            raise DefinitionError("invalid assessment item", item_path)
        answers = item.get("answers")
        if (
            not isinstance(answers, list)
            or not answers
            or any(
                not isinstance(value, str) or value not in field.choices
                for value in answers
            )
            or len(set(answers)) != len(answers)
            or (field.kind == "single" and len(answers) != 1)
        ):
            raise DefinitionError(
                "invalid assessment answer key", f"{item_path}.answers"
            )
        points = item.get("points", 1)
        if not _finite_number(points) or points <= 0:
            raise DefinitionError(
                "points must be finite and positive", f"{item_path}.points"
            )
        explanation = item.get("explanation")
        if "explanation" in item and not isinstance(explanation, str):
            raise DefinitionError(
                "explanation must be text", f"{item_path}.explanation"
            )
        compiled[key] = AssessmentItem(frozenset(answers), points, explanation)
    try:
        math.fsum(item.points for item in compiled.values())
    except OverflowError as exc:
        raise DefinitionError("total points must be finite", f"{path}.items") from exc
    return Assessment(
        MappingProxyType(compiled), mode, feedback, threshold, limit, shuffle
    )


@dataclass(frozen=True, slots=True)
class Grade:
    earned: int | float
    possible: int | float
    percentage: float | None
    passed: bool | None
    items: tuple[tuple[str, int | float, int | float, tuple[str, ...], str | None], ...]
    feedback: str

    def to_dict(self):
        result = {
            "earned": self.earned,
            "possible": self.possible,
            "percentage": self.percentage,
            "passed": self.passed,
        }
        if self.feedback == "after_submit":
            result["items"] = [
                dict(
                    field_id=key,
                    earned=earned,
                    possible=possible,
                    answers=list(answers),
                    **({"explanation": explanation} if explanation is not None else {}),
                )
                for key, earned, possible, answers, explanation in self.items
            ]
        return result


def score(form, answers, *, allow_incomplete=False):
    assessment = form.assessment
    if assessment is None:
        return None
    if not isinstance(answers, Mapping):
        raise AnswerError("answers must be an object")
    values = {}
    visited = set()
    details = []
    earned = possible = 0
    index = 0
    while index < len(form.fields):
        field = form.fields[index]
        if field.visible_when is not None and not field.visible_when.evaluate(values):
            index += 1
            continue
        if field.kind == "calculated":
            values[field.id] = field.expression.evaluate(values)
            index += 1
            continue
        present = field.id in answers
        item = assessment.items.get(field.id)
        answer: Any = None
        if present:
            answer = field.normalize(answers[field.id], values)
            values[field.id] = answer
            visited.add(field.id)
        elif item is None and field.required and not allow_incomplete:
            raise AnswerError(
                f"{field.id}: missing answer", field.id, code="missing_answer"
            )
        if item is not None:
            possible += item.points
            selected = (
                set()
                if not present
                else ({answer} if field.kind == "single" else set(answer))
            )
            if assessment.mode == "exact":
                item_earned = item.points if selected == item.answers else 0
            else:
                item_earned = item.points * max(
                    0,
                    (len(selected & item.answers) - len(selected - item.answers))
                    / len(item.answers),
                )
            earned += item_earned
            details.append(
                (
                    field.id,
                    item_earned,
                    item.points,
                    tuple(sorted(item.answers)),
                    item.explanation,
                )
            )
        index = (
            field.routes.get(answer, index + 1)
            if present and field.kind == "single"
            else index + 1
        )
    extras = answers.keys() - visited
    if extras:
        key = next(iter(extras))
        raise AnswerError(f"{key}: unexpected or unreachable answer", str(key))
    percentage = 100 * (earned / possible) if possible else None
    return Grade(
        earned,
        possible,
        percentage,
        percentage >= assessment.pass_percent if percentage is not None else None,
        tuple(details),
        assessment.feedback,
    )
