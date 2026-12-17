from datetime import date
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production.api import router
from app.modules.production.models import ProductionPlan
from app.modules.production.production_stage_access import (
    OVERVIEW,
    WORKSHOP_1012,
    WORKSHOP_STATINS,
    can_use_product_photo,
    overview_product_stages,
    workshop_fermentation_allowed,
)
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import (
    EffectivePageGrantOut,
    PageDataScopeInput,
    PagePermissionRoleSourceOut,
)
from tests.modules.production.test_page_permission_acceptance import acceptance_app


def _page(key: str, *, source: str = "user", **kwargs) -> EffectivePageGrantOut:
    return EffectivePageGrantOut(
        page_key=key,
        module_code="production",
        source=source,
        permissions=["access", "query", "operate"],
        data_scope=PageDataScopeInput(scope_type="all"),
        **kwargs,
    )


def _role(
    product: str, stage: str, operate: bool = False
) -> PagePermissionRoleSourceOut:
    return PagePermissionRoleSourceOut(
        role_id=uuid4(),
        role_name=f"{product} {stage}",
        visible_sections=[product],
        permissions=["access", "query", "operate"] if operate else ["access", "query"],
        data_scope=PageDataScopeInput(scope_type=f"production_{stage}"),
    )


def test_overview_product_and_stage_are_matched_before_reading_or_writing() -> None:
    overview = _page(
        OVERVIEW,
        source="role",
        visible_sections=["MC", "DR", "MV"],
        role_sources=[
            _role("MC", "fermentation", operate=True),
            _role("DR", "extraction", operate=True),
            _role("MV", "fermentation"),
        ],
    )
    grants = [overview, _page(WORKSHOP_1012), _page(WORKSHOP_STATINS)]
    assert overview_product_stages(grants, "MC") == (True, False)
    assert overview_product_stages(grants, "DR") == (False, True)
    assert overview_product_stages(grants, "MV", "operate") == (False, False)
    assert workshop_fermentation_allowed(grants, WORKSHOP_1012, "MC")
    assert not workshop_fermentation_allowed(grants, WORKSHOP_1012, "LN")
    assert workshop_fermentation_allowed(grants, WORKSHOP_STATINS, "MV")
    assert not workshop_fermentation_allowed(grants, WORKSHOP_STATINS, "LV")
    assert can_use_product_photo(grants, "MC", "operate")
    assert not can_use_product_photo(grants, "DR", "query")


def test_user_override_replaces_role_source_for_product_scope() -> None:
    overview = _page(
        OVERVIEW,
        visible_sections=["TY"],
        role_sources=[_role("MC", "fermentation")],
    )
    assert overview_product_stages([overview], "TY") == (True, True)
    assert overview_product_stages([overview], "MC") == (False, False)


async def test_overview_plan_rows_follow_the_individual_role_stages(
    monkeypatch: MonkeyPatch,
    db_session: AsyncSession,
) -> None:
    app, _ = acceptance_app(
        router, monkeypatch, OVERVIEW, visible_sections=["MC", "DR"]
    )
    app.dependency_overrides[get_db] = lambda: db_session
    grants = PagePermissionService.effective_grants
    grants.return_value = [
        _page(
            OVERVIEW,
            source="role",
            visible_sections=["MC", "DR"],
            role_sources=[_role("MC", "fermentation"), _role("DR", "extraction")],
        )
    ]
    planning_month = date(2088, 3, 1)
    db_session.add_all(
        [
            ProductionPlan(
                product_name="霉酚酸",
                workshop="101-2发酵车间",
                plan_date=planning_month,
                planned_yield=11,
            ),
            ProductionPlan(
                product_name="霉酚酸",
                workshop="201-2车间",
                plan_date=planning_month,
                planned_yield=22,
            ),
            ProductionPlan(
                product_name="多拉菌素",
                workshop="102-1发酵车间",
                plan_date=planning_month,
                planned_yield=33,
            ),
            ProductionPlan(
                product_name="多拉菌素",
                workshop="201-3车间",
                plan_date=planning_month,
                planned_yield=44,
            ),
        ]
    )
    await db_session.flush()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": OVERVIEW},
    ) as client:
        for name, quantity in [("霉酚酸", 11), ("多拉菌素", 44)]:
            result = await client.get(
                "/api/v1/production/plans",
                params={
                    "product_name": name,
                    "month": "2088-03",
                },
            )
            assert result.status_code == 200
            assert result.json()["meta"]["total"] == 1
            assert result.json()["data"][0]["planned_yield"] == quantity
