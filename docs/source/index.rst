|project|
=========

Installation
------------

.. code-block:: console

   $ pip install hackerrank

This is tested on Python |minimum-python-version|\+.

Usage
-----

Generate an API token from the `HackerRank for Work tokens page`_ and pass it to :class:`hackerrank.client.HackerRank`:

.. code-block:: python

   """Example usage."""

   import sys

   from hackerrank.client import HackerRank

   client = HackerRank(api_key="your-api-key")
   for test in client.tests.list().data:
       _ = sys.stdout.write(test.name)
   interview = client.interviews.create(title="My Interview")
   _ = sys.stdout.write(interview.url)

Updating existing questions
---------------------------

Use ``questions.update_metadata()`` for partial changes such as a new name or interviewer notes.
Pass ``expected_status="active"`` and, when known, ``expected_type`` to check the target during the metadata read.
If you also intend to replace a ZIP, check the question before uploading so an unexpected status or type stops both writes.

Finding an archived question
----------------------------

When a known question ID returns HTTP 404 from ``questions.get()``, look for that ID in ``questions.iter_all(status="archived")``.
An archived question can appear in the listing even when lookup by ID returns HTTP 404.
Restore archived questions in HackerRank before resuming publication.
For IDs absent from that list, confirm that the ID and credentials belong to the same account.

To check the archive behavior in a sandbox, retrieve a disposable question by ID before archiving it.
Follow the `HackerRank archive instructions`_ in the same account, then retry ``questions.get()`` and check for the same ID in the archived listing.
Record the lookup result and whether the listing contains the ID.

Selecting a fullstack environment
---------------------------------

Use ``environments.get_by_name()`` to resolve the environment in your account, then pass its ID as ``environment_id`` to ``questions.create()``.
HackerRank can accept ``questions.update()`` while retaining the original environment.
After the update, retrieve the question with ``questions.get()`` and compare its ``environment_id`` with the requested ID.
If the original environment is still set, create a replacement question with the intended environment.

To check this behavior in a sandbox, create a disposable fullstack question with an initial environment and the project configuration.
Read back its ``environment_id``, request a different environment with ``questions.update()``, then read the same question again.
Record the original, requested, and final IDs.

.. _HackerRank archive instructions: https://support.hackerrank.com/articles/2040951869-archive-a-question

Project directory uploads
-------------------------

Use ``client.questions.upload_project_directory(question_id=..., directory=Path(...))`` to upload a prepared directory for a fullstack question.
The client includes every file, including hidden files, with its relative path and original bytes.
It builds a ZIP in memory and delegates to ``upload_project_zip``, preserving the API response and retry behavior.
The client builds the archive in memory.
After a read timeout, both upload methods check the stored archive before retrying.
Matching file names and contents prove success even if HackerRank repackaged the ZIP.
Unverified uploads retain the original timeout and configured retry policy.
Archive downloads omit the API authorization header.
Built-in transports accept ``project_upload_timeout`` to tune uploads independently of ordinary requests and verification reads.
Omitting it preserves the normal transport timeout.
The asynchronous method uses a worker thread to read and compress files.
Missing directories and regular files raise :class:`NotADirectoryError`.
Symbolic links within the directory raise :class:`ValueError`.
An empty directory produces an empty ZIP.

Filtering and transformations belong in the caller.
Use :func:`shutil.copytree` with an ``ignore`` callback and :class:`tempfile.TemporaryDirectory` to prepare and clean up a staging directory.
Already-prepared directories can be uploaded directly without copying.

.. code-block:: python

   """Filter a directory, then upload the staged files."""

   from pathlib import Path
   from shutil import copytree, ignore_patterns
   from tempfile import TemporaryDirectory

   from hackerrank.client import HackerRank

   with TemporaryDirectory() as temporary:
       source = Path(temporary) / "source"
       source.mkdir()
       _ = (source / "main.py").write_text(
           data="print('Hello')\n", encoding="utf-8"
       )
       directory = Path(
           copytree(
               src=source,
               dst=Path(temporary) / "upload",
               ignore=ignore_patterns("node_modules", "__pycache__", "*.pyc"),
           )
       )
       with HackerRank(api_key="your-api-key") as client:
           _response = client.questions.upload_project_directory(
               question_id="q1", directory=directory
           )

HTTPX2 transports
-----------------

HTTPX remains the default client family.
To opt in to HTTPX2, construct the HTTPX2 transport explicitly and pass it to the client.
The standard ``hackerrank`` installation includes both client families.

.. code-block:: python

   """Configure HackerRank to use HTTPX2."""

   import httpx2

   from hackerrank.client import HackerRank
   from hackerrank.transports import HTTPX2Transport

   transport = HTTPX2Transport(timeout=httpx2.Timeout(timeout=10))
   with HackerRank(api_key="your-api-key", transport=transport) as client:
       tests = client.tests.list()

Use ``AsyncHTTPX2Transport`` with ``AsyncHackerRank`` for asynchronous calls.
The ``timeout`` argument accepts an HTTPX2 timeout object or a number of seconds.
Existing HTTPX configurations continue to work.
Pass HTTPX2 timeout objects to HTTPX2 transports.
Migrating to HTTPX2 only requires selecting the new transport.
HackerRank client methods and returned models are unchanged.

See the :doc:`api-reference` for full usage details.

.. _HackerRank for Work tokens page: https://www.hackerrank.com/work/settings/token

Reference
---------

.. toctree::
   :maxdepth: 3

   api-reference
   openapi-spec
   contributing
   release-process
   unreleased
   changelog

Question answer representations
-------------------------------

``Question.answer`` preserves the API's answer representation: a string, an integer, a list of integers, or ``None`` for an absent or null answer.
``QuestionAnswer`` describes the three non-null forms accepted by typed question creation and updates.
Strings are neither parsed as numbers nor split into characters.
An omitted or ``None`` answer on creation remains omitted from the request.

Inventory pagination
--------------------

``client.questions.iter_all()``, ``client.interview_templates.iter_all()``, and ``client.teams.iter_all()`` read all reachable inventory records.
Use the existing listing filters, such as ``status="active"`` for questions or ``filter="owned"`` for templates.
The positive ``page_size`` argument defaults to 100.
Async clients return asynchronous iterators for ``async for``.

Requests are lazy and use the client's normal retry policy.
Filter lists are copied when the iterator is created.
Each request advances by the number of records actually returned, so short pages do not discard later results.
Missing totals are handled by continuing until an empty page.
Next-page URLs from responses are not followed.

The client raises ``hackerrank.exceptions.PaginationError`` if the API repeats a page or exhausts the range of valid offsets.
Narrow the filters if the result set exceeds the number of items the API allows you to page through.

Selected question metadata updates
----------------------------------

Use ``questions.update_metadata(question_id=..., changes=QuestionChanges(...))`` to replace selected fields without rebuilding the required update payload.
``QuestionChanges`` is available from ``hackerrank.types`` on both clients.
The helper reads the current question, preserves its identifier and type, and sends required metadata with the selected changes.
Other optional fields are omitted so project settings and existing assistant prompts remain untouched.

``None`` preserves a field; empty strings, empty lists, and zero are explicit changes.
If the resulting metadata lacks a problem statement or recommended duration, the helper raises ``ValueError`` before writing.
Custom system prompts use the same type and length validation as ordinary question updates.
Every call sends the merged metadata, even if unchanged.
The read and write are separate API requests.
Concurrent edits are not locked.
The existing ``update_internal_notes`` helper now calls ``update_metadata``.
