"""Ownership of temporary registration downloads."""

import asyncio
import logging
import shutil
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from openpyxl import Workbook

logger = logging.getLogger(__name__)


def cleanup_export_directory(directory: Path) -> None:
    try:
        shutil.rmtree(directory)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning(
            "Registration export cleanup failed: %s", type(exc).__name__
        )


@contextmanager
def temporary_export_path(
    prefix: str, filename: str, *, parent: Path | None = None,
) -> Iterator[Path]:
    """Hand off the output only when creating it completes successfully."""
    directory = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    try:
        yield directory / filename
    except BaseException:
        cleanup_export_directory(directory)
        raise


async def save_export_workbook(workbook: Workbook, path: Path) -> None:
    """Keep the directory and workbook open until the writer has stopped."""
    save = asyncio.create_task(asyncio.to_thread(workbook.save, path))
    try:
        await asyncio.shield(save)
    except asyncio.CancelledError:
        try:
            await save
        except Exception as exc:
            logger.warning("Cancelled workbook export failed: %s", type(exc).__name__)
        raise


async def render_temporary_export[T](
    render: Callable[[], T], cleanup: Callable[[T], None],
) -> T:
    """Dispose a rendered result if the request stops waiting for it."""
    task = asyncio.create_task(asyncio.to_thread(render))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        def dispose(finished: asyncio.Task[T]) -> None:
            if finished.cancelled():
                return
            try:
                result = finished.result()
            except Exception as exc:
                logger.warning(
                    "Cancelled document export failed: %s", type(exc).__name__
                )
            else:
                cleanup(result)

        task.add_done_callback(dispose)
        raise
