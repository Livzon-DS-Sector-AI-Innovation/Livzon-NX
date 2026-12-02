"""Storage and checked file handoffs for registration documents."""

import logging
import os
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from os import stat_result
from pathlib import Path
from stat import S_ISREG
from typing import BinaryIO

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.modules.registration.service.export_files import (
    cleanup_export_directory,
    render_temporary_export,
    temporary_export_path,
)

logger = logging.getLogger(__name__)
_GENERATED_FILE_UNAVAILABLE = "生成文件暂不可用，请稍后重试"


def _file_change_marker_ns(metadata: stat_result) -> int:
    # On Windows, pathname stat and fstat can report different ctime values.
    if sys.platform == "win32":
        return metadata.st_birthtime_ns
    return metadata.st_ctime_ns


@dataclass(frozen=True, slots=True)
class DocumentFileSnapshot:
    path: Path
    modified_ns: int
    changed_ns: int
    size_bytes: int
    device_id: int
    file_id: int

    @classmethod
    def from_metadata(cls, path: Path, metadata: stat_result) -> "DocumentFileSnapshot":
        return cls(
            path=path,
            modified_ns=metadata.st_mtime_ns,
            changed_ns=_file_change_marker_ns(metadata),
            size_bytes=metadata.st_size,
            device_id=metadata.st_dev,
            file_id=metadata.st_ino,
        )

    def matches_metadata(self, metadata: stat_result) -> bool:
        return S_ISREG(metadata.st_mode) and self == self.from_metadata(
            self.path, metadata,
        )


class DocumentFileReadError(Exception):
    """The checked document file could not be read at its original version."""


@dataclass(frozen=True, slots=True)
class DocumentFileCopy:
    metadata: stat_result
    content_sha256: str


@dataclass(frozen=True, slots=True)
class DocumentDownload:
    file_path: Path
    filename: str
    source_copy: DocumentFileCopy

    def dispose(self) -> None:
        cleanup_export_directory(self.file_path.parent)


def _source_read_error(error: OSError) -> DocumentFileReadError:
    logger.warning("Registration document read failed: %s", type(error).__name__)
    return DocumentFileReadError("Could not read the registration document file")


def _verify_file(snapshot: DocumentFileSnapshot, source: BinaryIO) -> stat_result:
    try:
        metadata = os.fstat(source.fileno())
    except OSError as exc:
        raise _source_read_error(exc) from exc
    if not snapshot.matches_metadata(metadata):
        logger.warning("Registration document file changed after selection")
        raise DocumentFileReadError("The registration document file changed")
    return metadata


def _open_document_descriptor(path: str, flags: int) -> int:
    # A pathname replaced by a FIFO must not block before the regular-file check.
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))


def copy_document_file(
    snapshot: DocumentFileSnapshot, destination: Path,
) -> DocumentFileCopy:
    """Copy the checked file and describe the exact bytes and their source."""
    try:
        source = open(snapshot.path, "rb", opener=_open_document_descriptor)
    except OSError as exc:
        raise _source_read_error(exc) from exc

    with source:
        _verify_file(snapshot, source)
        remaining = snapshot.size_bytes
        digest = sha256()
        with destination.open("wb") as output:
            while remaining:
                try:
                    chunk = source.read(min(remaining, 64 * 1024))
                except OSError as exc:
                    raise _source_read_error(exc) from exc
                if not chunk:
                    break
                output.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
        metadata = _verify_file(snapshot, source)
        if remaining:
            logger.warning("Registration document read ended unexpectedly")
            raise DocumentFileReadError("Incomplete registration document file")
        return DocumentFileCopy(metadata, digest.hexdigest())


def stage_document_download(
    snapshot: DocumentFileSnapshot,
    filename: str,
    *,
    parent: Path | None = None,
    resolve_filename: Callable[[Path, str], str] | None = None,
) -> DocumentDownload:
    with temporary_export_path(
        "registration-document-download-", "document", parent=parent,
    ) as file_path:
        source_copy = copy_document_file(snapshot, file_path)
        if resolve_filename is not None:
            filename = resolve_filename(file_path, filename)
    return DocumentDownload(file_path, filename, source_copy)


def _prepare_stored_document_download(
    storage: Path, file_key: str, filename: str, missing_resource: str,
    resolve_filename: Callable[[Path, str], str] | None,
) -> DocumentDownload:
    if (
        not file_key
        or file_key in {".", ".."}
        or any(char in file_key for char in "/\\:")
    ):
        raise NotFoundException(missing_resource)
    try:
        file_path = storage.resolve(strict=True) / file_key
        metadata = file_path.lstat()
    except (FileNotFoundError, NotADirectoryError, RuntimeError, ValueError) as exc:
        raise NotFoundException(missing_resource) from exc
    except OSError as exc:
        logger.warning("Stored document metadata read failed: %s", type(exc).__name__)
        raise AppException(
            status_code=503, message=_GENERATED_FILE_UNAVAILABLE,
        ) from exc
    if not S_ISREG(metadata.st_mode):
        raise NotFoundException(missing_resource)
    snapshot = DocumentFileSnapshot.from_metadata(file_path, metadata)
    try:
        return stage_document_download(
            snapshot, filename, resolve_filename=resolve_filename,
        )
    except DocumentFileReadError as exc:
        raise AppException(
            status_code=503, message=_GENERATED_FILE_UNAVAILABLE,
        ) from exc


async def download_stored_document(
    storage: Path, file_key: str, filename: str, *, missing_resource: str,
    resolve_filename: Callable[[Path, str], str] | None = None,
) -> DocumentDownload:
    return await render_temporary_export(
        partial(
            _prepare_stored_document_download, storage, file_key, filename,
            missing_resource, resolve_filename,
        ),
        DocumentDownload.dispose,
    )


def _remove_unpublished_files(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning(
                "Could not remove registration document file %s: %s",
                path.name,
                type(exc).__name__,
            )


@asynccontextmanager
async def store_document_files(
    session: AsyncSession,
) -> AsyncIterator[Callable[[Path, bytes], None]]:
    """Keep files owned by the transaction while callers write them incrementally."""
    created_paths: list[Path] = []

    def write_file(path: Path, content: bytes) -> None:
        with path.open("xb") as stream:
            created_paths.append(path)
            stream.write(content)

    try:
        yield write_file
    except BaseException:
        _remove_unpublished_files(created_paths)
        raise

    try:
        await session.commit()
    except IntegrityError:
        _remove_unpublished_files(created_paths)
        raise
    except BaseException as exc:
        # A lost commit acknowledgement can leave a row that needs these files.
        logger.warning(
            "Registration document commit outcome unknown for %s: %s",
            [path.name for path in created_paths],
            type(exc).__name__,
        )
        raise
