"""Compile and evaluate the closed questionnaire expression language."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .errors import DefinitionError


def _literal(value, path):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, list):
        return tuple(_literal(item, path) for item in value)
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return _Object(
            tuple((key, _literal(item, path)) for key, item in value.items())
        )
    raise DefinitionError("condition value must be finite JSON", path)


@dataclass(frozen=True, slots=True)
class _Object:
    items: tuple


def _equal(actual, expected):
    if isinstance(expected, _Object):
        return (
            isinstance(actual, Mapping)
            and len(actual) == len(expected.items)
            and all(
                key in actual and _equal(actual[key], value)
                for key, value in expected.items
            )
        )
    if isinstance(expected, tuple):
        return (
            isinstance(actual, (list, tuple))
            and len(actual) == len(expected)
            and all(_equal(a, b) for a, b in zip(actual, expected))
        )
    if isinstance(actual, bool) != isinstance(expected, bool):
        return False
    return actual == expected


def _evaluate(node, values):
    op = node[0]
    if op == "all":
        return all(_evaluate(child, values) for child in node[1])
    if op == "any":
        return any(_evaluate(child, values) for child in node[1])
    if op == "not":
        return not _evaluate(node[1], values)
    field = node[1]
    if field not in values:
        return False
    if op == "answered":
        return True
    actual, expected = values[field], node[2]
    if op == "eq":
        return _equal(actual, expected)
    if op == "ne":
        return not _equal(actual, expected)
    if op == "in":
        return any(_equal(actual, item) for item in expected)
    if isinstance(actual, str) and isinstance(expected, str):
        return expected in actual
    if isinstance(actual, (list, tuple)):
        return any(_equal(item, expected) for item in actual)
    return False


@dataclass(frozen=True, slots=True)
class Condition:
    _node: tuple
    dependencies: tuple[str, ...]

    def evaluate(self, values: Mapping[str, object]) -> bool:
        return _evaluate(self._node, values)


def compile_condition(
    spec, available: Mapping[str, str], *, path="visible_when"
) -> Condition:
    dependencies: dict[str, None] = {}

    def compile_node(node, node_path):
        if not isinstance(node, dict):
            raise DefinitionError("condition must be an object", node_path)
        if len(node) == 1 and next(iter(node), None) in ("all", "any", "not"):
            op, children = next(iter(node.items()))
            if op == "not":
                return (op, compile_node(children, f"{node_path}.not"))
            if not isinstance(children, list) or not children:
                raise DefinitionError(f"{op} requires a nonempty array", node_path)
            return (
                op,
                tuple(
                    compile_node(child, f"{node_path}.{op}[{i}]")
                    for i, child in enumerate(children)
                ),
            )
        op = node.get("op")
        if not isinstance(op, str) or op not in (
            "eq",
            "ne",
            "in",
            "contains",
            "answered",
        ):
            raise DefinitionError("unknown condition operator", node_path)
        keys = {"field", "op"} if op == "answered" else {"field", "op", "value"}
        if set(node) != keys:
            raise DefinitionError("invalid condition keys", node_path)
        field = node["field"]
        if not isinstance(field, str) or field not in available:
            raise DefinitionError(
                "condition references an unknown or later field", f"{node_path}.field"
            )
        dependencies[field] = None
        if op == "answered":
            return (op, field)
        value = _literal(node["value"], f"{node_path}.value")
        if op == "in" and not isinstance(value, tuple):
            raise DefinitionError("in requires an array value", f"{node_path}.value")
        return (op, field, value)

    node = compile_node(spec, path)
    return Condition(node, tuple(dependencies))


@dataclass(frozen=True, slots=True)
class Calculation:
    op: str
    fields: tuple[str, ...]
    dependencies: tuple[str, ...]

    def evaluate(self, values: Mapping[str, Any]):
        if self.op == "count":
            return sum(
                len(values[field])
                for field in self.fields
                if field in values and values[field] is not None
            )
        operands = [values.get(field) for field in self.fields]
        if any(value is None for value in operands):
            return None
        if self.op == "sum":
            return sum(operands)
        return math.prod(operands)


def compile_calculation(
    spec, available: Mapping[str, str], *, path="expression"
) -> Calculation:
    if not isinstance(spec, dict) or set(spec) != {"op", "fields"}:
        raise DefinitionError("calculation requires op and fields", path)
    op, fields = spec["op"], spec["fields"]
    if not isinstance(op, str) or op not in ("sum", "multiply", "count"):
        raise DefinitionError("unknown calculation operator", f"{path}.op")
    if not isinstance(fields, list) or not fields:
        raise DefinitionError(
            "calculation requires a nonempty fields array", f"{path}.fields"
        )
    allowed = (
        ("multiple", "repeat")
        if op == "count"
        else ("integer", "number", "rating", "calculated")
    )
    for i, field in enumerate(fields):
        if not isinstance(field, str) or field not in available:
            raise DefinitionError(
                "calculation references an unknown or later field",
                f"{path}.fields[{i}]",
            )
        if available[field] not in allowed:
            raise DefinitionError(
                "calculation references an incompatible field", f"{path}.fields[{i}]"
            )
    operands = tuple(fields)
    return Calculation(op, operands, tuple(dict.fromkeys(operands)))
