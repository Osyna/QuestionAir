"""Errors shared by local and transport adapters."""


class QuestionAirError(ValueError):
    default_code = "invalid_definition"

    def __init__(self, message, path=None, *, code=None):
        super().__init__(message)
        self.path = path
        self.code = code or self.default_code


class DefinitionError(QuestionAirError):
    default_code = "invalid_definition"


class AnswerError(QuestionAirError):
    default_code = "invalid_answer"


class ConflictError(QuestionAirError):
    default_code = "state_conflict"


class NotFoundError(QuestionAirError):
    default_code = "unknown_field"
