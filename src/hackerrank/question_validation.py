"""Offline validation for HackerRank question prompts."""

from hackerrank.types import QuestionType

DEFAULT_SYSTEM_PROMPT_MAX_CHARS = 40_000


def validate_custom_system_prompt(
    *,
    question_type: str | None,
    custom_system_prompt: str | None,
    system_prompt_max_chars: int = DEFAULT_SYSTEM_PROMPT_MAX_CHARS,
) -> None:
    """Reject overlong prompts and known unsupported question types.

    Unknown or omitted types remain available to generic requests and
    newer server APIs. None needs no validation. Empty strings are
    explicit updates.

    Args:
        question_type: Question type, or None to check length only.
        custom_system_prompt: Prompt to validate, or None to omit it.
        system_prompt_max_chars: Maximum length in characters.

    Raises:
        ValueError: If the prompt exceeds the configured limit or the known
            question type does not support it.
    """
    if custom_system_prompt is None:
        return
    if len(custom_system_prompt) > system_prompt_max_chars:
        message = (
            "custom_system_prompt must be at most "
            f"{system_prompt_max_chars:,} characters."
        )
        raise ValueError(message)
    if (
        question_type is not None
        and question_type in QuestionType
        and not QuestionType(value=question_type).supports_custom_system_prompt
    ):
        message = (
            "custom_system_prompt is not supported for question type "
            f"{question_type!r}; use a fullstack project question."
        )
        raise ValueError(message)
