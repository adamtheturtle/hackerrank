"""Match project environments by display name."""

from collections.abc import Sequence

from hackerrank.types import Environment


def environment_by_name(
    *, environments: Sequence[Environment], name: str
) -> Environment:
    """Return one exact case-insensitive name match."""
    matches = [
        environment
        for environment in environments
        if environment.name.casefold() == name.casefold()
    ]
    if len(matches) != 1:
        available = ", ".join(
            sorted(environment.name for environment in environments)
        )
        message = (
            f"Expected one HackerRank environment named {name!r}, found "
            f"{len(matches)}. Available environments: {available}"
        )
        raise ValueError(message)
    return matches[0]
