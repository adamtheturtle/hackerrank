"""Build project archives from prepared directories."""

from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from beartype import beartype


@dataclass(frozen=True, slots=True, kw_only=True)
class _ArchiveEntry:
    """A file and its location inside the archive."""

    path: Path
    relative: Path


@beartype
def _directory_files(
    *, directory: Path, prefix: Path
) -> Iterator[_ArchiveEntry]:
    """Yield sorted file paths, rejecting symbolic links."""
    for path in sorted(directory.iterdir()):
        relative = prefix / path.name
        if path.is_symlink():
            msg = f"Directory uploads do not support symbolic links: {path}"
            raise ValueError(msg)
        if path.is_dir():
            yield from _directory_files(directory=path, prefix=relative)
        else:
            yield _ArchiveEntry(path=path, relative=relative)


@beartype
def project_archive(*, directory: Path) -> bytes:
    """Package every file as a ZIP without creating a temporary
    archive.
    """
    if not directory.is_dir():
        msg = f"Not a directory: {directory}"
        raise NotADirectoryError(msg)
    with BytesIO() as buffer:
        with ZipFile(
            file=buffer, mode="w", compression=ZIP_DEFLATED
        ) as archive:
            for entry in _directory_files(directory=directory, prefix=Path()):
                archive.write(
                    filename=entry.path, arcname=entry.relative.as_posix()
                )
        return buffer.getvalue()
