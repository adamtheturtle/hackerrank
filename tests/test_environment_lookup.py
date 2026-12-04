"""Exercise environment name matching through both public clients."""

import pytest
import respx

from hackerrank.async_client import AsyncHackerRank
from hackerrank.client import HackerRank
from hackerrank.types import Environment

_PYTHON_ID = 41
_URL = "https://www.hackerrank.com/x/api/v3/environments"


async def _lookup(*, asynchronous: bool, name: str) -> Environment:
    """Run the same lookup through one of the public client variants."""
    if asynchronous:
        async with AsyncHackerRank(api_key="test") as client:
            return await client.environments.get_by_name(name=name)
    with HackerRank(api_key="test") as sync_client:
        return sync_client.environments.get_by_name(name=name)


@pytest.mark.asyncio
@pytest.mark.parametrize(argnames="asynchronous", argvalues=[False, True])
async def test_environment_by_name(*, asynchronous: bool) -> None:
    """Match the whole display name using case-insensitive comparison."""
    with respx.mock(assert_all_called=True) as router:
        _ = router.get(url=_URL).respond(
            json={
                "environments": [
                    {
                        "id": _PYTHON_ID,
                        "name": "Python",
                        "tags": [],
                        "runtime": [],
                    },
                    {
                        "id": 42,
                        "name": "Python Web",
                        "tags": [],
                        "runtime": [],
                    },
                ]
            },
        )
        result = await _lookup(asynchronous=asynchronous, name="PYTHON")
    assert result.id == _PYTHON_ID


@pytest.mark.asyncio
@pytest.mark.parametrize(argnames="asynchronous", argvalues=[False, True])
@pytest.mark.parametrize(argnames="name", argvalues=["Pyth", "Python"])
async def test_environment_by_name_requires_one_match(
    *, asynchronous: bool, name: str
) -> None:
    """Reject partial names and ambiguous exact matches."""
    with respx.mock(assert_all_called=True) as router:
        _ = router.get(url=_URL).respond(
            json={
                "environments": [
                    {
                        "id": _PYTHON_ID,
                        "name": "Python",
                        "tags": [],
                        "runtime": [],
                    },
                    {"id": 42, "name": "PYTHON", "tags": [], "runtime": []},
                ]
            },
        )
        with pytest.raises(
            expected_exception=ValueError, match="Available environments"
        ):
            _ = await _lookup(asynchronous=asynchronous, name=name)
