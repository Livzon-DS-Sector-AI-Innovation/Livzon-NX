"""Initialize registration workbooks at their database transaction boundary."""

import asyncio
from collections.abc import Callable
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession


class WorkbookSeedRepository[Record](Protocol):
    async def serialize_write(self) -> None: ...

    async def has_stored_records(self) -> bool: ...

    async def create_records(self, records: list[Record], /) -> None: ...


async def prepare_workbook_write[Record](
    repository: WorkbookSeedRepository[Record],
    load_seed_records: Callable[[], list[Record]],
) -> None:
    await repository.serialize_write()
    if not await repository.has_stored_records():
        records = await asyncio.to_thread(load_seed_records)
        if records:
            await repository.create_records(records)


async def ensure_workbook_seeded[Record](
    session: AsyncSession,
    repository: WorkbookSeedRepository[Record],
    load_seed_records: Callable[[], list[Record]],
) -> None:
    if not await repository.has_stored_records():
        await prepare_workbook_write(repository, load_seed_records)
        await session.commit()
