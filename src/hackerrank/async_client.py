"""Async HackerRank for Work API client."""

import asyncio
import builtins
from asyncio import sleep
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from http import HTTPStatus
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Self

from beartype import beartype

from hackerrank._dict_types import (
    AuditLogDict,
    CandidateInviteDict,
    CandidateSearchResultDict,
    EnvironmentDict,
    InterviewDict,
    InterviewTemplateDict,
    InterviewTranscriptDict,
    InviterDict,
    QuestionDict,
    SCIMMessageDict,
    SCIMTeamDict,
    SCIMUserDict,
    TeamDict,
    TemplateDict,
    TestCandidateDict,
    TestDict,
    UserDict,
    UserTeamMembershipDict,
)
from hackerrank._environment_lookup import environment_by_name
from hackerrank._interview_template_questions import (
    QUESTION_ADD_PAUSE_SECONDS,
    question_membership_changes,
    template_question_ids,
)
from hackerrank._pagination import async_iter_items
from hackerrank._project_archive import project_archive
from hackerrank._question_requests import async_question_request
from hackerrank._question_updates import question_update_body
from hackerrank._request_types import MultipartFiles
from hackerrank._request_urls import question_write_url
from hackerrank._responses import (
    environment_response,
    interview_items,
    object_response,
    optional_response,
    response_data,
    response_items,
)
from hackerrank._retries import async_request_with_retries, retry_question_read
from hackerrank.api import APIResponse, prepare_operation
from hackerrank.question_validation import (
    DEFAULT_SYSTEM_PROMPT_MAX_CHARS,
    validate_custom_system_prompt,
)
from hackerrank.transports import (
    AsyncHTTPX2Transport,
    AsyncHTTPXTransport,
    AsyncTransport,
    TransportResponse,
)
from hackerrank.types import (
    AuditLog,
    AuditLogCursorPage,
    CandidateInvite,
    CandidateSearchResult,
    Environment,
    Interview,
    InterviewArtifacts,
    InterviewArtifactsPending,
    InterviewNote,
    InterviewTemplate,
    InterviewTranscript,
    Inviter,
    JSONValue,
    Page,
    Question,
    QuestionAnswer,
    QuestionChanges,
    SCIMMessage,
    SCIMPage,
    SCIMTeam,
    SCIMUser,
    Team,
    Template,
    Test,
    TestCandidate,
    TestsUpdate,
    User,
    UserTeamMembership,
    UserUpdate,
)

_API_V3 = "/x/api/v3"
_SCIM_BASE_URL = "https://services.hackerrank.com/scim/v2"


@beartype
def _drop_none(
    data: Mapping[str, JSONValue],
    /,
) -> dict[str, JSONValue]:
    """Return a copy of ``data`` with ``None`` values removed.

    Args:
        data: The dictionary to filter.

    Returns:
        A new dictionary without ``None`` values.
    """
    return {k: v for k, v in data.items() if v is not None}


@beartype
def _coerce_int(value: object, /) -> int:
    """Coerce ``value`` to ``int``, defaulting to ``0``.

    Args:
        value: A value that may be ``int``, ``str`` or
            ``None``.

    Returns:
        The integer value, or ``0`` if conversion is not
        possible.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str) and len(value) > 0:
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


@beartype
def _coerce_str(value: object, /) -> str:
    """Coerce ``value`` to ``str``, defaulting to ``""``.

    Args:
        value: A value that may be a ``str`` or ``None``.

    Returns:
        The string value, or ``""`` if ``None``.
    """
    if isinstance(value, str):
        return value
    return ""


@beartype
def _make_page[T](
    items: list[T],
    metadata: Mapping[str, JSONValue],
    /,
) -> Page[T]:
    """Wrap ``items`` and ``metadata`` into a ``Page``.

    Args:
        items: The items in the page.
        metadata: The raw response metadata.

    Returns:
        A populated ``Page`` instance.
    """
    return Page(
        items,
        page_total=_coerce_int(metadata.get("page_total")),
        offset=_coerce_int(metadata.get("offset")),
        previous=_coerce_str(metadata.get("previous")),
        next_=_coerce_str(metadata.get("next")),
        first=_coerce_str(metadata.get("first")),
        last=_coerce_str(metadata.get("last")),
        total=_coerce_int(metadata.get("total")),
        offset_window_limit=optional_response(
            metadata.get("offset_window_limit"), int
        ),
        offset_window_exhausted=optional_response(
            metadata.get("offset_window_exhausted"), bool
        ),
    )


@beartype
def _make_scim_page[T](
    items: list[T],
    payload: Mapping[str, JSONValue],
    /,
) -> SCIMPage[T]:
    """Wrap items and a SCIM payload into a ``SCIMPage``.

    Args:
        items: The SCIM items in the page.
        payload: The raw SCIM response payload.

    Returns:
        A populated ``SCIMPage`` instance.
    """
    schemas_raw = payload.get("schemas")
    schemas: list[str] = [
        item
        for item in (schemas_raw if isinstance(schemas_raw, list) else [])
        if isinstance(item, str)
    ]
    raw_start_index = payload.get("startIndex", 1)
    start_index = (
        1 if raw_start_index is None else _coerce_int(raw_start_index)
    )
    return SCIMPage(
        items,
        schemas=schemas,
        start_index=start_index,
        items_per_page=_coerce_int(payload.get("itemsPerPage")),
        total_results=_coerce_int(payload.get("totalResults")),
    )


@beartype
def _list_params(
    *,
    limit: int | None,
    offset: int | None,
    extra: dict[str, str | int] | None,
) -> dict[str, str | int]:
    """Build query parameters for a list call.

    Args:
        limit: Maximum number of items to return.
        offset: Offset to start from.
        extra: Any extra parameters to include.

    Returns:
        The query parameter mapping.
    """
    params: dict[str, str | int] = {}
    if limit is not None:
        params["limit"] = limit
    if offset is not None:
        params["offset"] = offset
    if extra is not None and len(extra) > 0:
        params.update(extra)
    return params


@beartype
def _question_body(
    *,
    name: str | None,
    question_type: str,
    internal_notes: str | None,
    languages: builtins.list[str] | None,
    problem_statement: str | None,
    recommended_duration: int | None,
    tags: builtins.list[str] | None,
    options: builtins.list[str] | None,
    answer: QuestionAnswer | None,
    score: float | None,
    environment_id: int | None,
    role_type: str | None,
    scoring_command: str | None,
    scoring_files: builtins.list[str] | None,
    readonly_paths: builtins.list[str] | None,
    default_files: builtins.list[str] | None,
    configuration: Mapping[str, JSONValue] | None,
    testcases: Sequence[Mapping[str, JSONValue]] | None,
    custom_system_prompt: str | None,
    system_prompt_max_chars: int,
) -> dict[str, JSONValue]:
    """Build a JSON body for question create/update calls."""
    validate_custom_system_prompt(
        question_type=question_type,
        custom_system_prompt=custom_system_prompt,
        system_prompt_max_chars=system_prompt_max_chars,
    )
    answer_value = (
        answer
        if isinstance(answer, int | str) or answer is None
        else list(answer)
    )
    return _drop_none(
        {
            "name": name,
            "type": str(object=question_type),
            "internal_notes": internal_notes,
            "languages": (list(languages) if languages is not None else None),
            "problem_statement": problem_statement,
            "recommended_duration": recommended_duration,
            "tags": list(tags) if tags is not None else None,
            "options": (list(options) if options is not None else None),
            "answer": answer_value,
            "score": score,
            "environment_id": environment_id,
            "role_type": role_type,
            "scoring_command": scoring_command,
            "scoring_files": (
                list(scoring_files) if scoring_files is not None else None
            ),
            "readonly_paths": (
                list(readonly_paths) if readonly_paths is not None else None
            ),
            "default_files": (
                list(default_files) if default_files is not None else None
            ),
            "configuration": configuration,
            "testcases": (list(testcases) if testcases is not None else None),
            "custom_system_prompt": custom_system_prompt,
        },
    )


@beartype
class _AsyncNamespace:
    """Base class providing shared async request logic."""

    def __init__(
        self,
        *,
        transport: AsyncTransport,
        base_url: str,
        headers: dict[str, str],
        retries: int,
        pause: Callable[[float], Awaitable[None]] = sleep,  # noqa: NOD001 - inherited by public namespaces
    ) -> None:
        """Create a new async namespace.

        Args:
            transport: The async HTTP transport.
            base_url: The base URL for the API.
            headers: Headers to send with every request.
            retries: The number of times to retry a request
                which is safe to repeat.
            pause: The callable used to wait between attempts.
        """
        self.transport = transport
        self.base_url = base_url
        self.headers = headers
        self.retries = retries
        self._pause = pause

    async def _request(
        self,
        *,
        method: str,
        url: str,
        params: dict[str, str | int] | None,
        json: Mapping[str, JSONValue] | None,
        files: MultipartFiles,
        repeatable: bool,
    ) -> TransportResponse:
        """Make an async HTTP request.

        Args:
            method: The HTTP method.
            url: The URL path.
            params: Query parameters.
            json: JSON-serialisable body.
            files: Files to send as multipart form-data.
            repeatable: Whether sending this request twice has
                the same effect as sending it once. A request
                which is not repeatable is sent exactly once,
                however many retries are configured, because a
                lost response does not mean that the write did
                not happen.

        Returns:
            The transport response.

        Raises:
            HackerRankError: If the response has an error
                or redirect status code.
        """
        full_url = self.base_url + question_write_url(method=method, url=url)
        return await async_request_with_retries(
            request=lambda: async_question_request(
                transport=self.transport,
                method=method,
                url=full_url,
                headers=self.headers,
                params=params,
                json=json,
                files=files,
            ),
            retries=self.retries,
            pause=self._pause,
            repeatable=repeatable,
            files=files,
        )


@beartype
class AsyncInterviewsNamespace(_AsyncNamespace):
    """Async namespace for interview operations."""

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
        created_at: str | None = None,
        updated_at: str | None = None,
        ended_at: str | None = None,
        user: int | None = None,
        interviewers: int | None = None,
        access: str | None = None,
        current_status: int | None = None,
        order_by: str | None = None,
        order_dir: str | None = None,
    ) -> Page[Interview]:
        """List interviews.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.
            created_at: ``from..to`` filter for creation time.
            updated_at: ``from..to`` filter for update time.
            ended_at: ``from..to`` filter for ending time.
            user: Filter by creator user ID.
            interviewers: Filter by interviewer user ID.
            access: Access filter (``owned`` or ``shared``).
            current_status: Status filter (``0`` new, ``1``
                active, ``2`` ended, ``3`` paused).
            order_by: Sort key (``title``, ``id``,
                ``created_at``, ``ended_at``,
                ``current_status``, or ``user``).
            order_dir: Sort direction (``asc`` or ``desc``).

        Returns:
            A page of interviews.
        """
        extra: dict[str, str | int] = {}
        if created_at is not None:
            extra["created_at"] = created_at
        if updated_at is not None:
            extra["updated_at"] = updated_at
        if ended_at is not None:
            extra["ended_at"] = ended_at
        if user is not None:
            extra["user"] = user
        if interviewers is not None:
            extra["interviewers"] = interviewers
        if access is not None:
            extra["access"] = access
        if current_status is not None:
            extra["current_status"] = current_status
        if order_by is not None:
            extra["order_by"] = order_by
        if order_dir is not None:
            extra["order_dir"] = order_dir
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/interviews",
            params=_list_params(
                limit=limit,
                offset=offset,
                extra=extra if len(extra) > 0 else None,
            ),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = interview_items(value=payload.get("data", []))
        items: list[Interview] = [
            Interview.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)

    async def create(
        self,
        *,
        title: str,
        from_: str | None = None,
        to: str | None = None,
        notes: str | None = None,
        resume_url: str | None = None,
        interviewers: builtins.list[str | Mapping[str, str]] | None = None,
        result_url: str | None = None,
        candidate: Mapping[str, JSONValue] | None = None,
        send_email: bool | None = None,
        metadata: Mapping[str, JSONValue] | None = None,
        interview_template_id: int | None = None,
        ai_assistant_available: bool | None = None,
    ) -> Interview:
        """Create an interview.

        Not safe to retry: a lost response may still have created the
        interview, so a second attempt can leave a duplicate.

        Args:
            title: Title of the interview.
            from_: Scheduled start time.
            to: Scheduled end time.
            notes: Private notes.
            resume_url: URL to the candidate resume.
            interviewers: Interviewer emails or email/name objects.
            result_url: URL invoked when the interview ends.
            candidate: Candidate details.
            send_email: Whether to send an email invite.
            metadata: Arbitrary metadata.
            interview_template_id: Template to apply.
            ai_assistant_available: Whether the AI assistant
                is available for this interview.

        Returns:
            The created interview.
        """
        body = _drop_none(
            {
                "title": title,
                "from": from_,
                "to": to,
                "notes": notes,
                "resume_url": resume_url,
                "interviewers": (
                    list(interviewers) if interviewers is not None else None
                ),
                "result_url": result_url,
                "candidate": candidate,
                "send_email": send_email,
                "metadata": metadata,
                "interview_template_id": interview_template_id,
                "ai_assistant_available": ai_assistant_available,
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/interviews",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return Interview.from_dict(
            data=response_data(response.json(), InterviewDict)
        )

    async def get(self, *, interview_id: str) -> Interview:
        """Retrieve an interview.

        Args:
            interview_id: The id of the interview.

        Returns:
            The interview.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/interviews/{interview_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return Interview.from_dict(
            data=response_data(response.json(), InterviewDict)
        )

    async def update(
        self,
        *,
        interview_id: str,
        title: str,
        from_: str,
        to: str,
        notes: str,
        resume_url: str,
        result_url: str,
        candidate: Mapping[str, JSONValue],
        send_email: bool,
        metadata: Mapping[str, JSONValue],
        interview_template_id: int,
        interviewers: (
            builtins.list[str] | builtins.list[Mapping[str, JSONValue]] | None
        ) = None,
        replace_interviewers: bool | None = None,
        ai_assistant_available: bool | None = None,
    ) -> Interview:
        """Update an interview.

        Safe to retry: the request replaces the interview's fields, so
        sending it twice has the same effect as sending it once.

        Args:
            interview_id: The id of the interview.
            title: New title.
            from_: New start time.
            to: New end time.
            notes: New private notes.
            resume_url: New resume URL.
            result_url: New result URL.
            candidate: New candidate details.
            send_email: Whether to send an email.
            metadata: New metadata.
            interview_template_id: New template id.
            interviewers: Interviewer emails, or objects with
                ``email`` / ``name``. Used with
                ``replace_interviewers``.
            replace_interviewers: When ``True``, replace the
                existing interviewer list with
                ``interviewers``.
            ai_assistant_available: Whether the AI assistant
                is available for this interview.

        Returns:
            The updated interview.
        """
        body = _drop_none(
            {
                "title": title,
                "from": from_,
                "to": to,
                "notes": notes,
                "resume_url": resume_url,
                "interviewers": (
                    list(interviewers) if interviewers is not None else None
                ),
                "result_url": result_url,
                "candidate": candidate,
                "send_email": send_email,
                "replace_interviewers": replace_interviewers,
                "metadata": metadata,
                "interview_template_id": interview_template_id,
                "ai_assistant_available": ai_assistant_available,
            },
        )
        response = await self._request(
            method="PUT",
            url=f"{_API_V3}/interviews/{interview_id}",
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )
        return Interview.from_dict(
            data=response_data(response.json(), InterviewDict)
        )

    async def delete(self, *, interview_id: str) -> None:
        """Delete an interview.

        Safe to retry: the interview is gone either way, though a
        repeat may report that it was not found.

        Args:
            interview_id: The id of the interview.
        """
        await self._request(
            method="DELETE",
            url=f"{_API_V3}/interviews/{interview_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )

    async def get_transcript(
        self,
        *,
        interview_id: str,
    ) -> InterviewTranscript:
        """Retrieve the transcript of an interview.

        Args:
            interview_id: The id of the interview.

        Returns:
            The transcript.
        """
        response = await self._request(
            method="GET",
            url=(f"{_API_V3}/interviews/{interview_id}/transcript"),
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return InterviewTranscript.from_dict(
            data=response_data(response.json(), InterviewTranscriptDict)
        )

    async def get_artifacts(
        self,
        *,
        interview_id: str,
    ) -> InterviewArtifacts | InterviewArtifactsPending:
        """Retrieve artifact metadata, or a pending result with retry
        delay.

        Args:
            interview_id: The interview record ID.

        Returns:
            Metadata or an explicit HTTP 202 pending result.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/interviews/{interview_id}/artifacts",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        if response.status_code == HTTPStatus.ACCEPTED:
            payload = object_response(value=response.json())
            delay = next(
                (
                    value
                    for key, value in response.headers.items()
                    if key.lower() == "retry-after"
                ),
                None,
            )
            return InterviewArtifactsPending(
                message=response_data(payload["message"], str),
                retry_after=int(delay) if delay is not None else None,
            )
        return InterviewArtifacts.from_dict(data=response.json())

    async def get_notes(
        self,
        *,
        interview_id: str,
        note_ids: Sequence[int] | None = None,
    ) -> builtins.list[InterviewNote]:
        """Retrieve the interviewer notes visible to this user.

        Args:
            interview_id: The interview record ID.
            note_ids: Optional note IDs, encoded as a comma-separated array.

        Returns:
            The visible notes.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/interviews/{interview_id}/notes",
            params={
                "note_ids": ",".join(
                    str(object=note_id) for note_id in note_ids
                )
            }
            if note_ids is not None
            else None,
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        return [
            InterviewNote.from_dict(data=note)
            for note in response_data(
                payload.get("notes", []), builtins.list[object]
            )
        ]

    async def update_note(
        self,
        *,
        interview_id: str,
        content: str,
    ) -> InterviewNote:
        """Create or replace the current user's interviewer note.

        Safe to retry: each call replaces the current user's note content.

        Args:
            interview_id: The interview record ID.
            content: Exact note content; an empty string clears it.

        Returns:
            The saved content and update timestamp.
        """
        response = await self._request(
            method="PATCH",
            url=f"{_API_V3}/interviews/{interview_id}/notes",
            params=None,
            json={"content": content},
            files=None,
            repeatable=True,
        )
        return InterviewNote.from_dict(data=response.json())


@beartype
class AsyncExplicitSharingRolesNamespace(_AsyncNamespace):
    """Async namespace for interview-template explicit sharing."""

    async def update_access(
        self,
        *,
        template_id: int | str,
        explicit_roles: Sequence[Mapping[str, JSONValue]],
    ) -> None:
        """Grant or change access to a template.

        Safe to retry: the request replaces the given roles rather than
        adding to them.

        Args:
            template_id: The id of the template.
            explicit_roles: The accesses to grant. Each item is a
                mapping with ``rollable_type`` (``"user"``, ``"team"``
                or ``"company"``), ``role_name`` (``"viewer"`` or
                ``"editor"``) and, unless the type is ``"company"``,
                ``rollable_id`` keys.
        """
        await self._request(
            method="POST",
            url=(
                f"{_API_V3}/interview_templates/{template_id}"
                f"/explicit_sharing_roles/update_access"
            ),
            json={"explicit_roles": [dict(role) for role in explicit_roles]},
            params=None,
            files=None,
            repeatable=True,
        )

    async def remove_access(
        self,
        *,
        template_id: int | str,
        explicit_roles: Sequence[Mapping[str, JSONValue]],
    ) -> None:
        """Revoke access to a template.

        Safe to retry: the roles are gone either way.

        Args:
            template_id: The id of the template.
            explicit_roles: The accesses to revoke. Each item is a
                mapping with ``rollable_type`` (``"user"``, ``"team"``
                or ``"company"``) and, unless the type is
                ``"company"``, ``rollable_id`` keys.
        """
        await self._request(
            method="DELETE",
            url=(
                f"{_API_V3}/interview_templates/{template_id}"
                f"/explicit_sharing_roles/remove_access"
            ),
            json={"explicit_roles": [dict(role) for role in explicit_roles]},
            params=None,
            files=None,
            repeatable=True,
        )


@beartype
class AsyncInterviewTemplatesNamespace(_AsyncNamespace):
    """Async namespace for interview-template operations."""

    def __init__(
        self,
        *,
        transport: AsyncTransport,
        base_url: str,
        headers: dict[str, str],
        retries: int,
        pause: Callable[[float], Awaitable[None]] = sleep,
    ) -> None:
        """Create the namespace.

        Args:
            transport: The HTTP transport.
            base_url: The base URL for the API.
            headers: Headers to send with every request.
            retries: The number of times to retry a request
                which is safe to repeat.
            pause: The callable used to wait between attempts.
        """
        super().__init__(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.explicit_sharing_roles: AsyncExplicitSharingRolesNamespace = (
            AsyncExplicitSharingRolesNamespace(
                transport=transport,
                base_url=base_url,
                headers=headers,
                retries=retries,
                pause=pause,
            )
        )

    def iter_all(
        self,
        *,
        page_size: int = 100,
        filter: str | None = None,  # noqa: A002  # pylint: disable=redefined-builtin
    ) -> AsyncIterator[InterviewTemplate]:
        """Iterate through all interview templates.

        Args:
            page_size: Maximum records requested per page. Must be positive.
            filter: Ownership filter accepted by list.

        Returns:
            An asynchronous iterator of interview templates.

        Raises:
            ValueError: If page_size is not positive.
            RuntimeError: If listing repeats a page or hits a server limit.
        """

        async def _fetch(offset: int, /) -> Page[InterviewTemplate]:
            """Fetch a page with the original listing filters."""
            return await self.list(
                limit=page_size,
                offset=offset,
                filter=filter,
            )

        return async_iter_items(fetch=_fetch, page_size=page_size)

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
        filter: str | None = None,  # noqa: A002  # pylint: disable=redefined-builtin
    ) -> Page[InterviewTemplate]:
        """List interview templates.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.
            filter: Ownership filter (``owned`` or
                ``shared``).

        Returns:
            A page of interview templates.
        """
        extra: dict[str, str | int] = {}
        if filter is not None:
            extra["filter"] = filter
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/interview_templates",
            params=_list_params(
                limit=limit,
                offset=offset,
                extra=extra if len(extra) > 0 else None,
            ),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=InterviewTemplateDict,
        )
        items: list[InterviewTemplate] = [
            InterviewTemplate.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)

    async def create(
        self,
        *,
        name: str,
        role_id: str | None = None,
        question_ids: Sequence[int] | None = None,
    ) -> InterviewTemplate:
        """Create an interview template.

        Not safe to retry: a lost response may still have created the
        template, so a second attempt can leave a duplicate.

        Args:
            name: The template name.
            role_id: Role unique id for the template.
            question_ids: Question ids to add to the template.

        Returns:
            The created interview template.
        """
        body = _drop_none(
            {
                "name": name,
                "role_id": role_id,
                "question_ids": (
                    list(question_ids) if question_ids is not None else None
                ),
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/interview_templates",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return InterviewTemplate.from_dict(
            data=response_data(response.json(), InterviewTemplateDict)
        )

    async def get(
        self,
        *,
        template_id: int | str,
    ) -> InterviewTemplate:
        """Retrieve an interview template.

        Args:
            template_id: The id of the template.

        Returns:
            The template.
        """
        response = await self._request(
            method="GET",
            url=(f"{_API_V3}/interview_templates/{template_id}"),
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return InterviewTemplate.from_dict(
            data=response_data(response.json(), InterviewTemplateDict)
        )

    async def update(
        self,
        *,
        template_id: int | str,
        name: str | None = None,
        role_id: str | None = None,
        scorecard_id: int | None = None,
    ) -> InterviewTemplate:
        """Update an interview template.

        Safe to retry: the request replaces the template's fields.

        Args:
            template_id: The id of the template.
            name: New name.
            role_id: New role unique id.
            scorecard_id: New scorecard id.

        Returns:
            The updated interview template.
        """
        body = _drop_none(
            {
                "name": name,
                "role_id": role_id,
                "scorecard_id": scorecard_id,
            },
        )
        response = await self._request(
            method="PUT",
            url=(f"{_API_V3}/interview_templates/{template_id}"),
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )
        return InterviewTemplate.from_dict(
            data=response_data(response.json(), InterviewTemplateDict)
        )

    async def delete(self, *, template_id: int | str) -> None:
        """Delete an interview template.

        Safe to retry: the template is gone either way, though a repeat
        may report that it was not found.

        Args:
            template_id: The id of the template.
        """
        await self._request(
            method="DELETE",
            url=(f"{_API_V3}/interview_templates/{template_id}"),
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )

    async def add_questions(
        self,
        *,
        template_id: int | str,
        question_ids: Sequence[int],
    ) -> InterviewTemplate:
        """Add questions to an interview template.

        Safe to retry: a question already on the template is not added
        twice.

        Args:
            template_id: The id of the template.
            question_ids: The ids of the questions to add. Each must be
                accessible to the current user.

        Returns:
            The updated interview template.
        """
        response = await self._request(
            method="PUT",
            url=(f"{_API_V3}/interview_templates/{template_id}/add_questions"),
            json={"question_ids": list(question_ids)},
            params=None,
            files=None,
            repeatable=True,
        )
        return InterviewTemplate.from_dict(
            data=response_data(response.json(), InterviewTemplateDict)
        )

    async def remove_question(
        self,
        *,
        template_id: int | str,
        question_id: int,
    ) -> InterviewTemplate:
        """Remove a question from an interview template.

        Safe to retry: the question is gone from the template either
        way.

        Args:
            template_id: The id of the template.
            question_id: The id of the question to remove.

        Returns:
            The updated interview template.
        """
        response = await self._request(
            method="DELETE",
            url=(
                f"{_API_V3}/interview_templates/{template_id}/remove_question"
            ),
            params={"question_id": question_id},
            json=None,
            files=None,
            repeatable=True,
        )
        return InterviewTemplate.from_dict(
            data=response_data(response.json(), InterviewTemplateDict)
        )

    async def reconcile_questions(
        self,
        *,
        template_id: int | str,
        question_ids: Sequence[int],
    ) -> InterviewTemplate:
        """Reconcile an interview template with the desired question IDs.

        Send missing IDs in the supplied order before removing extras.
        Duplicate IDs count once. An empty sequence removes all questions.
        An order-only change requires no writes. HackerRank controls the
        order of the questions returned by the API.

        Each request uses the client's retry policy. The separate requests
        do not lock the template. If a write fails, call this method again
        with the same IDs to read the current membership and apply any
        remaining changes.

        Args:
            template_id: The ID of the template.
            question_ids: The complete desired question membership.

        Returns:
            The template as read after any changes.

        Raises:
            ValueError: If the initial response omits question membership.
        """
        template = await self.get(template_id=template_id)
        changes = question_membership_changes(
            template=template, question_ids=question_ids
        )
        if bool(changes.additions):
            _ = await self.add_questions(
                template_id=template_id, question_ids=changes.additions
            )
        for question_id in changes.removals:
            _ = await self.remove_question(
                template_id=template_id, question_id=question_id
            )
        if bool(changes.additions) or bool(changes.removals):
            return await self.get(template_id=template_id)
        return template

    async def reconcile_question_order(
        self,
        *,
        template_id: int | str,
        question_ids: Sequence[int],
    ) -> InterviewTemplate:
        """Bring a template's questions into the supplied order.

        When membership and order match, return the template after a read.
        Otherwise, clear its membership and add questions individually with
        two seconds between additions. Duplicate IDs use their first position.
        Check membership and order again after writing.

        The template is temporarily empty during a rebuild. If a request
        fails or the resulting membership is incomplete, attempt to restore
        the previous membership. The requests use the client's retry policy.
        Coordinate concurrent updates to the same template externally.

        Args:
            template_id: The ID of the template.
            question_ids: The desired question IDs in order.

        Returns:
            The template with the requested question list.

        Raises:
            ValueError: If HackerRank omits membership or returns a question
                list that differs from the requested list after rebuilding.
        """
        template = await self.get(template_id=template_id)
        previous = template_question_ids(template=template)
        expected = list(dict.fromkeys(question_ids))
        if previous == expected:
            return template

        rebuilt = False
        try:
            cleared = await self.reconcile_questions(
                template_id=template_id, question_ids=[]
            )
            if template_question_ids(template=cleared) != []:
                message = (
                    f"Interview template {template_id} did not clear its "
                    "questions."
                )
                raise ValueError(message)
            for index, question_id in enumerate(iterable=expected):
                if index > 0:
                    await self._pause(QUESTION_ADD_PAUSE_SECONDS)
                _ = await self.add_questions(
                    template_id=template_id, question_ids=[question_id]
                )
            updated = (
                await self.get(template_id=template_id)
                if bool(expected)
                else cleared
            )
            actual = template_question_ids(template=updated)
            rebuilt = set(actual) == set(expected)
        finally:
            if not rebuilt:
                _ = await self.reconcile_questions(
                    template_id=template_id, question_ids=previous
                )

        if actual != expected:
            message = (
                f"Interview template {template_id} did not retain the "
                "requested question order."
            )
            raise ValueError(message)
        return updated


@beartype
@beartype
class AsyncEnvironmentsNamespace(_AsyncNamespace):
    """Async namespace for project-question environment operations."""

    async def list(self) -> builtins.list[Environment]:
        """List project-question environments.

        Returns:
            The available environments.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/environments",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("environments", []),
            item_type=EnvironmentDict,
        )
        return [Environment.from_dict(data=item) for item in raw_items]

    async def get_by_name(self, *, name: str) -> Environment:
        """Retrieve the sole exact case-insensitive name match.

        Args:
            name: The environment's display name.

        Returns:
            The matching environment.

        Raises:
            ValueError: The name is unavailable or ambiguous.
        """
        return environment_by_name(environments=await self.list(), name=name)

    async def get(self, *, environment_id: int) -> Environment:
        """Retrieve a project-question environment.

        Args:
            environment_id: The id of the environment.

        Returns:
            The environment.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/environments/{environment_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        return Environment.from_dict(
            data=environment_response(value=payload["environment"]),
        )


@beartype
class AsyncQuestionsNamespace(_AsyncNamespace):
    """Async namespace for question operations."""

    system_prompt_max_chars = DEFAULT_SYSTEM_PROMPT_MAX_CHARS

    def iter_all(
        self,
        *,
        page_size: int = 100,
        status: str | None = None,
        access: builtins.list[str] | None = None,
        difficulty: builtins.list[str] | None = None,
        type: builtins.list[str] | None = None,  # noqa: A002  # pylint: disable=redefined-builtin
        owner: builtins.list[str] | None = None,
        tags: builtins.list[str] | None = None,
        skills: builtins.list[str] | None = None,
        languages: builtins.list[str] | None = None,
    ) -> AsyncIterator[Question]:
        """Iterate through all questions.

        Args:
            page_size: Maximum records requested per page. Must be positive.
            status: The same status filter accepted by list.
            access: The same access filter accepted by list.
            difficulty: The same difficulty filter accepted by list.
            type: The same type filter accepted by list.
            owner: The same owner filter accepted by list.
            tags: The same tags filter accepted by list.
            skills: The same skills filter accepted by list.
            languages: The same languages filter accepted by list.

        Returns:
            An asynchronous iterator of questions.

        Raises:
            ValueError: If page_size is not positive.
            RuntimeError: If listing repeats a page or hits a server limit.
        """
        access = None if access is None else list(access)
        difficulty = None if difficulty is None else list(difficulty)
        type_values = None if type is None else list(type)
        owner = None if owner is None else list(owner)
        tags = None if tags is None else list(tags)
        skills = None if skills is None else list(skills)
        languages = None if languages is None else list(languages)

        async def _fetch(offset: int, /) -> Page[Question]:
            """Fetch a page with the original listing filters."""
            return await self.list(
                limit=page_size,
                offset=offset,
                status=status,
                access=access,
                difficulty=difficulty,
                type=type_values,
                owner=owner,
                tags=tags,
                skills=skills,
                languages=languages,
            )

        return async_iter_items(fetch=_fetch, page_size=page_size)

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
        status: str | None = None,
        access: builtins.list[str] | None = None,
        difficulty: builtins.list[str] | None = None,
        type: builtins.list[str] | None = None,  # noqa: A002  # pylint: disable=redefined-builtin
        owner: builtins.list[str] | None = None,
        tags: builtins.list[str] | None = None,
        skills: builtins.list[str] | None = None,
        languages: builtins.list[str] | None = None,
    ) -> Page[Question]:
        """List questions.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.
            status: Question status (``active`` or
                ``archived``).
            access: Access filter values (``library``,
                ``owned``, and/or ``shared``).
            difficulty: Difficulty values (comma-separated).
            type: Question types (comma-separated).
            owner: Owning user IDs (comma-separated).
            tags: Tags (comma-separated).
            skills: Skills (comma-separated).
            languages: Languages (comma-separated).

        Returns:
            A page of questions.
        """
        extra: dict[str, str | int] = {}
        if status is not None:
            extra["status"] = status
        if access is not None:
            extra["access"] = ",".join(access)
        if difficulty is not None:
            extra["difficulty"] = ",".join(difficulty)
        if type is not None:
            extra["type"] = ",".join(type)
        if owner is not None:
            extra["owner"] = ",".join(owner)
        if tags is not None:
            extra["tags"] = ",".join(tags)
        if skills is not None:
            extra["skills"] = ",".join(skills)
        if languages is not None:
            extra["languages"] = ",".join(languages)
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/questions",
            params=_list_params(
                limit=limit,
                offset=offset,
                extra=extra if len(extra) > 0 else None,
            ),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=QuestionDict,
        )
        items: list[Question] = [
            Question.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)

    async def get(self, *, question_id: str) -> Question:
        """Retrieve a question.

        If a known question ID returns HTTP 404, check
        ``iter_all(status="archived")`` to see whether it was archived.

        Args:
            question_id: The id of the question.

        Returns:
            The question.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/questions/{question_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return Question.from_dict(
            data=response_data(response.json(), QuestionDict)
        )

    async def wait_until_readable(
        self, *, question_id: str, retry_delays: Sequence[float | int]
    ) -> Question:
        """Read a recently created question, retrying a 404 on a schedule.

        The first read is immediate. Each delay allows one more read.
        Other errors propagate from the ordinary question read.

        Args:
            question_id: The ID returned by question creation.
            retry_delays: Finite, non-negative delays in seconds.

        Returns:
            The question once it becomes readable.

        Raises:
            ValueError: If any retry delay is negative or non-finite.
            NotFoundError: If the final read still returns a 404.
        """
        read = retry_question_read(read=self.get, retry_delays=retry_delays)
        return await read(question_id=question_id)

    async def create(
        self,
        *,
        name: str,
        type: str,  # noqa: A002  # pylint: disable=redefined-builtin
        problem_statement: str,
        recommended_duration: int,
        internal_notes: str | None = None,
        languages: builtins.list[str] | None = None,
        tags: builtins.list[str] | None = None,
        options: builtins.list[str] | None = None,
        answer: QuestionAnswer | None = None,
        score: float | None = None,
        environment_id: int | None = None,
        role_type: str | None = None,
        scoring_command: str | None = None,
        scoring_files: builtins.list[str] | None = None,
        readonly_paths: builtins.list[str] | None = None,
        default_files: builtins.list[str] | None = None,
        configuration: Mapping[str, JSONValue] | None = None,
        testcases: builtins.list[Mapping[str, JSONValue]] | None = None,
        custom_system_prompt: str | None = None,
    ) -> Question:
        """Create a question.

        Not safe to retry: a lost response may still have created the
        question, and this API cannot delete questions, so a duplicate
        has to be removed by hand in the web interface.

        Args:
            name: Question name.
            type: A QuestionType value or an API type string.
            problem_statement: Problem statement.
            recommended_duration: Recommended duration.
            internal_notes: Private notes.
            languages: Supported languages.
            tags: Tags.
            options: MCQ options.
            answer: Correct MCQ answer in its original string, integer,
                or integer-list form.
            score: Maximum score for project questions.
            environment_id: Environment id for a fullstack question.
            role_type: Role type for a fullstack question.
            scoring_command: Command used to score the submission.
            scoring_files: Files that hold scoring tests.
            readonly_paths: Paths the candidate cannot edit.
            default_files: File paths opened by default.
            configuration: Project configuration.
            testcases: Project scoring test cases.
            custom_system_prompt: AI assistant prompt for project questions,
                subject to the client character limit. None omits the field;
                an empty string
                explicitly clears it. Whitespace is preserved. Known
                unsupported question types raise ValueError before a request.

        Returns:
            The created question.
        """
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/questions",
            json=_question_body(
                name=name,
                question_type=type,
                internal_notes=internal_notes,
                languages=languages,
                problem_statement=problem_statement,
                recommended_duration=recommended_duration,
                tags=tags,
                options=options,
                answer=answer,
                score=score,
                environment_id=environment_id,
                role_type=role_type,
                scoring_command=scoring_command,
                scoring_files=scoring_files,
                readonly_paths=readonly_paths,
                default_files=default_files,
                configuration=configuration,
                testcases=testcases,
                custom_system_prompt=custom_system_prompt,
                system_prompt_max_chars=self.system_prompt_max_chars,
            ),
            params=None,
            files=None,
            repeatable=False,
        )
        return Question.from_dict(
            data=response_data(response.json(), QuestionDict)
        )

    async def update(
        self,
        *,
        question_id: str,
        name: str,
        # pylint: disable-next=redefined-builtin
        type: str,  # noqa: A002
        internal_notes: str,
        languages: builtins.list[str],
        problem_statement: str,
        recommended_duration: int,
        tags: builtins.list[str],
        options: builtins.list[str],
        answer: QuestionAnswer,
        score: float | None = None,
        environment_id: int | None = None,
        role_type: str | None = None,
        scoring_command: str | None = None,
        scoring_files: builtins.list[str] | None = None,
        readonly_paths: builtins.list[str] | None = None,
        default_files: builtins.list[str] | None = None,
        configuration: Mapping[str, JSONValue] | None = None,
        testcases: builtins.list[Mapping[str, JSONValue]] | None = None,
        custom_system_prompt: str | None = None,
    ) -> Question | None:
        """Update a question.

        Safe to retry: the request replaces the question's fields.

        Args:
            question_id: The id of the question.
            name: New name.
            type: New question type.
            internal_notes: New internal notes.
            languages: New supported languages.
            problem_statement: New problem statement.
            recommended_duration: New recommended duration.
            tags: New tags.
            options: New MCQ options.
            answer: New MCQ answer in its original string, integer,
                or integer-list form.
            score: New maximum score.
            environment_id: Environment ID to send in the update request.
                HackerRank can accept the update and retain the original
                environment. Read back the question with ``get()`` and check
                its ``environment_id``. To select a different environment
                when the update leaves it unchanged, pass ``environment_id``
                to ``create()`` when creating a replacement fullstack question.
            role_type: New role type.
            scoring_command: New scoring command.
            scoring_files: New scoring files.
            readonly_paths: New read-only paths.
            default_files: New default file paths.
            configuration: Project configuration to merge.
            testcases: New project scoring test cases.
            custom_system_prompt: AI assistant prompt for project questions,
                subject to the client character limit. None omits the field;
                an empty string
                explicitly clears it. Whitespace is preserved. Known
                unsupported question types raise ValueError before a request.

        Returns:
            The updated question when returned by the API, otherwise
            ``None``.
        """
        response = await self._request(
            method="PUT",
            url=f"{_API_V3}/questions/{question_id}",
            json=_question_body(
                name=name,
                question_type=type,
                internal_notes=internal_notes,
                languages=languages,
                problem_statement=problem_statement,
                recommended_duration=recommended_duration,
                tags=tags,
                options=options,
                answer=answer,
                score=score,
                environment_id=environment_id,
                role_type=role_type,
                scoring_command=scoring_command,
                scoring_files=scoring_files,
                readonly_paths=readonly_paths,
                default_files=default_files,
                configuration=configuration,
                testcases=testcases,
                custom_system_prompt=custom_system_prompt,
                system_prompt_max_chars=self.system_prompt_max_chars,
            ),
            params=None,
            files=None,
            repeatable=True,
        )
        if bool(response.content):
            return Question.from_dict(
                data=response_data(response.json(), QuestionDict)
            )
        return None

    async def update_internal_notes(
        self,
        *,
        question_id: str,
        internal_notes: str,
    ) -> Question | None:
        """Update notes using the current required question fields.

        Reads the current question and sends the requested notes with
        required fields unchanged.
        Every call writes notes, including when the text is unchanged.

        Safe to retry: the request replaces notes and required fields.

        Args:
            question_id: The id of the question.
            internal_notes: Desired private interviewer notes.

        Returns:
            The updated question when returned by the API, otherwise
            ``None``.

        Raises:
            ValueError: If required fields are absent.
        """
        return await self.update_metadata(
            question_id=question_id,
            changes=QuestionChanges(internal_notes=internal_notes),
        )

    async def update_metadata(
        self,
        *,
        question_id: str,
        changes: QuestionChanges,
        skip_unchanged: bool = False,
        expected_type: str | None = None,
        expected_status: str | None = None,
    ) -> Question | None:
        """Read current metadata and apply selected changes.

        Send required fields and only the selected optional fields.
        None preserves a field; empty strings and lists explicitly clear it.
        The read and write are separate requests without a concurrency lock.

        Safe to retry: the write replaces the selected and required fields.

        Args:
            question_id: The id of the question.
            changes: Metadata fields to replace.
            skip_unchanged: Skip the write when all selected values match
                those returned by the API. Fields absent from the response
                still trigger a write.
            expected_type: Require this question type before updating.
            expected_status: Require this question status before updating.

        Returns:
            The current question when the write is skipped, or the updated
            question if the API returns one after the write. A write with no
            response body returns None.

        Raises:
            ValueError: If required fields are absent after applying changes,
                a custom system prompt is invalid, or the type or status
                differs from the expected value.
        """
        current = await self.get(question_id=question_id)
        body = question_update_body(
            question=current,
            changes=changes,
            skip_unchanged=skip_unchanged,
            expected_type=expected_type,
            expected_status=expected_status,
            system_prompt_max_chars=self.system_prompt_max_chars,
        )
        if body is None:
            return current
        response = await self._request(
            method="PUT",
            url=f"{_API_V3}/questions/{question_id}",
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )
        if bool(response.content):
            return Question.from_dict(
                data=response_data(response.json(), QuestionDict)
            )
        return None

    async def upload_project_directory(
        self,
        *,
        question_id: str,
        directory: Path,
    ) -> dict[str, JSONValue]:
        """Upload a prepared project directory for a fullstack question.

        File operations and compression run in a worker thread.

        Safe to retry: uploading again replaces the project archive.

        After a read timeout, matching stored file names and contents prove
        the upload succeeded without sending it again. An unverified
        upload retains the original timeout and configured retry policy.

        Args:
            question_id: The id of the question.
            directory: Directory containing the files to upload. All files,
                including hidden files, are included with relative paths.
                Prepare a staging directory to filter or transform files.

        Returns:
            The raw API response, including ``file_url`` and ``file_path``.

        Raises:
            NotADirectoryError: If the directory does not exist or is a file.
            ValueError: If the directory contains a symbolic link.
        """
        archive = await asyncio.to_thread(project_archive, directory=directory)
        return await self.upload_project_zip(
            question_id=question_id,
            file=archive,
        )

    async def upload_project_zip(
        self,
        *,
        question_id: str,
        file: bytes | BinaryIO,
        filename: str = "project.zip",
        content_type: str = "application/zip",
    ) -> dict[str, JSONValue]:
        """Upload a project zip for a fullstack question.

        Safe to retry: uploading again replaces the project archive.

        After a read timeout, matching stored file names and contents prove
        the upload succeeded without sending it again. An unverified
        upload retains the original timeout and configured retry policy.

        Args:
            question_id: The id of the question.
            file: The zip file content or a binary file object.
            filename: The multipart filename.
            content_type: The multipart content type.

        Returns:
            The raw API response, including ``file_url`` and
            ``file_path``.
        """
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/questions/{question_id}/upload_project_zip",
            files={"file": (filename, file, content_type)},
            params=None,
            json=None,
            repeatable=True,
        )
        return object_response(value=response.json())

    async def update_codestubs(
        self,
        *,
        question_id: str,
        codestubs: Mapping[str, JSONValue],
    ) -> None:
        """Update custom code-stubs for a question.

        Safe to retry: the request replaces the custom code stubs.

        Args:
            question_id: The id of the question.
            codestubs: A mapping describing the code-stubs.
        """
        await self._request(
            method="PUT",
            url=(f"{_API_V3}/questions/{question_id}/custom_codestubs"),
            json=codestubs,
            params=None,
            files=None,
            repeatable=True,
        )

    async def generate_codestubs(
        self,
        *,
        question_id: str,
        body: Mapping[str, JSONValue],
    ) -> dict[str, JSONValue]:
        """Generate code-stubs for a question.

        Safe to retry: the request replaces the generated code stubs.

        Args:
            question_id: The id of the question.
            body: The generation request body.

        Returns:
            The raw API response.
        """
        response = await self._request(
            method="PUT",
            url=(f"{_API_V3}/questions/{question_id}/generate"),
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )
        return object_response(value=response.json())

    async def add_testcase(
        self,
        *,
        question_id: str,
        body: Mapping[str, JSONValue],
    ) -> dict[str, JSONValue]:
        """Add a test case to a question.

        Not safe to retry: each call appends another test case.

        Args:
            question_id: The id of the question.
            body: The test-case payload.

        Returns:
            The raw API response.
        """
        response = await self._request(
            method="POST",
            url=(f"{_API_V3}/questions/{question_id}/testcases"),
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return object_response(value=response.json())

    async def update_testcase(
        self,
        *,
        question_id: str,
        testcase_id: str,
        body: Mapping[str, JSONValue],
    ) -> None:
        """Update an existing test case.

        Safe to retry: the request replaces the test case.

        Args:
            question_id: The id of the question.
            testcase_id: The id of the test case.
            body: The test-case payload.
        """
        await self._request(
            method="PUT",
            url=(f"{_API_V3}/questions/{question_id}/testcases/{testcase_id}"),
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )

    async def delete_testcase(
        self,
        *,
        question_id: str,
        testcase_id: str,
    ) -> None:
        """Delete a single test case.

        Safe to retry: the test case is gone either way, though a
        repeat may report that it was not found.

        Args:
            question_id: The id of the question.
            testcase_id: The id of the test case.
        """
        await self._request(
            method="DELETE",
            url=(f"{_API_V3}/questions/{question_id}/testcases/{testcase_id}"),
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )

    async def delete_all_testcases(self, *, question_id: str) -> None:
        """Delete every test case on a question.

        Safe to retry: the test cases are gone either way.

        Args:
            question_id: The id of the question.
        """
        await self._request(
            method="DELETE",
            url=(f"{_API_V3}/questions/{question_id}/testcases/delete_all"),
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )


@beartype
class AsyncTestCandidatesNamespace(_AsyncNamespace):
    """Async namespace for candidates of a test."""

    async def list(
        self,
        *,
        test_id: str,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[TestCandidate]:
        """List candidates for a test.

        Args:
            test_id: The id of the test.
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of candidates.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/tests/{test_id}/candidates",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=TestCandidateDict,
        )
        items: list[TestCandidate] = [
            TestCandidate.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)

    async def search(
        self,
        *,
        test_id: str,
        search: str,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[TestCandidate]:
        """Search candidates within a test.

        Args:
            test_id: The id of the test.
            search: Search query.
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of candidates.
        """
        params = _list_params(
            limit=limit,
            offset=offset,
            extra={"search": search},
        )
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/tests/{test_id}/candidates/search",
            params=params,
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=TestCandidateDict,
        )
        items: list[TestCandidate] = [
            TestCandidate.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)

    async def invite(
        self,
        *,
        test_id: str,
        email: str,
        full_name: str | None = None,
        ats_state: int | None = None,
        send_email: bool | None = None,
        evaluator_email: str | None = None,
        test_result_url: str | None = None,
        test_finish_url: str | None = None,
        tags: builtins.list[str] | None = None,
        invite_valid_from: str | None = None,
        invite_valid_to: str | None = None,
        force: bool | None = None,
        force_reattempt: bool | None = None,
        accommodations: Mapping[str, JSONValue] | None = None,
        invite_metadata: Mapping[str, JSONValue] | None = None,
        webhook_authentication: Mapping[str, JSONValue] | None = None,
        accept_result_updates: bool | None = None,
        subject: str | None = None,
        message: str | None = None,
        template: str | None = None,
    ) -> CandidateInvite:
        """Invite a candidate to a test.

        Not safe to retry: each call invites the candidate again, which
        sends them another email.

        Args:
            test_id: The id of the test.
            email: Candidate email address.
            full_name: Candidate full name.
            ats_state: Initial ATS application state
                (``0`` to ``22``).
            send_email: Whether to send the invitation email.
            evaluator_email: Evaluator email.
            test_result_url: URL to which results are posted.
            test_finish_url: URL the candidate sees on finish.
            tags: Tags to set on the candidate.
            invite_valid_from: Invitation start time.
            invite_valid_to: Invitation end time.
            force: Force inviting even if previously invited.
            force_reattempt: Allow re-attempt.
            accommodations: Accommodation settings.
            invite_metadata: Arbitrary metadata.
            webhook_authentication: Webhook auth config.
            accept_result_updates: Accept result updates flag.
            subject: Custom email subject.
            message: Custom email message.
            template: Email template id.

        Returns:
            The invitation result, including ``test_link``.
        """
        body = _drop_none(
            {
                "email": email,
                "full_name": full_name,
                "ats_state": ats_state,
                "send_email": send_email,
                "evaluator_email": evaluator_email,
                "test_result_url": test_result_url,
                "test_finish_url": test_finish_url,
                "tags": list(tags) if tags is not None else None,
                "invite_valid_from": invite_valid_from,
                "invite_valid_to": invite_valid_to,
                "force": force,
                "force_reattempt": force_reattempt,
                "accommodations": accommodations,
                "invite_metadata": invite_metadata,
                "webhook_authentication": webhook_authentication,
                "accept_result_updates": accept_result_updates,
                "subject": subject,
                "message": message,
                "template": template,
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/tests/{test_id}/candidates",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return CandidateInvite.from_dict(
            data=response_data(response.json(), CandidateInviteDict)
        )

    async def get(
        self,
        *,
        test_id: str,
        candidate_id: str,
        additional_fields: str | None = None,
    ) -> TestCandidate:
        """Retrieve a single candidate.

        Args:
            test_id: The id of the test.
            candidate_id: The id of the candidate.
            additional_fields: Comma-separated extra fields.

        Returns:
            The candidate.
        """
        params: dict[str, str | int] = {}
        if additional_fields is not None:
            params["additional_fields"] = additional_fields
        response = await self._request(
            method="GET",
            url=(f"{_API_V3}/tests/{test_id}/candidates/{candidate_id}"),
            params=params if len(params) > 0 else None,
            json=None,
            files=None,
            repeatable=True,
        )
        return TestCandidate.from_dict(
            data=response_data(response.json(), TestCandidateDict)
        )

    async def update(
        self,
        *,
        test_id: str,
        candidate_id: str,
        full_name: str,
        ats_state: int,
        invite_valid_from: str,
        invite_valid_to: str,
        invite_metadata: Mapping[str, JSONValue],
        evaluator_email: str,
        test_finish_url: str,
        test_result_url: str,
        webhook_authentication: Mapping[str, JSONValue],
        accept_result_updates: bool,
        tags: builtins.list[str],
        accommodations: Mapping[str, JSONValue],
    ) -> TestCandidate:
        """Update a candidate.

        Safe to retry: the request replaces the candidate's fields.

        Args:
            test_id: The id of the test.
            candidate_id: The id of the candidate.
            full_name: New full name.
            ats_state: New ATS state.
            invite_valid_from: New invitation start time.
            invite_valid_to: New invitation end time.
            invite_metadata: New invite metadata.
            evaluator_email: New evaluator email.
            test_finish_url: New finish URL.
            test_result_url: New result URL.
            webhook_authentication: New webhook auth.
            accept_result_updates: New flag value.
            tags: New tags.
            accommodations: New accommodations.

        Returns:
            The updated candidate.
        """
        body: dict[str, JSONValue] = {
            "full_name": full_name,
            "ats_state": ats_state,
            "invite_valid_from": invite_valid_from,
            "invite_valid_to": invite_valid_to,
            "invite_metadata": invite_metadata,
            "evaluator_email": evaluator_email,
            "test_finish_url": test_finish_url,
            "test_result_url": test_result_url,
            "webhook_authentication": webhook_authentication,
            "accept_result_updates": accept_result_updates,
            "tags": list(tags),
            "accommodations": accommodations,
        }
        response = await self._request(
            method="PUT",
            url=(f"{_API_V3}/tests/{test_id}/candidates/{candidate_id}"),
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )
        return TestCandidate.from_dict(
            data=response_data(response.json(), TestCandidateDict)
        )

    async def cancel_invite(
        self,
        *,
        test_id: str,
        candidate_id: str,
    ) -> None:
        """Cancel a candidate's invitation.

        Safe to retry: the invite is gone either way.

        Args:
            test_id: The id of the test.
            candidate_id: The id of the candidate.
        """
        await self._request(
            method="DELETE",
            url=(
                f"{_API_V3}/tests/{test_id}/candidates/{candidate_id}/invite"
            ),
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )

    async def delete_report(
        self,
        *,
        test_id: str,
        candidate_id: str,
    ) -> None:
        """Delete the report for a candidate.

        Safe to retry: the report is gone either way.

        Args:
            test_id: The id of the test.
            candidate_id: The id of the candidate.
        """
        await self._request(
            method="DELETE",
            url=(
                f"{_API_V3}/tests/{test_id}/candidates/{candidate_id}/report"
            ),
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )

    async def get_report_pdf(
        self,
        *,
        test_id: str,
        candidate_id: str,
        format_: str = "url",
    ) -> dict[str, JSONValue]:
        """Retrieve the PDF report for a candidate.

        Args:
            test_id: The id of the test.
            candidate_id: The id of the candidate.
            format_: Format of the PDF (e.g. ``"url"``).

        Returns:
            The raw API response. When ``format_`` is
            ``"url"`` the response typically contains a URL
            for downloading the PDF.
        """
        response = await self._request(
            method="GET",
            url=(f"{_API_V3}/tests/{test_id}/candidates/{candidate_id}/pdf"),
            params={"format": format_},
            json=None,
            files=None,
            repeatable=True,
        )
        return object_response(value=response.json())


@beartype
class AsyncTestsNamespace(_AsyncNamespace):
    """Async namespace for test operations."""

    def __init__(
        self,
        *,
        transport: AsyncTransport,
        base_url: str,
        headers: dict[str, str],
        retries: int,
        pause: Callable[[float], Awaitable[None]] = sleep,
    ) -> None:
        """Create the namespace.

        Args:
            transport: The HTTP transport.
            base_url: The base URL for the API.
            headers: Headers to send with every request.
            retries: The number of times to retry a request
                which is safe to repeat.
            pause: The callable used to wait between attempts.
        """
        super().__init__(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.candidates: AsyncTestCandidatesNamespace = (
            AsyncTestCandidatesNamespace(
                transport=transport,
                base_url=base_url,
                headers=headers,
                retries=retries,
                pause=pause,
            )
        )

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[Test]:
        """List tests.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of tests.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/tests",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=TestDict,
        )
        items = [Test.from_dict(data=item) for item in raw_items]
        return _make_page(items, payload)

    async def create(
        self,
        *,
        name: str,
        duration: int,
        role_ids: builtins.list[str],
        experience: builtins.list[str],
        starttime: str | None = None,
        endtime: str | None = None,
        instructions: str | None = None,
        locked: bool | None = None,
        draft: bool | None = None,
        languages: builtins.list[str] | None = None,
        candidate_details: (
            builtins.list[str | Mapping[str, JSONValue]] | None
        ) = None,
        custom_acknowledge_text: str | None = None,
        cutoff_score: int | None = None,
        master_password: str | None = None,
        hide_compile_test: bool | None = None,
        tags: builtins.list[str] | None = None,
        questions: builtins.list[str] | None = None,
        mcq_incorrect_score: int | None = None,
        mcq_correct_score: int | None = None,
        shuffle_questions: bool | None = None,
        test_admins: builtins.list[str] | None = None,
        hide_template: bool | None = None,
        enable_acknowledgement: bool | None = None,
        enable_proctoring: bool | None = None,
        enable_advanced_proctoring: bool | None = None,
        enable_secure_assessment_mode: bool | None = None,
        enable_ml_plagiarism_analysis: bool | None = None,
        enable_photo_identification: bool | None = None,
        ide_config: str | None = None,
    ) -> Test:
        """Create a test.

        Not safe to retry: a lost response may still have created the
        test, so a second attempt can leave a duplicate.

        Args:
            name: The name of the test.
            duration: Test duration in minutes.
            role_ids: Role ids associated with the test.
            experience: Experience-level metadata.
            starttime: Test start time.
            endtime: Test end time.
            instructions: Test instructions.
            locked: Whether the test is locked.
            draft: Whether the test is a draft.
            languages: Allowed programming languages.
            candidate_details: Candidate detail field descriptors.
            custom_acknowledge_text: Custom acknowledge text.
            cutoff_score: The cut-off score.
            master_password: Master password for the test.
            hide_compile_test: Hide compile-test option.
            tags: Tags applied to the test.
            questions: Question ids to include.
            mcq_incorrect_score: Score for incorrect MCQ.
            mcq_correct_score: Score for correct MCQ.
            shuffle_questions: Whether to shuffle.
            test_admins: Test admin user ids.
            hide_template: Hide the template flag.
            enable_acknowledgement: Enable acknowledgement.
            enable_proctoring: Enable proctoring.
            enable_advanced_proctoring: Advanced proctoring.
            enable_secure_assessment_mode: Secure mode flag.
            enable_ml_plagiarism_analysis: ML plagiarism.
            enable_photo_identification: Photo ID flag.
            ide_config: IDE configuration.

        Returns:
            The created test.
        """
        body = _drop_none(
            {
                "name": name,
                "starttime": starttime,
                "endtime": endtime,
                "duration": duration,
                "instructions": instructions,
                "locked": locked,
                "draft": draft,
                "languages": (
                    list(languages) if languages is not None else None
                ),
                "candidate_details": (
                    list(candidate_details)
                    if candidate_details is not None
                    else None
                ),
                "custom_acknowledge_text": custom_acknowledge_text,
                "cutoff_score": cutoff_score,
                "master_password": master_password,
                "hide_compile_test": hide_compile_test,
                "tags": list(tags) if tags is not None else None,
                "role_ids": list(role_ids),
                "experience": list(experience),
                "questions": (
                    list(questions) if questions is not None else None
                ),
                "mcq_incorrect_score": mcq_incorrect_score,
                "mcq_correct_score": mcq_correct_score,
                "shuffle_questions": shuffle_questions,
                "test_admins": (
                    list(test_admins) if test_admins is not None else None
                ),
                "hide_template": hide_template,
                "enable_acknowledgement": enable_acknowledgement,
                "enable_proctoring": enable_proctoring,
                "enable_advanced_proctoring": (enable_advanced_proctoring),
                "enable_secure_assessment_mode": (
                    enable_secure_assessment_mode
                ),
                "enable_ml_plagiarism_analysis": (
                    enable_ml_plagiarism_analysis
                ),
                "enable_photo_identification": (enable_photo_identification),
                "ide_config": ide_config,
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/tests",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return Test.from_dict(data=response_data(response.json(), TestDict))

    async def get(
        self,
        *,
        test_id: str,
        additional_fields: str | None = None,
    ) -> Test:
        """Retrieve a test.

        Args:
            test_id: The id of the test.
            additional_fields: Comma-separated extra fields.

        Returns:
            The test.
        """
        params: dict[str, str | int] = {}
        if additional_fields is not None:
            params["additional_fields"] = additional_fields
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/tests/{test_id}",
            params=params if len(params) > 0 else None,
            json=None,
            files=None,
            repeatable=True,
        )
        return Test.from_dict(data=response_data(response.json(), TestDict))

    async def update(
        self,
        *,
        test_id: str,
        body: TestsUpdate,
    ) -> None:
        """Update a test.

        Safe to retry: the request replaces the test's fields.

        Args:
            test_id: The id of the test.
            body: The required update fields for a test.
        """
        await self._request(
            method="PUT",
            url=f"{_API_V3}/tests/{test_id}",
            json=body.to_dict(),
            params=None,
            files=None,
            repeatable=True,
        )

    async def delete(self, *, test_id: str) -> None:
        """Delete a test.

        Safe to retry: the test is gone either way, though a repeat may
        report that it was not found.

        Args:
            test_id: The id of the test.
        """
        await self._request(
            method="DELETE",
            url=f"{_API_V3}/tests/{test_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )

    async def archive(self, *, test_id: str) -> None:
        """Archive a test.

        Safe to retry: an archived test stays archived.

        Args:
            test_id: The id of the test.
        """
        await self._request(
            method="POST",
            url=f"{_API_V3}/tests/{test_id}/archive",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )

    async def list_inviters(
        self,
        *,
        test_id: str,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[Inviter]:
        """List inviters for a test.

        Args:
            test_id: The id of the test.
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of inviters.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/tests/{test_id}/inviters",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=InviterDict,
        )
        items: list[Inviter] = [
            Inviter.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)


@beartype
class AsyncTemplatesNamespace(_AsyncNamespace):
    """Async namespace for invite-email templates."""

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
        access: str | None = None,
    ) -> Page[Template]:
        """List invite templates.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.
            access: Access filter (``owned`` or ``shared``).

        Returns:
            A page of templates.
        """
        extra: dict[str, str | int] = {}
        if access is not None:
            extra["access"] = access
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/templates",
            params=_list_params(
                limit=limit,
                offset=offset,
                extra=extra if len(extra) > 0 else None,
            ),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=TemplateDict,
        )
        items: list[Template] = [
            Template.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)

    async def get(self, *, template_id: str) -> Template:
        """Retrieve an invite template.

        Args:
            template_id: The id of the template.

        Returns:
            The template.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/templates/{template_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return Template.from_dict(
            data=response_data(response.json(), TemplateDict)
        )


@beartype
class AsyncCandidatesNamespace(_AsyncNamespace):
    """Async namespace for global candidate operations."""

    async def search(
        self,
        *,
        query: str,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[CandidateSearchResult]:
        """Search candidates across accessible tests.

        Args:
            query: Candidate name or email search query.
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of candidate search results.
        """
        params = _list_params(
            limit=limit,
            offset=offset,
            extra={"query": query},
        )
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/candidates/search",
            params=params,
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=CandidateSearchResultDict,
        )
        items: list[CandidateSearchResult] = [
            CandidateSearchResult.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)


@beartype
class AsyncUsersNamespace(_AsyncNamespace):
    """Async namespace for user operations."""

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[User]:
        """List users.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of users.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/users",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=UserDict,
        )
        items = [User.from_dict(data=item) for item in raw_items]
        return _make_page(items, payload)

    async def search(
        self,
        *,
        search: str,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[User]:
        """Search users.

        Args:
            search: Search query.
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of users.
        """
        params = _list_params(
            limit=limit,
            offset=offset,
            extra={"search": search},
        )
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/users/search",
            params=params,
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=UserDict,
        )
        items = [User.from_dict(data=item) for item in raw_items]
        return _make_page(items, payload)

    async def create(
        self,
        *,
        email: str,
        firstname: str,
        role: str,
        teams: builtins.list[str],
        lastname: str | None = None,
        country: str | None = None,
        send_email: bool | None = None,
        phone: str | None = None,
        questions_permission: int | None = None,
        tests_permission: int | None = None,
        interviews_permission: int | None = None,
        candidates_permission: int | None = None,
        shared_questions_permission: int | None = None,
        shared_tests_permission: int | None = None,
        shared_interviews_permission: int | None = None,
        shared_candidates_permission: int | None = None,
        company_admin: bool | None = None,
        team_admin: bool | None = None,
    ) -> User:
        """Create a user.

        Not safe to retry: a lost response may still have created the
        user, so a second attempt can leave a duplicate.

        Args:
            email: Email address.
            firstname: First name.
            role: Role.
            teams: Team ids the user belongs to.
            lastname: Last name.
            country: Country.
            send_email: Send invite email flag.
            phone: Phone number.
            questions_permission: Permission level.
            tests_permission: Permission level.
            interviews_permission: Permission level.
            candidates_permission: Permission level.
            shared_questions_permission: Permission level.
            shared_tests_permission: Permission level.
            shared_interviews_permission: Permission level.
            shared_candidates_permission: Permission level.
            company_admin: Company admin flag.
            team_admin: Team admin flag.

        Returns:
            The created user.
        """
        body = _drop_none(
            {
                "email": email,
                "firstname": firstname,
                "lastname": lastname,
                "country": country,
                "role": role,
                "send_email": send_email,
                "phone": phone,
                "questions_permission": questions_permission,
                "tests_permission": tests_permission,
                "interviews_permission": interviews_permission,
                "candidates_permission": candidates_permission,
                "shared_questions_permission": (shared_questions_permission),
                "shared_tests_permission": (shared_tests_permission),
                "shared_interviews_permission": (shared_interviews_permission),
                "shared_candidates_permission": (shared_candidates_permission),
                "company_admin": company_admin,
                "team_admin": team_admin,
                "teams": [{"id": t} for t in teams],
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/users",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return User.from_dict(data=response_data(response.json(), UserDict))

    async def get(self, *, user_id: str) -> User:
        """Retrieve a user.

        Args:
            user_id: The id of the user.

        Returns:
            The user.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/users/{user_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return User.from_dict(data=response_data(response.json(), UserDict))

    async def update(
        self,
        *,
        user_id: str,
        body: UserUpdate,
    ) -> None:
        """Update a user.

        Safe to retry: the request replaces the user's fields.

        Args:
            user_id: The id of the user.
            body: The required update fields for a user.
        """
        await self._request(
            method="PUT",
            url=f"{_API_V3}/users/{user_id}",
            json=body.to_dict(),
            params=None,
            files=None,
            repeatable=True,
        )

    async def delete(self, *, user_id: str) -> None:
        """Lock (deactivate) a user.

        Safe to retry: the user is gone either way, though a repeat may
        report that it was not found.

        Args:
            user_id: The id of the user.
        """
        await self._request(
            method="DELETE",
            url=f"{_API_V3}/users/{user_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )


@beartype
class AsyncTeamMembershipsNamespace(_AsyncNamespace):
    """Async namespace for user-team membership operations."""

    async def list(
        self,
        *,
        team_id: str,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[UserTeamMembership]:
        """List memberships for a team.

        Args:
            team_id: The id of the team.
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of memberships.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/teams/{team_id}/users",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=UserTeamMembershipDict,
        )
        items: list[UserTeamMembership] = [
            UserTeamMembership.from_dict(data=item) for item in raw_items
        ]
        return _make_page(items, payload)

    async def get(
        self,
        *,
        team_id: str,
        user_id: str,
    ) -> UserTeamMembership:
        """Retrieve a single membership.

        Args:
            team_id: The id of the team.
            user_id: The id of the user.

        Returns:
            The membership.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/teams/{team_id}/users/{user_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return UserTeamMembership.from_dict(
            data=response_data(response.json(), UserTeamMembershipDict)
        )

    async def create(
        self,
        *,
        team_id: str,
        user_id: str,
        license: str | None = None,  # noqa: A002  # pylint: disable=redefined-builtin
    ) -> UserTeamMembership:
        """Add a user to a team.

        Not safe to retry: the API creates the membership rather than
        setting it, so a repeat may be rejected instead of being
        accepted as a no-op.

        Args:
            team_id: The id of the team.
            user_id: The id of the user.
            license: License kind to assign.

        Returns:
            The created membership.
        """
        params: dict[str, str | int] = {}
        if license is not None:
            params["license"] = license
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/teams/{team_id}/users/{user_id}",
            params=params if len(params) > 0 else None,
            json=None,
            files=None,
            repeatable=False,
        )
        return UserTeamMembership.from_dict(
            data=response_data(response.json(), UserTeamMembershipDict)
        )

    async def delete(
        self,
        *,
        team_id: str,
        user_id: str,
    ) -> None:
        """Remove a user from a team.

        Safe to retry: the membership is gone either way.

        Args:
            team_id: The id of the team.
            user_id: The id of the user.
        """
        await self._request(
            method="DELETE",
            url=f"{_API_V3}/teams/{team_id}/users/{user_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )


@beartype
class AsyncTeamsNamespace(_AsyncNamespace):
    """Async namespace for team operations."""

    def __init__(
        self,
        *,
        transport: AsyncTransport,
        base_url: str,
        headers: dict[str, str],
        retries: int,
        pause: Callable[[float], Awaitable[None]] = sleep,
    ) -> None:
        """Create the namespace.

        Args:
            transport: The HTTP transport.
            base_url: The base URL for the API.
            headers: Headers to send with every request.
            retries: The number of times to retry a request
                which is safe to repeat.
            pause: The callable used to wait between attempts.
        """
        super().__init__(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.memberships: AsyncTeamMembershipsNamespace = (
            AsyncTeamMembershipsNamespace(
                transport=transport,
                base_url=base_url,
                headers=headers,
                retries=retries,
                pause=pause,
            )
        )

    def iter_all(
        self,
        *,
        page_size: int = 100,
    ) -> AsyncIterator[Team]:
        """Iterate through all teams.

        Args:
            page_size: Maximum records requested per page. Must be positive.

        Returns:
            An asynchronous iterator of teams.

        Raises:
            ValueError: If page_size is not positive.
            RuntimeError: If listing repeats a page or hits a server limit.
        """

        async def _fetch(offset: int, /) -> Page[Team]:
            """Fetch a page with the original listing filters."""
            return await self.list(
                limit=page_size,
                offset=offset,
            )

        return async_iter_items(fetch=_fetch, page_size=page_size)

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Page[Team]:
        """List teams.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of teams.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/teams",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []),
            item_type=TeamDict,
        )
        items = [Team.from_dict(data=item) for item in raw_items]
        return _make_page(items, payload)

    async def create(
        self,
        *,
        name: str,
        recruiter_cap: int | None = None,
        developer_cap: int | None = None,
        invite_as: str | None = None,
        locations: builtins.list[str] | None = None,
        departments: builtins.list[str] | None = None,
    ) -> Team:
        """Create a team.

        Not safe to retry: a lost response may still have created the
        team, so a second attempt can leave a duplicate.

        Args:
            name: Team name.
            recruiter_cap: Recruiter seat cap.
            developer_cap: Developer seat cap.
            invite_as: Default role for invites.
            locations: Allowed locations.
            departments: Allowed departments.

        Returns:
            The created team.
        """
        body = _drop_none(
            {
                "name": name,
                "recruiter_cap": recruiter_cap,
                "developer_cap": developer_cap,
                "invite_as": invite_as,
                "locations": (
                    list(locations) if locations is not None else None
                ),
                "departments": (
                    list(departments) if departments is not None else None
                ),
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/teams",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return Team.from_dict(data=response_data(response.json(), TeamDict))

    async def get(self, *, team_id: str) -> Team:
        """Retrieve a team.

        Args:
            team_id: The id of the team.

        Returns:
            The team.
        """
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/teams/{team_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return Team.from_dict(data=response_data(response.json(), TeamDict))

    async def update(
        self,
        *,
        team_id: str,
        name: str,
        recruiter_cap: int,
        developer_cap: int,
        invite_as: str,
        locations: builtins.list[str],
        departments: builtins.list[str],
    ) -> None:
        """Update a team.

        Safe to retry: the request replaces the team's fields.

        Args:
            team_id: The id of the team.
            name: New team name.
            recruiter_cap: New recruiter seat cap.
            developer_cap: New developer seat cap.
            invite_as: New default invite role.
            locations: New allowed locations.
            departments: New allowed departments.
        """
        body: dict[str, JSONValue] = {
            "name": name,
            "recruiter_cap": recruiter_cap,
            "developer_cap": developer_cap,
            "invite_as": invite_as,
            "locations": list(locations),
            "departments": list(departments),
        }
        await self._request(
            method="PUT",
            url=f"{_API_V3}/teams/{team_id}",
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )

    async def delete(self, *, team_id: str) -> None:
        """Delete a team.

        Safe to retry: the team is gone either way, though a repeat may
        report that it was not found.

        Args:
            team_id: The id of the team.
        """
        await self._request(
            method="DELETE",
            url=f"{_API_V3}/teams/{team_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )


@beartype
class AsyncAuditLogsNamespace(_AsyncNamespace):
    """Async namespace for audit-log operations."""

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
        user_id: str | None = None,
        user: str | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
        created_at: str | None = None,
        sort: str | None = None,
        expand: str | None = None,
    ) -> Page[AuditLog]:
        """List audit logs within the documented offset window.

        Args:
            limit: Page size, up to 100.
            offset: Number of records to skip.
            user_id: Alias for user, sent with the documented query key.
            user: Filter to the user who made the change.
            source_type: Changed object type.
            source_id: Changed object ID; requires source_type.
            created_at: Exclusive timestamp range in from..to form.
            sort: created_at for descending or -created_at for ascending.
            expand: Set to user to expand actor details.

        Returns:
            Audit records, pagination and any offset-window metadata.
        """
        extra = self._filters(
            user=user,
            user_id=user_id,
            source_type=source_type,
            source_id=source_id,
            created_at=created_at,
            sort=sort,
            expand=expand,
        )
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/audit_log",
            params=_list_params(limit=limit, offset=offset, extra=extra),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw_items = response_items(
            value=payload.get("data", []), item_type=AuditLogDict
        )
        return _make_page(
            [AuditLog.from_dict(data=item) for item in raw_items], payload
        )

    @staticmethod
    def _filters(
        *,
        user: str | None,
        user_id: str | None,
        source_type: str | None,
        source_id: str | None,
        created_at: str | None,
        sort: str | None,
        expand: str | None,
    ) -> dict[str, str | int]:
        """Build the documented audit filters and reject ambiguous aliases."""
        if user is not None and user_id is not None and user != user_id:
            message = "user and user_id must identify the same user."
            raise ValueError(message)
        if source_id is not None and source_type is None:
            message = "source_type is required with source_id."
            raise ValueError(message)
        values = {
            "user": user if user is not None else user_id,
            "source_type": source_type,
            "source_id": source_id,
            "created_at": created_at,
            "sort": sort,
            "expand": expand,
        }
        return {
            key: value for key, value in values.items() if value is not None
        }

    async def list_cursor(
        self,
        *,
        cursor: str | None = None,
        include_total: bool | None = None,
        user: str | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
        created_at: str | None = None,
        sort: str | None = None,
        expand: str | None = None,
    ) -> AuditLogCursorPage:
        """Retrieve an audit page using the server's opaque cursor.

        Args:
            cursor: Previous next_cursor; continuation sends only this value.
            include_total: Request an exact count on the initial page.
            user: Filter to the user who made the change.
            source_type: Changed object type.
            source_id: Changed object ID; requires source_type.
            created_at: Exclusive timestamp range in from..to form.
            sort: created_at for descending or -created_at for ascending.
            expand: Set to user to expand actor details.

        Returns:
            Records, continuation token and optional exact total.
        """
        if cursor is not None:
            params: dict[str, str | int] = {"cursor": cursor}
        else:
            params = self._filters(
                user=user,
                user_id=None,
                source_type=source_type,
                source_id=source_id,
                created_at=created_at,
                sort=sort,
                expand=expand,
            )
            if include_total is not None:
                params["include_total"] = str(object=include_total).lower()
        response = await self._request(
            method="GET",
            url=f"{_API_V3}/audit_log/cursor",
            params=params,
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        items = response_items(value=payload["data"], item_type=AuditLogDict)
        return AuditLogCursorPage(
            data=[AuditLog.from_dict(data=item) for item in items],
            page_total=response_data(payload["page_total"], int),
            has_more=response_data(payload["has_more"], bool),
            next_cursor=optional_response(payload["next_cursor"], str),
            total=optional_response(payload.get("total"), int),
        )


@beartype
class AsyncATSCodePairNamespace(_AsyncNamespace):
    """Async namespace for ATS Codepair operations."""

    async def invite(
        self,
        *,
        title: str,
        requisition_id: str,
        candidate_id: str,
        candidate: Mapping[str, JSONValue] | None = None,
        send_email: bool | None = None,
        interview_metadata: Mapping[str, JSONValue] | None = None,
    ) -> Interview:
        """Invite a candidate to an ATS Codepair interview.

        Not safe to retry: each call sends another interview invite.

        Args:
            title: The interview title.
            requisition_id: The ATS requisition id.
            candidate_id: The ATS candidate id.
            candidate: Candidate information.
            send_email: Whether to send an email.
            interview_metadata: Arbitrary metadata.

        Returns:
            The created interview.
        """
        body = _drop_none(
            {
                "title": title,
                "requisition_id": requisition_id,
                "candidate_id": candidate_id,
                "candidate": candidate,
                "send_email": send_email,
                "interview_metadata": interview_metadata,
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/ats/codepair",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return Interview.from_dict(
            data=response_data(response.json(), InterviewDict)
        )


@beartype
class AsyncATSCodeScreenNamespace(_AsyncNamespace):
    """Async namespace for ATS CodeScreen operations."""

    async def invite(
        self,
        *,
        test_id: str,
        email: str,
        requisition_id: str,
        candidate_id: str,
        send_email: bool | None = None,
        test_result_url: str | None = None,
        webhook_authentication: Mapping[str, JSONValue] | None = None,
        accept_result_updates: bool | None = None,
        force: bool | None = None,
        force_reattempt_after: int | None = None,
        accommodations: Mapping[str, JSONValue] | None = None,
    ) -> CandidateInvite:
        """Invite a candidate to a CodeScreen test.

        Not safe to retry: each call sends another test invite.

        Args:
            test_id: The test id.
            email: Candidate email.
            requisition_id: ATS requisition id.
            candidate_id: ATS candidate id.
            send_email: Whether to send an email.
            test_result_url: URL for posting results.
            webhook_authentication: Webhook auth config.
            accept_result_updates: Accept-updates flag.
            force: Force inviting flag.
            force_reattempt_after: Seconds before re-attempt.
            accommodations: Accommodation settings.

        Returns:
            The invitation result, including ``test_link``.
        """
        body = _drop_none(
            {
                "test_id": test_id,
                "email": email,
                "requisition_id": requisition_id,
                "candidate_id": candidate_id,
                "send_email": send_email,
                "test_result_url": test_result_url,
                "webhook_authentication": webhook_authentication,
                "accept_result_updates": accept_result_updates,
                "force": force,
                "force_reattempt_after": force_reattempt_after,
                "accommodations": accommodations,
            },
        )
        response = await self._request(
            method="POST",
            url=f"{_API_V3}/ats/codescreen",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return CandidateInvite.from_dict(
            data=response_data(response.json(), CandidateInviteDict)
        )


@beartype
class AsyncATSNamespace(_AsyncNamespace):
    """Async namespace for ATS operations."""

    def __init__(
        self,
        *,
        transport: AsyncTransport,
        base_url: str,
        headers: dict[str, str],
        retries: int,
        pause: Callable[[float], Awaitable[None]] = sleep,
    ) -> None:
        """Create the ATS namespace.

        Args:
            transport: The HTTP transport.
            base_url: The base URL for the API.
            headers: Headers to send with every request.
            retries: The number of times to retry a request
                which is safe to repeat.
            pause: The callable used to wait between attempts.
        """
        super().__init__(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.codepair: AsyncATSCodePairNamespace = AsyncATSCodePairNamespace(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.codescreen: AsyncATSCodeScreenNamespace = (
            AsyncATSCodeScreenNamespace(
                transport=transport,
                base_url=base_url,
                headers=headers,
                retries=retries,
                pause=pause,
            )
        )


@beartype
class AsyncSCIMUsersNamespace(_AsyncNamespace):
    """Async namespace for SCIM v2 user operations."""

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> SCIMPage[SCIMUser]:
        """List SCIM users.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of SCIM users.
        """
        response = await self._request(
            method="GET",
            url="/Users",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw = response_items(
            value=payload.get("Resources", []),
            item_type=SCIMUserDict,
        )
        items = [SCIMUser.from_dict(data=item) for item in raw]
        return _make_scim_page(items, payload)

    async def create(
        self,
        *,
        body: Mapping[str, JSONValue],
    ) -> SCIMUser:
        """Create a SCIM user.

        Not safe to retry: a lost response may still have created the
        user, so a second attempt can leave a duplicate.

        Args:
            body: The SCIM user payload.

        Returns:
            The created SCIM user.
        """
        response = await self._request(
            method="POST",
            url="/Users",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return SCIMUser.from_dict(
            data=response_data(response.json(), SCIMUserDict)
        )

    async def get(self, *, scim_user_id: str) -> SCIMUser:
        """Retrieve a SCIM user.

        Args:
            scim_user_id: The id of the SCIM user.

        Returns:
            The SCIM user.
        """
        response = await self._request(
            method="GET",
            url=f"/Users/{scim_user_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return SCIMUser.from_dict(
            data=response_data(response.json(), SCIMUserDict)
        )

    async def replace(
        self,
        *,
        scim_user_id: str,
        body: Mapping[str, JSONValue],
    ) -> SCIMUser:
        """Replace a SCIM user (PUT).

        Safe to retry: the request replaces the whole user.

        Args:
            scim_user_id: The id of the SCIM user.
            body: The full SCIM user payload.

        Returns:
            The updated SCIM user.
        """
        response = await self._request(
            method="PUT",
            url=f"/Users/{scim_user_id}",
            json=body,
            params=None,
            files=None,
            repeatable=True,
        )
        return SCIMUser.from_dict(
            data=response_data(response.json(), SCIMUserDict)
        )

    async def patch(
        self,
        *,
        scim_user_id: str,
        operations: Sequence[Mapping[str, JSONValue]],
    ) -> SCIMMessage:
        """Patch a SCIM user.

        Not safe to retry: an operation such as ``add`` on a
        multi-valued attribute applies again on a second attempt.

        Args:
            scim_user_id: The id of the SCIM user.
            operations: The SCIM patch operations.

        Returns:
            The SCIM patch acknowledgement message.
        """
        body: dict[str, JSONValue] = {
            "operations": [dict(op) for op in operations],
        }
        response = await self._request(
            method="PATCH",
            url=f"/Users/{scim_user_id}",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return SCIMMessage.from_dict(
            data=response_data(response.json(), SCIMMessageDict)
        )

    async def delete(self, *, scim_user_id: str) -> None:
        """Lock a SCIM user.

        Safe to retry: the user is gone either way, though a repeat may
        report that it was not found.

        Args:
            scim_user_id: The id of the SCIM user.
        """
        await self._request(
            method="DELETE",
            url=f"/Users/{scim_user_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )


@beartype
class AsyncSCIMGroupsNamespace(_AsyncNamespace):
    """Async namespace for SCIM v2 group (team) operations."""

    async def list(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> SCIMPage[SCIMTeam]:
        """List SCIM groups.

        Args:
            limit: Number of records to fetch.
            offset: Offset of records.

        Returns:
            A page of SCIM teams.
        """
        response = await self._request(
            method="GET",
            url="/Groups",
            params=_list_params(limit=limit, offset=offset, extra=None),
            json=None,
            files=None,
            repeatable=True,
        )
        payload = object_response(value=response.json())
        raw = response_items(
            value=payload.get("Resources", []),
            item_type=SCIMTeamDict,
        )
        items = [SCIMTeam.from_dict(data=item) for item in raw]
        return _make_scim_page(items, payload)

    async def create(self, *, body: Mapping[str, JSONValue]) -> SCIMTeam:
        """Create a SCIM group.

        Not safe to retry: a lost response may still have created the
        group, so a second attempt can leave a duplicate.

        Args:
            body: The SCIM group payload.

        Returns:
            The created SCIM team.
        """
        response = await self._request(
            method="POST",
            url="/Groups",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return SCIMTeam.from_dict(
            data=response_data(response.json(), SCIMTeamDict)
        )

    async def get(self, *, scim_group_id: str) -> SCIMTeam:
        """Retrieve a SCIM group.

        Args:
            scim_group_id: The id of the SCIM group.

        Returns:
            The SCIM team.
        """
        response = await self._request(
            method="GET",
            url=f"/Groups/{scim_group_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )
        return SCIMTeam.from_dict(
            data=response_data(response.json(), SCIMTeamDict)
        )

    async def patch(
        self,
        *,
        scim_group_id: str,
        operations: Sequence[Mapping[str, JSONValue]],
    ) -> SCIMMessage:
        """Patch a SCIM group.

        Not safe to retry: an operation such as ``add`` on a
        multi-valued attribute applies again on a second attempt.

        Args:
            scim_group_id: The id of the SCIM group.
            operations: The SCIM patch operations.

        Returns:
            The SCIM patch acknowledgement message.
        """
        body: dict[str, JSONValue] = {
            "operations": [dict(op) for op in operations],
        }
        response = await self._request(
            method="PATCH",
            url=f"/Groups/{scim_group_id}",
            json=body,
            params=None,
            files=None,
            repeatable=False,
        )
        return SCIMMessage.from_dict(
            data=response_data(response.json(), SCIMMessageDict)
        )

    async def delete(self, *, scim_group_id: str) -> None:
        """Deprovision a SCIM group.

        Safe to retry: the group is gone either way, though a repeat
        may report that it was not found.

        Args:
            scim_group_id: The id of the SCIM group.
        """
        await self._request(
            method="DELETE",
            url=f"/Groups/{scim_group_id}",
            params=None,
            json=None,
            files=None,
            repeatable=True,
        )


@beartype
class AsyncSCIMNamespace(_AsyncNamespace):
    """Async namespace for SCIM v2 operations."""

    def __init__(
        self,
        *,
        transport: AsyncTransport,
        base_url: str,
        headers: dict[str, str],
        retries: int,
        pause: Callable[[float], Awaitable[None]] = sleep,
    ) -> None:
        """Create the SCIM namespace.

        Args:
            transport: The HTTP transport.
            base_url: The base URL for the API.
            headers: Headers to send with every request.
            retries: The number of times to retry a request
                which is safe to repeat.
            pause: The callable used to wait between attempts.
        """
        super().__init__(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.users: AsyncSCIMUsersNamespace = AsyncSCIMUsersNamespace(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.groups: AsyncSCIMGroupsNamespace = AsyncSCIMGroupsNamespace(
            transport=transport,
            base_url=base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )


class AsyncAPINamespace(_AsyncNamespace):
    """Execute every operation in the published HackerRank API
    contract.
    """

    system_prompt_max_chars = DEFAULT_SYSTEM_PROMPT_MAX_CHARS

    scim_base_url: str = _SCIM_BASE_URL

    async def call(
        self,
        *,
        operation: str,
        path_parameters: Mapping[str, str | int] | None = None,
        query: Mapping[str, JSONValue] | None = None,
        body: Mapping[str, JSONValue] | None = None,
        scim_api_key: str | None = None,
    ) -> APIResponse:
        """Execute a documented operation and retain its complete response.

        GET, PUT and DELETE requests are safe to retry; POST and PATCH
        requests are sent once. SCIM uses a separate provisioning token.

        Args:
            operation: A name from api_operations().
            path_parameters: Values for the operation's path placeholders.
            query: Query fields, including CSV arrays and booleans.
            body: The complete JSON request body.
            scim_api_key: Separate provisioning credential for SCIM operations.

        Returns:
            Status, headers and JSON data, including empty or pending results.

        Raises:
            ValueError: If a SCIM operation is selected without a
                non-blank ``scim_api_key``.
        """
        prepared = prepare_operation(
            operation=operation,
            path_parameters=path_parameters,
            query=query,
            body=body,
            system_prompt_max_chars=self.system_prompt_max_chars,
        )
        headers = self.headers
        base_url = self.base_url
        if prepared.operation.scim:
            if scim_api_key is None or not bool(scim_api_key.strip()):
                message = "SCIM operations require a separate scim_api_key."
                raise ValueError(message)
            base_url = self.scim_base_url
            headers = {**headers, "Authorization": f"Bearer {scim_api_key}"}
        response = await async_request_with_retries(
            request=lambda: self.transport(
                method=prepared.operation.method,
                url=base_url + prepared.path,
                headers=headers,
                params=prepared.params,
                json=body,
                files=None,
            ),
            retries=self.retries,
            pause=self._pause,
            repeatable=prepared.operation.method in {"GET", "PUT", "DELETE"},
            files=None,
        )
        return APIResponse(
            status=response.status_code,
            headers=response.headers,
            data=object_response(value=response.json())
            if bool(response.content)
            else None,
        )


@beartype
class AsyncHackerRank:
    """An async client for the HackerRank for Work API."""

    base_url: str
    scim_base_url: str

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://www.hackerrank.com",
        scim_base_url: str = _SCIM_BASE_URL,
        transport: AsyncTransport | None = None,
        retries: int = 0,
        pause: Callable[[float], Awaitable[None]] = sleep,
        system_prompt_max_chars: int = DEFAULT_SYSTEM_PROMPT_MAX_CHARS,
    ) -> None:
        """Create a new async HackerRank client.

        Args:
            api_key: The API key for authentication.
            base_url: The base URL for the v3 API.
            scim_base_url: The base URL for the SCIM v2 API. This
                is a different host from ``base_url``; the two APIs
                cannot share a base URL.
            transport: The HTTP transport. Defaults to
                ``AsyncHTTPXTransport()``.
            retries: The number of times to retry a request which
                is safe to repeat, after a transport error or a
                ``429``, ``500``, ``502``, ``503`` or ``504``
                response. Defaults to ``0``, which never retries.
                ``GET``, ``PUT`` and ``DELETE`` requests are safe
                to repeat, as are the ``POST`` endpoints which
                replace state rather than create it. Endpoints
                which create a record are never repeated, because
                a lost response does not mean that the record was
                not created. Each method's own docstring says
                whether it is safe to retry. Each retry is logged
                as a warning on the ``hackerrank`` logger.
            pause: The callable used to wait between attempts and template
                updates.
            system_prompt_max_chars: Maximum length of custom system prompts
                in characters.

        Raises:
            ValueError: If the prompt limit is less than one.
        """
        if system_prompt_max_chars < 1:
            message = "system_prompt_max_chars must be positive."
            raise ValueError(message)
        self.base_url: str = base_url.rstrip("/")
        self.scim_base_url: str = scim_base_url.rstrip("/")
        resolved_transport = (
            AsyncHTTPXTransport() if transport is None else transport
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }
        self.api: AsyncAPINamespace = AsyncAPINamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.api.system_prompt_max_chars = system_prompt_max_chars
        self.api.scim_base_url = self.scim_base_url
        self.interviews: AsyncInterviewsNamespace = AsyncInterviewsNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.interview_templates: AsyncInterviewTemplatesNamespace = (
            AsyncInterviewTemplatesNamespace(
                transport=resolved_transport,
                base_url=self.base_url,
                headers=headers,
                retries=retries,
                pause=pause,
            )
        )
        self.environments: AsyncEnvironmentsNamespace = (
            AsyncEnvironmentsNamespace(
                transport=resolved_transport,
                base_url=self.base_url,
                headers=headers,
                retries=retries,
                pause=pause,
            )
        )
        self.questions: AsyncQuestionsNamespace = AsyncQuestionsNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.questions.system_prompt_max_chars = system_prompt_max_chars
        self.tests: AsyncTestsNamespace = AsyncTestsNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.templates: AsyncTemplatesNamespace = AsyncTemplatesNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.candidates: AsyncCandidatesNamespace = AsyncCandidatesNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.users: AsyncUsersNamespace = AsyncUsersNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.teams: AsyncTeamsNamespace = AsyncTeamsNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.audit_logs: AsyncAuditLogsNamespace = AsyncAuditLogsNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.ats: AsyncATSNamespace = AsyncATSNamespace(
            transport=resolved_transport,
            base_url=self.base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self.scim: AsyncSCIMNamespace = AsyncSCIMNamespace(
            transport=resolved_transport,
            base_url=self.scim_base_url,
            headers=headers,
            retries=retries,
            pause=pause,
        )
        self._owned_transport = (
            resolved_transport
            if isinstance(
                resolved_transport,
                (AsyncHTTPXTransport, AsyncHTTPX2Transport),
            )
            else None
        )

    async def aclose(self) -> None:
        """Close the underlying transport if it supports closing."""
        if self._owned_transport is not None:
            await self._owned_transport.aclose()

    async def __aenter__(self) -> Self:
        """Enter the async context manager.

        Returns:
            This client instance.
        """
        return self

    async def __aexit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: TracebackType | None,
        /,
    ) -> None:
        """Exit the async context manager and close."""
        await self.aclose()
