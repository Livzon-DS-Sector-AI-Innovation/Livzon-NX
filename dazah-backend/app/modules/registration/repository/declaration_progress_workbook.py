"""Declaration progress workbook repository configuration."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration.models import (
    RegistrationDeclarationProgressWorkbookVersion,
)
from app.modules.registration.repository.workbook_versions import (
    WorkbookVersionRepository,
)


class RegistrationDeclarationProgressWorkbookRepository(
    WorkbookVersionRepository[RegistrationDeclarationProgressWorkbookVersion]
):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(
            session,
            RegistrationDeclarationProgressWorkbookVersion,
            "declaration-progress",
        )
