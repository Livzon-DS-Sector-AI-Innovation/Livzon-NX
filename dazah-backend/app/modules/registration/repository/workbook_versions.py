"""Version persistence for registration's project and declaration workbooks."""

from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration.models import (
    RegistrationDeclarationProgressWorkbookVersion,
    RegistrationProjectLedgerVersion,
)
from app.modules.registration.page_scope import WorkbookFamily, visible_sheet_keys

type WorkbookVersion = (
    RegistrationProjectLedgerVersion | RegistrationDeclarationProgressWorkbookVersion
)


async def lock_workbook_writes(session: AsyncSession, family: WorkbookFamily) -> None:
    key = func.hashtextextended(f"registration.{family}", 0)
    await session.execute(select(func.pg_advisory_xact_lock(key)))


class WorkbookVersionRepository[Version: WorkbookVersion]:
    def __init__(
        self, session: AsyncSession, model: type[Version], family: WorkbookFamily
    ) -> None:
        self.session = session
        self.model = model
        self.family = family

    async def serialize_write(self) -> None:
        await lock_workbook_writes(self.session, self.family)

    async def has_stored_records(self) -> bool:
        # Archived rows distinguish an intentionally empty workbook from a new one.
        return bool(
            await self.session.scalar(select(exists().select_from(self.model)))
        )

    async def _active_scope(self) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
        sheet_keys = await visible_sheet_keys(self.session, self.family)
        return (
            self.model.is_deleted.is_(False),
            self.model.sheet_key.in_(sheet_keys),
        )

    async def list_versions(self, *, sheet_key: str | None = None) -> list[Version]:
        model = self.model
        statement = select(model).where(*await self._active_scope())
        if sheet_key:
            statement = statement.where(model.sheet_key == sheet_key)
        rows = await self.session.scalars(
            statement.order_by(
                model.sheet_key,
                model.source_sequence,
                model.version_number,
                model.created_at,
            )
        )
        return list(rows)

    async def list_versions_by_group(self, record_group_id: UUID) -> list[Version]:
        model = self.model
        rows = await self.session.scalars(
            select(model)
            .where(
                *await self._active_scope(), model.record_group_id == record_group_id
            )
            .order_by(model.version_number, model.created_at)
        )
        return list(rows)

    async def get_latest_version_by_group(
        self, record_group_id: UUID
    ) -> Version | None:
        model = self.model
        rows = await self.session.scalars(
            select(model)
            .where(
                *await self._active_scope(), model.record_group_id == record_group_id
            )
            .order_by(model.version_number.desc(), model.created_at.desc())
            .limit(1)
        )
        return rows.one_or_none()

    async def get_max_source_sequence(self, sheet_key: str) -> int:
        model = self.model
        highest = await self.session.scalar(
            select(func.max(model.source_sequence)).where(
                *await self._active_scope(), model.sheet_key == sheet_key
            )
        )
        return int(highest or 0)

    async def get_next_version_number(self, record_group_id: UUID) -> int:
        model = self.model
        highest = await self.session.scalar(
            select(func.max(model.version_number)).where(
                *await self._active_scope(), model.record_group_id == record_group_id
            )
        )
        return int(highest or 0) + 1

    async def create_version(self, version: Version) -> Version:
        self.session.add(version)
        await self.session.flush()
        return version

    async def create_records(self, versions: list[Version]) -> None:
        if versions:
            self.session.add_all(versions)
            await self.session.flush()

    async def replace_all_versions(self, versions: list[Version]) -> None:
        await self.session.execute(
            update(self.model)
            .where(*await self._active_scope())
            .values(is_deleted=True)
            .execution_options(synchronize_session=False)
        )
        await self.create_records(versions)

    async def soft_delete_group(self, record_group_id: UUID) -> int:
        versions = await self.list_versions_by_group(record_group_id)
        deleted_count = 0
        for version in versions:
            if not version.is_deleted:
                version.is_deleted = True
                deleted_count += 1
        await self.session.flush()
        return deleted_count

    @staticmethod
    def generate_group_id() -> UUID:
        return uuid4()
