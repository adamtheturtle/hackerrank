"""Check the live HackerRank OpenAPI document."""

import pytest

from .test_openapi import assert_remote_openapi_matches_checked_in


@pytest.mark.network
def test_live_openapi_matches_checked_in_semantically() -> (
    None
):  # pragma: no cover
    """Compare the checked-in schema to the live first-party document.

    Skipped unless ``--run-network`` is passed, because fetching the
    live schema can be unreliable.
    """
    assert_remote_openapi_matches_checked_in(
        url="https://www.hackerrank.com/apidoc"
    )
