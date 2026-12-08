"""Tests for `hackerrank` delays retries."""

from http import HTTPStatus

import pytest

from hackerrank._retries import delay_seconds
from hackerrank.client import HackerRank
from hackerrank.exceptions import (
    HackerRankError,
    RateLimitError,
)
from tests.retries.conftest import SleepRecorder
from tests.retries.responses import PAGE_BODY, error, ok, response
from tests.retries.transports import ScriptedTransport


@pytest.mark.parametrize(
    argnames="retry_after",
    argvalues=["nan", "inf", "-inf"],
)
def test_non_finite_retry_after_falls_back_to_backoff(
    *, retry_after: str
) -> None:
    """Use exponential backoff when Retry-After gives no finite delay.

    Args:
        retry_after: A header value that supplies no finite delay.
    """
    expected_backoff = 0.5
    delay = delay_seconds(attempt=1, headers={"Retry-After": retry_after})
    assert delay == expected_backoff


def test_backoff_float_limit() -> None:
    """Large attempts preserve the documented overflow behavior."""
    assert delay_seconds(attempt=1024, headers=None) == 2.0**1022
    with pytest.raises(expected_exception=OverflowError):
        _ = delay_seconds(attempt=1025, headers=None)


def test_backoff_is_exponential(*, sleeps: SleepRecorder) -> None:
    """Each delay is twice the one before it.

    Args:
        sleeps: The recorded delays between attempts.
    """
    transport = ScriptedTransport(
        script=[error(status_code=HTTPStatus.INTERNAL_SERVER_ERROR)],
    )
    client = HackerRank(
        pause=sleeps.sync, api_key="key", transport=transport, retries=4
    )
    with pytest.raises(expected_exception=HackerRankError):
        _ = client.tests.list()
    assert sleeps.delays == [0.5, 1.0, 2.0, 4.0]


def test_retry_after_is_honoured(*, sleeps: SleepRecorder) -> None:
    """A ``Retry-After`` header replaces the backoff.

    Args:
        sleeps: The recorded delays between attempts.
    """
    transport = ScriptedTransport(
        script=[
            response(
                status_code=HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": "7"},
                content=b"{}",
            ),
            ok(content=PAGE_BODY),
        ],
    )
    client = HackerRank(
        pause=sleeps.sync, api_key="key", transport=transport, retries=1
    )
    assert client.tests.list().total == 0
    assert sleeps.delays == [7.0]


def test_http_date_retry_after_falls_back_to_backoff(
    *,
    sleeps: SleepRecorder,
) -> None:
    """An unparsable ``Retry-After`` is ignored, not misread.

    Args:
        sleeps: The recorded delays between attempts.
    """
    transport = ScriptedTransport(
        script=[
            response(
                status_code=HTTPStatus.TOO_MANY_REQUESTS,
                headers={"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"},
                content=b"{}",
            ),
        ],
    )
    client = HackerRank(
        pause=sleeps.sync, api_key="key", transport=transport, retries=1
    )
    with pytest.raises(expected_exception=RateLimitError):
        _ = client.tests.list()
    assert sleeps.delays == [0.5]


def test_negative_retry_after_does_not_go_backwards(
    *,
    sleeps: SleepRecorder,
) -> None:
    """A negative ``Retry-After`` waits no time at all.

    Args:
        sleeps: The recorded delays between attempts.
    """
    transport = ScriptedTransport(
        script=[
            response(
                status_code=HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": "-5"},
                content=b"{}",
            ),
        ],
    )
    client = HackerRank(
        pause=sleeps.sync, api_key="key", transport=transport, retries=1
    )
    with pytest.raises(expected_exception=RateLimitError):
        _ = client.tests.list()
    assert sleeps.delays == [0.0]
