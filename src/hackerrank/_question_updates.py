"""Build complete question updates from selected metadata changes."""

from dataclasses import asdict

from hackerrank._question_validation import validate_question_prompt_body
from hackerrank.types import JSONValue, Question, QuestionChanges


def question_update_body(
    *,
    question: Question,
    changes: QuestionChanges,
    skip_unchanged: bool,
    expected_type: str | None,
    expected_status: str | None,
    system_prompt_max_chars: int,
) -> dict[str, JSONValue] | None:
    """Check the target and build a write body when an update is
    needed.
    """
    if expected_type is not None and question.type != expected_type:
        message = (
            f"Question {question.id} has type {question.type!r}, "
            f"expected {expected_type!r}"
        )
        raise ValueError(message)
    if expected_status is not None and question.status != expected_status:
        message = (
            f"Question {question.id} has status {question.status!r}, "
            f"expected {expected_status!r}"
        )
        raise ValueError(message)
    updates = changes.to_dict()
    if skip_unchanged:
        current = asdict(obj=question)
        current["score"] = question.max_score
        if all(
            current.get(field) == value for field, value in updates.items()
        ):
            return None

    body: dict[str, JSONValue] = {
        "name": question.name,
        "type": str(object=question.type),
        "internal_notes": ""
        if question.internal_notes is None
        else question.internal_notes,
        "languages": [] if question.languages is None else question.languages,
        "problem_statement": question.problem_statement,
        "recommended_duration": question.recommended_duration,
        "tags": [] if question.tags is None else question.tags,
        "options": [] if question.options is None else question.options,
        "answer": [] if question.answer is None else question.answer,
    }
    body.update(updates)
    if (
        body["problem_statement"] is None
        or body["recommended_duration"] is None
    ):
        message = (
            f"Question {question.id} lacks fields required to update metadata"
        )
        raise ValueError(message)
    validate_question_prompt_body(
        body=body, system_prompt_max_chars=system_prompt_max_chars
    )
    return body
