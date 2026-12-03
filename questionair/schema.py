"""Immutable authored schema records used by the questionnaire compiler."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol
from uuid import uuid4


class FieldType(Protocol):
    def compile(self, spec: Mapping) -> object: ...
    def validate(self, value: object, compiled: object) -> object:
        """Return finite JSON; validate normalized outputs unchanged on subsequent calls."""
        ...

    def json_schema(self) -> dict: ...


@dataclass(frozen=True, slots=True, init=False)
class FieldRegistry:
    """Persistent registry of trusted, explicitly installed field handlers."""

    _handlers: Mapping
    version: str

    def __init__(self, handlers=None):
        object.__setattr__(self, "_handlers", MappingProxyType(dict(handlers or {})))
        object.__setattr__(self, "version", uuid4().hex)

    def with_type(self, name: str, handler: FieldType) -> "FieldRegistry":
        if (
            not isinstance(name, str)
            or not name
            or name
            in {
                "text",
                "integer",
                "number",
                "boolean",
                "date",
                "rating",
                "single",
                "multiple",
                "repeat",
                "calculated",
            }
            or name in self._handlers
        ):
            raise ValueError("field type name is reserved or already registered")
        if not all(
            callable(getattr(handler, method, None))
            for method in ("compile", "validate", "json_schema")
        ):
            raise TypeError(
                "field handler must implement compile, validate and json_schema"
            )
        return FieldRegistry({**self._handlers, name: handler})

    def get(self, name):
        return self._handlers.get(name)


@dataclass(frozen=True, slots=True)
class ChoiceDefinition:
    value: str
    label: str
    help: str | None = None


@dataclass(frozen=True, slots=True)
class FieldDefinition:
    id: str
    type: str
    prompt: str
    choices: tuple[ChoiceDefinition, ...] = ()


@dataclass(frozen=True, slots=True)
class FormDefinition:
    schema_version: int
    id: str
    title: str
    fields: tuple[FieldDefinition, ...]
    default_locale: str = "en"
