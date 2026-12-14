"""Project system prompts keep their exact text and top-level wire
shape.
"""

from __future__ import annotations

import pytest
import respx

from hackerrank.api import parse_api_object
from hackerrank.async_client import AsyncHackerRank
from hackerrank.client import HackerRank
from hackerrank.question_validation import validate_custom_system_prompt
from hackerrank.types import Question, QuestionType

_BASE = "https://www.hackerrank.com/x/api/v3/questions"
_QUESTION = {"id": "q1", "type": "fullstack", "name": "Project"}
_PROMPTS = [None, "", "  Give hints.\nDo not solve.  ", "\U0001f422" * 40_000]


def _assert_prompt(*, route: respx.Route, prompt: str | None) -> None:
    """Verify omission or exact top-level serialization."""
    call: object = route.calls.last
    assert isinstance(call, respx.models.Call)
    body = parse_api_object(text=call.request.content.decode())
    if prompt is None:
        assert "custom_system_prompt" not in body
    else:
        assert body["custom_system_prompt"] == prompt
    assert "configuration" not in body


@pytest.mark.parametrize(
    argnames="prompt",
    argvalues=_PROMPTS,
    ids=["omitted", "empty", "multiline", "unicode-limit"],
)
@pytest.mark.parametrize(
    argnames="question_type",
    argvalues=[QuestionType.FULLSTACK, "fullstack", "future_project"],
)
def test_sync_prompt(*, prompt: str | None, question_type: str) -> None:
    """Sync create and update serialize prompts without trimming or
    nesting.
    """
    with respx.mock(assert_all_called=True) as router:
        create = router.post(url=_BASE + "/").respond(
            status_code=200, json=_QUESTION
        )
        update = router.put(url=f"{_BASE}/q1/").respond(
            status_code=200, json=_QUESTION
        )
        with HackerRank(api_key="test-key") as client:
            _ = client.questions.create(
                name="Project",
                type=question_type,
                problem_statement="Build it.",
                recommended_duration=60,
                custom_system_prompt=prompt,
            )
            _ = client.questions.update(
                question_id="q1",
                name="Project",
                type=question_type,
                internal_notes="",
                languages=[],
                problem_statement="Build it.",
                recommended_duration=60,
                tags=[],
                options=[],
                answer=[],
                custom_system_prompt=prompt,
            )
        _assert_prompt(route=create, prompt=prompt)
        _assert_prompt(route=update, prompt=prompt)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    argnames="prompt",
    argvalues=_PROMPTS,
    ids=["omitted", "empty", "multiline", "unicode-limit"],
)
@pytest.mark.parametrize(
    argnames="question_type",
    argvalues=[QuestionType.FULLSTACK, "fullstack", "future_project"],
)
async def test_async_prompt(*, prompt: str | None, question_type: str) -> None:
    """Async create and update have the same prompt semantics."""
    with respx.mock(assert_all_called=True) as router:
        create = router.post(url=_BASE + "/").respond(
            status_code=200, json=_QUESTION
        )
        update = router.put(url=f"{_BASE}/q1/").respond(
            status_code=200, json=_QUESTION
        )
        async with AsyncHackerRank(api_key="test-key") as client:
            _ = await client.questions.create(
                name="Project",
                type=question_type,
                problem_statement="Build it.",
                recommended_duration=60,
                custom_system_prompt=prompt,
            )
            _ = await client.questions.update(
                question_id="q1",
                name="Project",
                type=question_type,
                internal_notes="",
                languages=[],
                problem_statement="Build it.",
                recommended_duration=60,
                tags=[],
                options=[],
                answer=[],
                custom_system_prompt=prompt,
            )
        _assert_prompt(route=create, prompt=prompt)
        _assert_prompt(route=update, prompt=prompt)


@pytest.mark.parametrize(
    argnames=("question_type", "prompt", "message"),
    argvalues=[(QuestionType.FULLSTACK, "x" * 40_001, "40,000")]
    + [
        (kind, prompt, "not supported")
        for kind in QuestionType
        if not kind.supports_custom_system_prompt
        for prompt in ("", "Hints")
    ],
)
def test_sync_rejects_invalid_prompt(
    *, question_type: str, prompt: str, message: str
) -> None:
    """Overlong prompts fail before any sync request."""
    with (
        respx.mock(assert_all_mocked=True) as router,
        HackerRank(api_key="test-key") as client,
    ):
        with pytest.raises(expected_exception=ValueError, match=message):
            _ = client.questions.create(
                name="Project",
                type=question_type,
                problem_statement="Build it.",
                recommended_duration=60,
                custom_system_prompt=prompt,
            )
        with pytest.raises(expected_exception=ValueError, match=message):
            _ = client.questions.update(
                question_id="q1",
                name="Project",
                type=question_type,
                internal_notes="",
                languages=[],
                problem_statement="Build it.",
                recommended_duration=60,
                tags=[],
                options=[],
                answer=[],
                custom_system_prompt=prompt,
            )
        assert len(router.calls) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    argnames=("question_type", "prompt", "message"),
    argvalues=[(QuestionType.FULLSTACK, "x" * 40_001, "40,000")]
    + [
        (kind, prompt, "not supported")
        for kind in QuestionType
        if not kind.supports_custom_system_prompt
        for prompt in ("", "Hints")
    ],
)
async def test_async_rejects_invalid_prompt(
    *, question_type: str, prompt: str, message: str
) -> None:
    """Overlong prompts fail before any async request."""
    with respx.mock(assert_all_mocked=True) as router:
        async with AsyncHackerRank(api_key="test-key") as client:
            with pytest.raises(expected_exception=ValueError, match=message):
                _ = await client.questions.create(
                    name="Project",
                    type=question_type,
                    problem_statement="Build it.",
                    recommended_duration=60,
                    custom_system_prompt=prompt,
                )
            with pytest.raises(expected_exception=ValueError, match=message):
                _ = await client.questions.update(
                    question_id="q1",
                    name="Project",
                    type=question_type,
                    internal_notes="",
                    languages=[],
                    problem_statement="Build it.",
                    recommended_duration=60,
                    tags=[],
                    options=[],
                    answer=[],
                    custom_system_prompt=prompt,
                )
        assert len(router.calls) == 0


@pytest.mark.parametrize(
    argnames="prompt", argvalues=[None, "", "  Give hints.\n"]
)
def test_question_response(*, prompt: str | None) -> None:
    """Returned prompts expose exact text; absent prompts remain
    optional.
    """
    question = Question.from_dict(
        data={
            "id": "q1",
            "type": "fullstack",
            "name": "Project",
            "custom_system_prompt": prompt,
        }
    )
    assert question.custom_system_prompt == prompt
    assert (
        Question.from_dict(
            data={"id": "q1", "type": "code", "name": "Q"}
        ).custom_system_prompt
        is None
    )


def test_validate_composed_prompt_offline() -> None:
    """A caller can validate an assembled prompt without knowing the
    type.
    """
    prompt = "x" * 40_000
    validate_custom_system_prompt(
        question_type=None, custom_system_prompt=prompt
    )
    with pytest.raises(expected_exception=ValueError, match="40,000"):
        validate_custom_system_prompt(
            question_type=None, custom_system_prompt=prompt + "x"
        )


def test_configured_prompt_limit_applies_to_generic_and_typed_writes() -> None:
    """Both write paths use the configured character limit."""
    with (
        respx.mock(assert_all_mocked=True) as router,
        HackerRank(api_key="test-key", system_prompt_max_chars=5) as client,
    ):
        route = router.post(url=_BASE + "/").respond(
            status_code=200, json=_QUESTION
        )
        _ = client.questions.create(
            name="Project",
            type=QuestionType.FULLSTACK,
            problem_statement="Build it.",
            recommended_duration=60,
            custom_system_prompt="Hints",
        )
        _assert_prompt(route=route, prompt="Hints")
        with pytest.raises(
            expected_exception=ValueError, match="5 characters"
        ):
            _ = client.api.call(
                operation="api_create_question",
                body={"type": "fullstack", "custom_system_prompt": "Hints!"},
            )
        assert len(router.calls) == 1


@pytest.mark.parametrize(
    argnames="client_type", argvalues=[HackerRank, AsyncHackerRank]
)
def test_client_requires_positive_prompt_limit(
    *, client_type: type[HackerRank | AsyncHackerRank]
) -> None:
    """Reject an invalid override when configuring either client."""
    with pytest.raises(
        expected_exception=ValueError, match="must be positive"
    ):
        _ = client_type(api_key="test-key", system_prompt_max_chars=0)
