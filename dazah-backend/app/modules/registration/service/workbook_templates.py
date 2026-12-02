"""Publish a complete import template without replacing an existing file."""

import asyncio
import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


def _publish_template(destination: Path, content: bytes) -> None:
    if destination.exists():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent, prefix=".registration-template-", delete=False,
        ) as stream:
            staged = Path(stream.name)
            stream.write(content)
        try:
            os.link(staged, destination)
        except FileExistsError:
            return
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


async def publish_import_template(
    destination: Path, content: bytes, *, workbook_key: str,
) -> None:
    """Keep the committed import usable when template publication fails."""
    try:
        await asyncio.to_thread(_publish_template, destination, content)
    except OSError as exc:
        logger.warning(
            "Registration import committed without template: workbook=%s error=%s",
            workbook_key, type(exc).__name__,
        )
