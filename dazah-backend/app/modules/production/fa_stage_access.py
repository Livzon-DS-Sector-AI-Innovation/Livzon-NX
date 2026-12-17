"""L-苯丙氨酸 uses the existing 103 fermentation and 203 extraction grants."""

from typing import Literal

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ForbiddenException
from app.platform.identity.data_scope import current_page_actor
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService

FA_FERMENTATION_PAGE = "production:batches:workshop-103:ws103-phenylalanine"
FA_EXTRACTION_PAGE = "production:batches:workshop-203"
FA_PRODUCT_NAME = "L-苯丙氨酸"


async def fa_stage_access(
    db: AsyncSession,
    actor: User,
    permission: Literal["query", "operate"] = "query",
) -> tuple[bool, bool]:
    if actor.role == "admin":
        return True, True
    grants = await PagePermissionService().effective_grants(db, user=actor)
    pages = {grant.page_key for grant in grants if permission in grant.permissions}
    return FA_FERMENTATION_PAGE in pages, FA_EXTRACTION_PAGE in pages


async def require_fa_cross_stage_access(db: AsyncSession = Depends(get_db)) -> None:
    # The route's existing 203 grant also controls the specific operation.
    actor = current_page_actor.get()
    if actor is None or not all(await fa_stage_access(db, actor)):
        raise ForbiddenException("全流程数据需要 L-苯丙氨酸发酵和提炼权限")


async def require_fa_cross_stage_operation(db: AsyncSession = Depends(get_db)) -> None:
    actor = current_page_actor.get()
    if actor is None or not all(await fa_stage_access(db, actor, "operate")):
        raise ForbiddenException("全流程同步需要 L-苯丙氨酸发酵和提炼操作权限")
