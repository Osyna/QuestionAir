"""Mutable questionnaire sessions over immutable compiled forms."""

import math
import secrets
from collections import ChainMap
from collections.abc import Mapping
from types import MappingProxyType

from .errors import AnswerError, ConflictError, DefinitionError


def _freeze(value):
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    if isinstance(value, Mapping) and all(isinstance(key, str) for key in value):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    raise AnswerError("answer must contain finite JSON values")


def _thaw(value):
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


class Session:
    """A revision-bound response with separate traversal and display cursors."""

    def __init__(self, form, *, locale=None, seed=None, _authored_order=False):
        self.form = form
        self.locale = locale if locale is not None else form.default_locale
        if self.locale not in form.locales and self.locale != form.default_locale:
            raise DefinitionError("unknown locale", "locale")
        if seed is not None and type(seed) is not int:
            raise AnswerError("seed must be an integer", "seed")
        self.seed = (
            None
            if _authored_order
            else seed
            if seed is not None
            else secrets.randbits(64)
        )
        self._fields = (
            form.fields
            if _authored_order
            else form.session_fields(self.locale, self.seed)
        )
        self._by_id = {field.id: index for index, field in enumerate(self._fields)}
        self._answers = {}
        self._skipped = set()
        self._computed = {}
        self._visited = []
        self._next = None
        self._display = None
        self._callbacks = []
        self._replay()

    def _replay(self, changed=None):
        answers, skipped, computed, visited = {}, set(), {}, []
        affected = {changed} if changed is not None else set()
        for field in self._fields:
            if field.expression and affected.intersection(
                field.expression.dependencies
            ):
                affected.add(field.id)

        def depends_on_change(field):
            return any(
                rule and affected.intersection(rule.dependencies)
                for rule in (field.visible_when, field.expression)
            ) or any(depends_on_change(child) for child in field.fields)

        index = 0
        next_id = None
        values = ChainMap(answers, computed)
        previous = ChainMap(self._answers, self._computed)
        missing = object()
        while index < len(self._fields):
            field = self._fields[index]
            if field.visible_when is not None and not field.visible_when.evaluate(
                values
            ):
                index += 1
                continue
            if field.kind == "calculated":
                if (
                    field.id in self._computed
                    and not affected.intersection(field.expression.dependencies)
                    and all(
                        values.get(key, missing) == previous.get(key, missing)
                        for key in field.expression.dependencies
                    )
                ):
                    computed[field.id] = self._computed[field.id]
                else:
                    computed[field.id] = _freeze(field.expression.evaluate(values))
                index += 1
                continue
            visited.append(field.id)
            if field.id in self._answers:
                value = self._answers[field.id]
                if (
                    field.kind == "repeat"
                    and field.id != changed
                    and depends_on_change(field)
                ):
                    try:
                        value = _freeze(
                            field.normalize(_thaw(value), context=_thaw(values))
                        )
                    except AnswerError:
                        next_id = field.id
                        break
                answers[field.id] = value
                index = (
                    field.routes.get(value, index + 1)
                    if field.kind == "single"
                    else index + 1
                )
            elif field.id in self._skipped and not field.required:
                skipped.add(field.id)
                index += 1
            else:
                next_id = field.id
                break
        self._answers, self._skipped, self._computed = answers, skipped, computed
        self._visited, self._next = visited, next_id
        self._display = next_id

    @property
    def current(self):
        return (
            self._fields[self._by_id[self._display]]
            if self._display is not None
            else None
        )

    @property
    def computed(self):
        return _thaw(self._computed)

    @property
    def pages(self):
        if self.form.pages:
            return [
                {
                    "id": page["id"],
                    "title": page["title"],
                    "field_ids": list(page["field_ids"]),
                }
                for page in self.form.pages
            ]
        definition = getattr(self.form, "definition", None)
        title = definition.title if definition is not None else ""
        title = self.form.locales.get(self.locale, {}).get("title", title)
        return [
            {
                "id": "default",
                "title": title,
                "field_ids": [field.id for field in self._fields],
            }
        ]

    @property
    def progress(self):
        def count(fields, answers, outer):
            scope = dict(outer)
            visible = answered = index = 0
            while index < len(fields):
                field = fields[index]
                if field.visible_when is not None and not field.visible_when.evaluate(
                    scope
                ):
                    index += 1
                    continue
                if field.kind == "calculated":
                    scope[field.id] = field.expression.evaluate(scope)
                elif field.kind == "repeat":
                    for item in answers.get(field.id, ()):
                        child_visible, child_answered = count(field.fields, item, scope)
                        visible += child_visible
                        answered += child_answered
                    if field.id in answers:
                        scope[field.id] = answers[field.id]
                else:
                    visible += 1
                    if field.id in answers:
                        answered += 1
                        scope[field.id] = answers[field.id]
                        if field.kind == "single":
                            index = field.routes.get(answers[field.id], index + 1)
                            continue
                index += 1
            return visible, answered

        visible, answered = count(self._fields, self._answers, {})
        return {"answered": answered, "visible": visible, "total_known": visible}

    def subscribe(self, callback):
        self._callbacks.append(callback)

        def unsubscribe():
            if callback in self._callbacks:
                self._callbacks.remove(callback)

        return unsubscribe

    def _emit(self, kind, field_id=None):
        event = MappingProxyType({"type": kind, "field_id": field_id})
        for callback in tuple(self._callbacks):
            callback(event)

    def _forward(self, field, value, *, skip):
        if skip:
            if field.required:
                raise AnswerError("cannot skip a required field", field.id)
            pending = {}
        else:
            value = _freeze(
                field.normalize(value, context=ChainMap(self._answers, self._computed))
            )
            pending = {field.id: value}
        calculated = {}
        values = ChainMap(pending, calculated, self._answers, self._computed)
        index = self._by_id[field.id] + 1
        if not skip and field.kind == "single":
            index = field.routes.get(value, index)
        next_id = None
        while index < len(self._fields):
            following = self._fields[index]
            if (
                following.visible_when is not None
                and not following.visible_when.evaluate(values)
            ):
                index += 1
                continue
            if following.kind == "calculated":
                calculated[following.id] = _freeze(
                    following.expression.evaluate(values)
                )
                index += 1
                continue
            next_id = following.id
            break
        self._answers.update(pending)
        if skip:
            self._skipped.add(field.id)
        self._computed.update(calculated)
        if next_id is not None:
            self._visited.append(next_id)
        self._next = self._display = next_id
        self._emit("field_skipped" if skip else "answer_changed", field.id)
        if next_id is None:
            self._emit("completed")

    def _change(self, field_id, value, *, skip=False):
        if field_id == self._next and field_id == self._display:
            self._forward(self._fields[self._by_id[field_id]], value, skip=skip)
            return
        if field_id not in self._visited:
            raise AnswerError(
                "field is not on the visited path", field_id, code="unknown_field"
            )
        field = self._fields[self._by_id[field_id]]
        if skip:
            if field.required:
                raise AnswerError("cannot skip a required field", field_id)
        else:
            value = _freeze(
                field.normalize(value, context=ChainMap(self._answers, self._computed))
            )
        was_complete = self._next is None
        missing = object()
        old_value = self._answers.get(field_id, missing)
        old_skipped = field_id in self._skipped
        if skip:
            self._answers.pop(field_id, None)
            self._skipped.add(field_id)
        else:
            self._answers[field_id] = value
            self._skipped.discard(field_id)
        try:
            self._replay(field_id)
        except (AnswerError, OverflowError):
            if old_value is missing:
                self._answers.pop(field_id, None)
            else:
                self._answers[field_id] = old_value
            if old_skipped:
                self._skipped.add(field_id)
            else:
                self._skipped.discard(field_id)
            raise
        self._emit("field_skipped" if skip else "answer_changed", field_id)
        if not was_complete and self._next is None:
            self._emit("completed")

    def submit(self, answer):
        if self.current is None:
            raise AnswerError("form is already complete", code="state_conflict")
        self._change(self.current.id, answer)

    def revise(self, field_id, value):
        self._change(field_id, value)

    def skip(self):
        if self.current is None:
            raise AnswerError("form is already complete", code="state_conflict")
        self._change(self.current.id, None, skip=True)

    def clear(self, field_id):
        if field_id not in self._visited:
            raise AnswerError(
                "field is not on the visited path", field_id, code="unknown_field"
            )
        start = self._visited.index(field_id)
        for key in self._visited[start:]:
            self._answers.pop(key, None)
            self._skipped.discard(key)
        self._replay()
        self._emit("answer_changed", field_id)

    def previous(self):
        if not self._visited:
            return None
        if self._display is None:
            self._display = self._visited[-1]
        else:
            index = self._visited.index(self._display)
            if index == 0:
                return None
            self._display = self._visited[index - 1]
        return self.current

    def snapshot(self):
        return _thaw(self._answers)

    def checkpoint(self):
        return {
            "schema_version": 1,
            "form_id": self.form.id,
            "revision": self.form.revision,
            "locale": self.locale,
            "seed": self.seed,
            "answers": self.snapshot(),
            "skipped": [key for key in self._visited if key in self._skipped],
            "computed": self.computed,
            "cursor": {"next_id": self._next, "display_id": self._display},
        }

    @classmethod
    def restore(cls, form, checkpoint):
        if (
            not isinstance(checkpoint, Mapping)
            or type(checkpoint.get("schema_version")) is not int
            or checkpoint["schema_version"] != 1
        ):
            raise AnswerError("invalid checkpoint")
        if (
            checkpoint.get("form_id") != form.id
            or checkpoint.get("revision") != form.revision
        ):
            raise ConflictError(
                "checkpoint does not match form revision", code="revision_conflict"
            )
        answers, skipped, cursor = (
            checkpoint.get("answers"),
            checkpoint.get("skipped"),
            checkpoint.get("cursor"),
        )
        if (
            not isinstance(answers, Mapping)
            or not isinstance(skipped, list)
            or not isinstance(cursor, Mapping)
            or set(cursor) != {"next_id", "display_id"}
            or (
                "seed" not in checkpoint
                or checkpoint["seed"] is not None
                and type(checkpoint["seed"]) is not int
            )
            or not isinstance(checkpoint.get("locale"), str)
        ):
            raise AnswerError("invalid checkpoint")
        if (
            any(not isinstance(key, str) for key in skipped)
            or len(set(skipped)) != len(skipped)
            or set(skipped) & answers.keys()
        ):
            raise AnswerError("invalid skipped fields")
        seed = checkpoint["seed"]
        session = cls(
            form, locale=checkpoint["locale"], seed=seed, _authored_order=seed is None
        )
        remaining = dict(answers)
        pending = set(skipped)
        while session.current is not None:
            field = session.current
            if field.id in remaining:
                session.submit(remaining.pop(field.id))
            elif field.id in pending:
                pending.remove(field.id)
                session.skip()
            else:
                break
        if (
            remaining
            or pending
            or skipped != [key for key in session._visited if key in session._skipped]
            or cursor.get("next_id") != session._next
        ):
            raise AnswerError("checkpoint has unreachable answers or invalid cursor")
        display = cursor.get("display_id")
        if display not in session._visited and not (
            display is None and session._next is None
        ):
            raise AnswerError("invalid display cursor")
        session._display = display
        return session
