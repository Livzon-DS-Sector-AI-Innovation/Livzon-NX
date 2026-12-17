"""Product and process constraints for existing production page grants."""

from collections.abc import Sequence
from typing import Literal

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import ForbiddenException
from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.platform.identity.data_scope import current_page_actor
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut

Permission = Literal["query", "operate"]
OVERVIEW = "production:overview"
WORKSHOP_1012 = "production:batches:workshop-101-2"
WORKSHOP_1021 = "production:batches:workshop-102-1"
WORKSHOP_STATINS = "production:batches:workshop-103:ws103-lovastatin"
MC_EXTRACTION = "production:batches:workshop-201-2"
DR_EXTRACTION = "production:batches:workshop-201-3"

FERMENTATION_PAGES = {
    WORKSHOP_1012: ("MC", "LN", "LV", "MV"),
    WORKSHOP_1021: ("DR",),
    FA_FERMENTATION_PAGE: ("FA",),
    WORKSHOP_STATINS: ("LV", "MV"),
}
EXTRACTION_PAGES = {"MC": MC_EXTRACTION, "DR": DR_EXTRACTION, "FA": FA_EXTRACTION_PAGE}


def overview_product_stages(
    grants: Sequence[EffectivePageGrantOut],
    product: str,
    permission: Permission = "query",
) -> tuple[bool, bool]:
    overview = next((item for item in grants if item.page_key == OVERVIEW), None)
    if overview is None or permission not in overview.permissions:
        return False, False
    # The effective grant still uses the normal merge. Match the source grant
    # here so its stage cannot be paired with a product from another role.
    sources = overview.role_sources if overview.source == "role" else [overview]
    scopes = {
        item.data_scope.scope_type
        for item in sources
        if permission in item.permissions
        and (item.visible_sections is None or product in item.visible_sections)
    }
    fermentation = product != "FL" and bool(scopes & {"all", "production_fermentation"})
    extraction = bool(scopes & {"all", "production_extraction"})
    if product == "FA":
        pages = {item.page_key for item in grants if permission in item.permissions}
        return (
            fermentation and FA_FERMENTATION_PAGE in pages,
            extraction and FA_EXTRACTION_PAGE in pages,
        )
    return fermentation, extraction


def workshop_fermentation_allowed(
    grants: Sequence[EffectivePageGrantOut],
    page: str,
    product: str,
    permission: Permission = "query",
) -> bool:
    return (
        product in FERMENTATION_PAGES.get(page, ())
        and any(
            item.page_key == page and permission in item.permissions for item in grants
        )
        and (
            page not in {WORKSHOP_1012, WORKSHOP_STATINS}
            or overview_product_stages(grants, product, permission)[0]
        )
    )


def production_product_stages(
    grants: Sequence[EffectivePageGrantOut],
    product: str,
    permission: Permission = "query",
) -> tuple[bool, bool]:
    fermentation, extraction = overview_product_stages(grants, product, permission)
    return (
        fermentation
        or any(
            workshop_fermentation_allowed(grants, key, product, permission)
            for key in FERMENTATION_PAGES
        ),
        extraction
        or any(
            item.page_key == EXTRACTION_PAGES.get(product)
            and permission in item.permissions
            for item in grants
        ),
    )


def can_use_product_photo(
    grants: Sequence[EffectivePageGrantOut],
    product: str,
    permission: Permission,
) -> bool:
    if product == "FL":
        return True
    return production_product_stages(grants, product, permission)[0]


async def allowed_fermentation_product_names(
    db: AsyncSession,
    actor: User,
    page: str,
    permission: Permission,
) -> frozenset[str] | None:
    if actor.role == "admin":
        return None
    grants = await PagePermissionService().effective_grants(db, user=actor)
    if page == OVERVIEW:
        return frozenset(
            name
            for code, name in PRODUCT_NAMES.items()
            if overview_product_stages(grants, code, permission)[0]
        )
    return frozenset(
        PRODUCT_NAMES[code]
        for code in FERMENTATION_PAGES.get(page, ())
        if workshop_fermentation_allowed(grants, page, code, permission)
    )


async def _require_cross_stage(
    db: AsyncSession, product: str, fermentation_page: str
) -> None:
    actor = current_page_actor.get()
    if actor is not None:
        if actor.role == "admin":
            return
        grants = await PagePermissionService().effective_grants(db, user=actor)
        if workshop_fermentation_allowed(grants, fermentation_page, product):
            return  # The route binding checks the matching extraction page.
    raise ForbiddenException("全流程追溯需要该产品发酵和提炼权限")


async def require_mc_cross_stage(db: AsyncSession = Depends(get_db)) -> None:
    await _require_cross_stage(db, "MC", WORKSHOP_1012)


async def require_dr_cross_stage(db: AsyncSession = Depends(get_db)) -> None:
    await _require_cross_stage(db, "DR", WORKSHOP_1021)
