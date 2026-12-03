"""Compile questionnaires once and collect responses without external dependencies."""

import hashlib
import json
import math
import random
import re
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date
from types import MappingProxyType

from .errors import AnswerError, DefinitionError
from .schema import ChoiceDefinition, FieldDefinition, FieldRegistry, FormDefinition
from .session import Session


_DEFAULT_REGISTRY = FieldRegistry()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _canonical(value):
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError, UnicodeError) as exc:
        raise DefinitionError("definition must contain finite JSON values") from exc


@dataclass(frozen=True, slots=True)
class Field:
    id: str
    prompt: str
    kind: str
    choices: Mapping[str, str]
    routes: Mapping[str, int]
    required: bool = True
    _default: object = None
    has_default: bool = False
    constraints: Mapping = None
    help: str | None = None
    placeholder: str | None = None
    shuffle_choices: bool = False
    choice_help: Mapping = None
    visible_when: object = None
    expression: object = None
    fields: tuple = ()
    min_items: int = 0
    max_items: int = 0
    handler: object = None
    compiled_type: object = None

    @property
    def default(self):
        return _thaw_definition(self._default)

    def normalize(self, answer, context=None, path=None):
        path = path or self.id
        if answer is None:
            raise AnswerError(f"{path}: null is not an answer", path)
        if self.handler is not None:
            try:
                answer = self.handler.validate(answer, self.compiled_type)
            except AnswerError:
                raise
            except ValueError as exc:
                raise AnswerError(str(exc), path) from exc
            if answer is None:
                raise AnswerError("custom field returned null", path)
            _check_json(answer, path)
            return deepcopy(answer)
        if self.kind == "repeat":
            if (
                not isinstance(answer, list)
                or not self.min_items <= len(answer) <= self.max_items
            ):
                raise AnswerError(f"{path}: invalid repeat answer", path)
            result = []
            for index, item in enumerate(answer):
                item_path = f"{path}[{index}]"
                if not isinstance(item, dict):
                    raise AnswerError(f"{item_path}: expected an object", item_path)
                values = dict(context or {})
                normalized = {}
                position = 0
                while position < len(self.fields):
                    child = self.fields[position]
                    child_path = f"{item_path}.{child.id}"
                    if child.visible_when and not child.visible_when.evaluate(values):
                        position += 1
                        continue
                    if child.kind == "calculated":
                        values[child.id] = child.expression.evaluate(values)
                        position += 1
                        continue
                    if child.id not in item:
                        if child.required:
                            raise AnswerError(
                                f"{child_path}: missing answer",
                                child_path,
                                code="missing_answer",
                            )
                        position += 1
                        continue
                    value = child.normalize(item[child.id], values, child_path)
                    normalized[child.id] = value
                    values[child.id] = value
                    position = (
                        child.routes.get(value, position + 1)
                        if child.kind == "single"
                        else position + 1
                    )
                if item.keys() - normalized.keys():
                    raise AnswerError(f"{item_path}: unexpected answers", item_path)
                result.append(normalized)
            return result
        self._validate_scalar(answer, path)
        return answer

    def advance(self, answer, following):
        normalized = self.normalize(answer)
        return (
            self.routes.get(normalized, following)
            if self.kind == "single"
            else following
        )

    def _validate_scalar(self, answer, path):

        kind = self.kind
        valid = (
            (kind == "single" and isinstance(answer, str) and answer in self.choices)
            or (kind == "text" and _text(answer))
            or (kind in ("integer", "rating") and type(answer) is int)
            or (
                kind == "number"
                and type(answer) in (int, float)
                and (type(answer) is int or math.isfinite(answer))
            )
            or (kind == "boolean" and type(answer) is bool)
            or (kind == "date" and self._valid_date(answer))
            or (
                kind == "multiple"
                and isinstance(answer, list)
                and bool(answer)
                and all(
                    isinstance(item, str) and item in self.choices for item in answer
                )
                and len(set(answer)) == len(answer)
            )
        )
        if valid:
            constraints = self.constraints
            for bound, value in constraints.items():
                actual = (
                    len(answer)
                    if bound
                    in ("min_length", "max_length", "min_selected", "max_selected")
                    else answer
                )
                if (bound.startswith("min") and actual < value) or (
                    bound.startswith("max") and actual > value
                ):
                    valid = False
                    break
        if not valid:
            raise AnswerError(f"{path}: invalid {kind} answer", path)

    @staticmethod
    def _valid_date(value):
        if not isinstance(value, str):
            return False
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False


class Form:
    """Ordered compiled fields with an authored, revision-bound definition."""

    def __init__(self, definition, *, registry=None):
        if registry is not None and not isinstance(registry, FieldRegistry):
            raise DefinitionError("expected a FieldRegistry", "registry")
        self.registry = registry or _DEFAULT_REGISTRY
        definition = deepcopy(definition)
        v2 = isinstance(definition, dict)
        if v2:
            allowed = {
                "schema_version",
                "id",
                "title",
                "default_locale",
                "locales",
                "fields",
                "pages",
                "assessment",
            }
            if definition.keys() - allowed:
                raise DefinitionError("unsupported document attributes")
            if (
                type(definition.get("schema_version")) is not int
                or definition["schema_version"] != 2
            ):
                raise DefinitionError("expected schema version 2", "schema_version")
            if not _valid_id(definition.get("id")) or not _text(
                definition.get("title")
            ):
                raise DefinitionError("expected a valid form id and title")
            document = dict(definition)
            document.setdefault("default_locale", "en")
            document.setdefault("locales", {})
            document.setdefault("pages", [])
            document.setdefault("assessment", None)
            if (
                not _text(document["default_locale"])
                or not isinstance(document["locales"], dict)
                or not isinstance(document["pages"], list)
                or not (
                    document["assessment"] is None
                    or isinstance(document["assessment"], dict)
                )
            ):
                raise DefinitionError("invalid document metadata")
            specs = document.get("fields")
        else:
            document = definition
            specs = definition
        compiled = _compile_fields(specs, v2, self.registry, {}, "fields", 0, [0])
        if v2:
            _validate_pages(document["pages"], compiled)
            _validate_locales(document["locales"], compiled)
        self.assessment = None
        if v2 and document["assessment"] is not None:
            from .scoring import compile_assessment

            self.assessment = compile_assessment(document["assessment"], compiled)
        canonical = _canonical(document)
        self._document_json = canonical
        self.revision = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self.id = document["id"] if v2 else self.revision
        self._locales = (
            frozenset((document["default_locale"], *document["locales"]))
            if v2
            else frozenset(("en",))
        )
        self.fields = tuple(compiled)

        def has_shuffle(fields):
            return any(
                field.shuffle_choices or has_shuffle(field.fields) for field in fields
            )

        self._has_choice_shuffle = has_shuffle(self.fields)
        self.default_locale = document["default_locale"] if v2 else "en"
        self.locales = (
            _freeze_definition(document["locales"]) if v2 else MappingProxyType({})
        )
        self.pages = _freeze_definition(document["pages"]) if v2 else ()
        self.field_index = MappingProxyType(
            {field.id: index for index, field in enumerate(self.fields)}
        )
        dependencies = {field.id: set() for field in self.fields}
        for field in self.fields:
            for rule in (field.visible_when, field.expression):
                if rule:
                    for dependency in rule.dependencies:
                        dependencies[dependency].add(field.id)
        self.dependencies = MappingProxyType(
            {key: frozenset(value) for key, value in dependencies.items()}
        )
        if v2:
            self.definition = FormDefinition(
                2,
                self.id,
                document["title"],
                tuple(
                    FieldDefinition(
                        field.id,
                        field.kind,
                        field.prompt,
                        tuple(
                            ChoiceDefinition(value, label, field.choice_help.get(value))
                            for value, label in field.choices.items()
                        ),
                    )
                    for field in self.fields
                ),
                document["default_locale"],
            )

    def to_dict(self):
        return json.loads(self._document_json)

    def to_public(self):
        document = self.to_dict()
        if isinstance(document, dict):
            document.pop("assessment", None)
        return document

    def session_fields(self, locale=None, seed=None):
        if locale is not None and locale not in self._locales:
            raise DefinitionError("unknown locale", "locale")
        overlay = self.locales.get(locale, {}).get("fields", {})
        if (
            not overlay
            and not self._has_choice_shuffle
            and not (self.assessment and self.assessment.shuffle_questions)
        ):
            return self.fields
        rng = random.Random(seed)

        def prepare(field, prefix=""):
            key = f"{prefix}.{field.id}" if prefix else field.id
            translated = overlay.get(key, {})
            translations = translated.get("choices", {})
            items = [
                (value, translations.get(value, {}).get("label", label))
                for value, label in field.choices.items()
            ]
            if field.shuffle_choices:
                rng.shuffle(items)
            choice_help = dict(field.choice_help)
            for value, entry in translations.items():
                if "help" in entry:
                    choice_help[value] = entry["help"]
            return replace(
                field,
                prompt=translated.get("prompt", field.prompt),
                help=translated.get("help", field.help),
                placeholder=translated.get("placeholder", field.placeholder),
                choices=MappingProxyType(dict(items)),
                choice_help=MappingProxyType(choice_help),
                fields=tuple(prepare(child, key) for child in field.fields),
            )

        fields = list(self.fields)
        if self.assessment is not None and self.assessment.shuffle_questions:
            rng.shuffle(fields)
        return tuple(prepare(field) for field in fields)

    def session(self, *, locale=None, seed=None):
        return Session(self, locale=locale, seed=seed)

    def restore(self, checkpoint):
        return Session.restore(self, checkpoint)

    def collect(self, respond: Callable[[Field], object]) -> dict:
        session = self.session()
        while field := session.current:
            session.submit(respond(field))
        return session.snapshot()

    def resume(self, answers: object):
        if not isinstance(answers, Mapping):
            raise AnswerError("expected an answer object")
        session = Session(self, _authored_order=True)
        while (field := session.current) and field.id in answers:
            session.submit(answers[field.id])
        if len(session._answers) != len(answers):
            raise AnswerError(
                f"unexpected answers: {sorted(answers.keys() - session._answers.keys())}"
            )
        return session

    def validate(self, answers: object) -> dict:
        if not isinstance(answers, Mapping):
            raise AnswerError("expected an answer object")
        session = self.session()
        while field := session.current:
            if field.id in answers:
                session.submit(answers[field.id])
            elif not field.required:
                session.skip()
            else:
                raise AnswerError(
                    f"{field.id}: missing answer", field.id, code="missing_answer"
                )
        if len(session._answers) != len(answers):
            raise AnswerError(
                f"unexpected answers: {sorted(answers.keys() - session._answers.keys())}"
            )
        return session.snapshot()


def _valid_id(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", value) is not None
    )


def _constraints(kind, constraints, path):
    applicable = {
        "integer": {"min", "max"},
        "number": {"min", "max"},
        "rating": {"min", "max"},
        "text": {"min_length", "max_length"},
        "multiple": {"min_selected", "max_selected"},
    }
    if not isinstance(constraints, dict) or constraints.keys() - applicable.get(
        kind, set()
    ):
        raise DefinitionError("unsupported constraints", f"{path}.constraints")
    result = dict(constraints)
    if kind == "rating":
        result.setdefault("min", 1)
        result.setdefault("max", 5)
    for key, value in result.items():
        integer = key not in ("min", "max") or kind in ("integer", "rating")
        if (
            (type(value) is not int if integer else type(value) not in (int, float))
            or (type(value) is float and not math.isfinite(value))
            or (key not in ("min", "max") and value < 0)
        ):
            raise DefinitionError("invalid constraint", f"{path}.constraints.{key}")
    for suffix in ("", "_length", "_selected"):
        low, high = "min" + suffix, "max" + suffix
        if low in result and high in result and result[low] > result[high]:
            raise DefinitionError("contradictory constraints", f"{path}.constraints")
    return result


def _freeze_definition(value):
    if isinstance(value, dict):
        return MappingProxyType(
            {key: _freeze_definition(item) for key, item in value.items()}
        )
    if isinstance(value, list):
        return tuple(_freeze_definition(item) for item in value)
    return value


def _thaw_definition(value):
    if isinstance(value, Mapping):
        return {key: _thaw_definition(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_definition(item) for item in value]
    return value


def _check_json(value, path):
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if isinstance(value, list):
        for item in value:
            _check_json(item, path)
        return
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        for item in value.values():
            _check_json(item, path)
        return
    raise AnswerError("custom field returned a non-JSON value", path)


def _compile_fields(specs, v2, registry, outer, path, depth, count):
    if not isinstance(specs, list) or not specs:
        raise DefinitionError("expected a nonempty array of fields", path)
    count[0] += len(specs)
    if count[0] > 1000:
        raise DefinitionError("at most 1000 fields are allowed", path)
    positions = {}
    for i, spec in enumerate(specs):
        if (
            not isinstance(spec, dict)
            or not _text(key := spec.get("id"))
            or key in positions
            or (v2 and not _valid_id(key))
        ):
            raise DefinitionError(
                f"field {i + 1}: expected a unique string id", f"{path}[{i}].id"
            )
        positions[key] = i
    available = dict(outer)
    compiled = []
    for i, spec in enumerate(specs):
        key, kind = spec["id"], spec.get("type")
        field_path = f"{path}[{i}]"
        builtin = {"single", "multiple", "integer", "text"}
        if v2:
            builtin |= {"number", "boolean", "date", "rating", "repeat", "calculated"}
        handler = registry.get(kind) if v2 and isinstance(kind, str) else None
        if (
            not isinstance(kind, str)
            or (kind not in builtin and handler is None)
            or not _text(spec.get("prompt"))
        ):
            raise DefinitionError(
                f"{key}: expected a prompt and a supported type", field_path
            )
        allowed = {"id", "type", "prompt"}
        if v2:
            allowed |= {
                "required",
                "default",
                "constraints",
                "help",
                "placeholder",
                "visible_when",
            }
        required = spec.get("required", True)
        if type(required) is not bool:
            raise DefinitionError(
                f"{key}: required must be boolean", f"{field_path}.required"
            )
        for name in ("help", "placeholder"):
            if name in spec and not isinstance(spec[name], str):
                raise DefinitionError(
                    f"{key}: {name} must be text", f"{field_path}.{name}"
                )
        choices, choice_help, routes = {}, {}, {}
        if kind in ("single", "multiple"):
            allowed.add("choices")
            if v2:
                allowed.add("shuffle_choices")
            values = spec.get("choices")
            if not isinstance(values, list) or not values:
                raise DefinitionError(
                    f"{key}: expected nonempty string choices", field_path
                )
            for choice in values:
                if v2:
                    if (
                        not isinstance(choice, dict)
                        or choice.keys() - {"value", "label", "help"}
                        or not _text(choice.get("value"))
                        or len(choice["value"]) > 256
                        or not _text(choice.get("label"))
                        or ("help" in choice and not isinstance(choice["help"], str))
                    ):
                        raise DefinitionError(f"{key}: invalid choice", field_path)
                    value, label = choice["value"], choice["label"]
                    if "help" in choice:
                        choice_help[value] = choice["help"]
                else:
                    if not _text(choice):
                        raise DefinitionError(
                            f"{key}: expected nonempty string choices", field_path
                        )
                    value = label = choice
                if value in choices:
                    raise DefinitionError(f"{key}: duplicate choice", field_path)
                choices[value] = label
        shuffle = spec.get("shuffle_choices", False)
        if type(shuffle) is not bool:
            raise DefinitionError(f"{key}: shuffle_choices must be boolean", field_path)
        if kind == "single":
            allowed.add("routes")
            raw_routes = spec.get("routes", {})
            if not isinstance(raw_routes, dict):
                raise DefinitionError(f"{key}: expected a routes object", field_path)
            for choice, target in raw_routes.items():
                if choice not in choices or (
                    target is not None
                    and (not isinstance(target, str) or positions.get(target, -1) <= i)
                ):
                    raise DefinitionError(
                        f"{key}: invalid forward route for {choice!r}", field_path
                    )
                routes[choice] = len(specs) if target is None else positions[target]
        visible = expression = None
        if "visible_when" in spec:
            from .rules import compile_condition

            visible = compile_condition(
                spec["visible_when"], available, path=f"{field_path}.visible_when"
            )
        children, minimum, maximum = (), 0, 0
        if kind == "repeat":
            allowed |= {"fields", "min_items", "max_items"}
            minimum, maximum = spec.get("min_items", 0), spec.get("max_items")
            if (
                depth >= 3
                or type(minimum) is not int
                or type(maximum) is not int
                or not 0 <= minimum <= maximum <= 100
            ):
                raise DefinitionError(
                    "invalid repeat bounds or nesting depth", field_path
                )
            children = _compile_fields(
                spec.get("fields"),
                v2,
                registry,
                available,
                f"{field_path}.fields",
                depth + 1,
                count,
            )
        elif kind == "calculated":
            allowed.add("expression")
            if "default" in spec or "constraints" in spec or "required" in spec:
                raise DefinitionError("calculated fields are read-only", field_path)
            from .rules import compile_calculation

            expression = compile_calculation(
                spec.get("expression"), available, path=f"{field_path}.expression"
            )
        if handler is None and (extra := spec.keys() - allowed):
            raise DefinitionError(
                f"{key}: unsupported attributes {sorted(extra)}", field_path
            )
        constraints = _constraints(kind, spec.get("constraints", {}), field_path)
        if handler is not None:
            try:
                compiled_type = handler.compile(spec)
            except DefinitionError:
                raise
            except ValueError as exc:
                raise DefinitionError(str(exc), field_path) from exc
        else:
            compiled_type = None
        field = Field(
            key,
            spec["prompt"],
            kind,
            MappingProxyType(choices),
            MappingProxyType(routes),
            required,
            spec.get("default"),
            "default" in spec,
            MappingProxyType(constraints),
            spec.get("help"),
            spec.get("placeholder"),
            shuffle,
            MappingProxyType(choice_help),
            visible,
            expression,
            tuple(children),
            minimum,
            maximum,
            handler,
            compiled_type,
        )
        if field.has_default:
            try:
                field.normalize(field.default)
            except ValueError as exc:
                raise DefinitionError(
                    f"{key}: invalid default", f"{field_path}.default"
                ) from exc
            field = replace(field, _default=_freeze_definition(field.default))
        compiled.append(field)
        available[key] = kind
    return tuple(compiled)


def _validate_pages(pages, fields):
    if not pages:
        return
    ids, seen = [], set()
    for index, page in enumerate(pages):
        path = f"pages[{index}]"
        if (
            not isinstance(page, dict)
            or page.keys() != {"id", "title", "field_ids"}
            or not _valid_id(page["id"])
            or page["id"] in seen
            or not _text(page["title"])
            or not isinstance(page["field_ids"], list)
            or not page["field_ids"]
            or not all(isinstance(item, str) for item in page["field_ids"])
        ):
            raise DefinitionError("invalid page", path)
        seen.add(page["id"])
        ids.extend(page["field_ids"])
    if ids != [field.id for field in fields]:
        raise DefinitionError(
            "pages must contain every field once in document order", "pages"
        )


def _validate_locales(locales, fields):
    indexed = {}

    def visit(items, prefix=""):
        for field in items:
            key = f"{prefix}.{field.id}" if prefix else field.id
            indexed[key] = field
            visit(field.fields, key)

    visit(fields)
    for locale, overlay in locales.items():
        path = f"locales.{locale}"
        if (
            not _text(locale)
            or not isinstance(overlay, dict)
            or overlay.keys() - {"title", "fields"}
        ):
            raise DefinitionError("invalid locale overlay", path)
        if "title" in overlay and not isinstance(overlay["title"], str):
            raise DefinitionError("invalid localized title", f"{path}.title")
        entries = overlay.get("fields", {})
        if not isinstance(entries, dict):
            raise DefinitionError("invalid localized fields", f"{path}.fields")
        for key, entry in entries.items():
            entry_path = f"{path}.fields.{key}"
            if (
                key not in indexed
                or not isinstance(entry, dict)
                or entry.keys() - {"prompt", "help", "placeholder", "choices"}
            ):
                raise DefinitionError(
                    "unknown field or invalid translation", entry_path
                )
            if any(
                not isinstance(value, str)
                for name, value in entry.items()
                if name != "choices"
            ):
                raise DefinitionError("translation must be text", entry_path)
            choices = entry.get("choices", {})
            if not isinstance(choices, dict):
                raise DefinitionError("invalid choice translations", entry_path)
            for value, translation in choices.items():
                if (
                    value not in indexed[key].choices
                    or not isinstance(translation, dict)
                    or translation.keys() - {"label", "help"}
                    or any(not isinstance(text, str) for text in translation.values())
                ):
                    raise DefinitionError(
                        "unknown choice or invalid translation", entry_path
                    )
