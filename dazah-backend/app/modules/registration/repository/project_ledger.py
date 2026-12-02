"""Project ledger repository configuration."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration.models import RegistrationProjectLedgerVersion
from app.modules.registration.repository.workbook_versions import (
    WorkbookVersionRepository,
)


class RegistrationProjectLedgerRepository(
    WorkbookVersionRepository[RegistrationProjectLedgerVersion]
):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, RegistrationProjectLedgerVersion, "project-ledger")
