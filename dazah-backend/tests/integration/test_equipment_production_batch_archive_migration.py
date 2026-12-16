"""Exercise downtime and archive through the application routes in the test DB."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.equipment.api import downtime
from app.modules.equipment.models.equipment import Equipment, Location
from app.modules.production import batch_archive_api, public_api
from app.modules.production import batch_archive_service as archives
from app.modules.production.fa450_feishu import Fa450SourceRow
from app.modules.production.ipc_photo_models import IpcPhotoBatch, IpcPhotoVersion
from app.modules.production.public_api import (
    attach_mv_workbook_actuals,
    products_with_history_grant,
)
from app.modules.production.schedule_anomaly_api import ScheduleTrackingBatch
from app.platform.identity.data_scope import current_page_visible_sections
from app.platform.identity.deps import get_current_user, require_current_user
from app.platform.identity.models import User
from app.platform.identity.schemas import (
    EffectivePageGrantOut,
    PageDataScopeInput,
    PagePermissionRoleSourceOut,
)

EVENTS = "/api/v1/equipment/repair/downtime"
ARCHIVES = "/api/v1/production/batch-archives"


def test_history_permissions_remain_attached_to_each_products_role() -> None:
    grants = [
        EffectivePageGrantOut(
            page_key="production:overview",
            module_code="production",
            permissions=["access", "query"],
            data_scope=PageDataScopeInput(scope_type="all"),
            source="user",
            visible_sections=["MV", "LV"],
        ),
        EffectivePageGrantOut(
            page_key="production:anomalies",
            module_code="production",
            permissions=["access", "query", "operate"],
            sensitive_actions=["sensitive_export"],
            data_scope=PageDataScopeInput(scope_type="all"),
            source="role",
            visible_sections=["MV", "LV"],
            role_sources=[
                PagePermissionRoleSourceOut(
                    role_id=uuid4(),
                    role_name="发酵实绩查看",
                    permissions=["access", "query"],
                    visible_sections=["MV"],
                    data_scope=PageDataScopeInput(scope_type="all"),
                ),
                PagePermissionRoleSourceOut(
                    role_id=uuid4(),
                    role_name="洛伐他汀归档",
                    permissions=["access", "query", "operate"],
                    visible_sections=["LV"],
                    sensitive_actions=["sensitive_export"],
                    data_scope=PageDataScopeInput(scope_type="all"),
                ),
            ],
        ),
    ]
    assert products_with_history_grant(grants) == {"MV", "LV"}
    assert products_with_history_grant(grants, write=True) == {"LV"}
    assert products_with_history_grant(grants, export=True) == {"LV"}


async def test_migration_has_unique_archives_and_unique_confirmed_loss(
    db_session: AsyncSession,
) -> None:
    retained = await db_session.scalar(
        text(
            "SELECT count(*) FROM pg_indexes WHERE "
            "(schemaname = 'equipment' AND indexname = 'uq_downtime_confirmed_loss') "
            "OR (schemaname = 'production' AND indexname = 'uq_batch_archive_version')"
        )
    )
    assert retained == 2


@pytest.fixture
async def production_case(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> tuple[Equipment, ScheduleTrackingBatch, User]:
    suffix = uuid4().hex[:8]
    user = User(
        name="验收人员",
        username=suffix,
        role="admin",
        status="active",
        auth_source="local",
        grant_version=0,
    )
    location = Location(name="测试车间", code=suffix)
    db_session.add_all([location, user])
    await db_session.flush()
    equipment = Equipment(
        equipment_no=f"F-{suffix}",
        name="验收发酵罐",
        workshop_code="103",
        status="在用",
        importance="中",
        location_id=location.id,
    )
    photo_case = IpcPhotoBatch(product_code="MV", batch_no="MV-29999")
    db_session.add_all([equipment, photo_case])
    await db_session.flush()
    db_session.add(
        IpcPhotoVersion(
            batch_id=photo_case.id,
            sheet_number=1,
            version=1,
            stage="fermentation",
            original_filename="page-1.jpg",
            content_type="image/jpeg",
            sha256="1" * 64,
        )
    )
    await db_session.flush()
    batch = ScheduleTrackingBatch(
        actual_tanks=[equipment.equipment_no],
        yield_kg=1200,
        yield_source="飞书实绩",
        batch_no="MV-29999",
        members=["MV-29999"],
        events=[],
        changes=[],
        anomalies=[],
        missing=[],
        inoculated_at="2026-01-30T09:00:00+08:00",
        dumped_at="2026-02-01T11:00:00+08:00",
    )

    async def source(*_args: object, **_kwargs: object) -> list[ScheduleTrackingBatch]:
        return [batch]

    monkeypatch.setattr(archives, "batch_summary", source)
    monkeypatch.setattr(downtime, "batch_summary", source)
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setitem(app.dependency_overrides, require_current_user, lambda: user)
    return equipment, batch, user


async def test_downtime_interval_confirm_impact_and_archives(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    equipment, batch, _user = production_case
    payload = {
        "equipment_id": str(equipment.id),
        "started_at": "2026-01-31T22:00:00+08:00",
        "ended_at": "2026-02-01T03:00:00+08:00",
        "reason": "测试检修",
    }
    invalid = await client.post(
        EVENTS, json={**payload, "ended_at": payload["started_at"]}
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == 422
    event = await client.post(EVENTS, json=payload)
    assert event.status_code == 200, event.text
    row = event.json()["data"]
    repeated = await client.post(EVENTS, json=payload)
    assert repeated.status_code == 200
    assert repeated.json()["data"]["id"] == row["id"]
    different = await client.post(EVENTS, json={**payload, "reason": "另一条停机"})
    assert different.status_code == 409
    await client.post(
        EVENTS,
        json={
            **payload,
            "started_at": "2026-02-01T01:00:00+08:00",
            "ended_at": "2026-02-01T04:00:00+08:00",
        },
    )
    feb = (
        await client.get(
            EVENTS, params={"month": "2026-02-01", "equipment_id": str(equipment.id)}
        )
    ).json()["data"]
    assert feb["stopped_minutes"] == 240
    assert feb["event_count"] == 2
    jan = (
        await client.get(
            EVENTS, params={"month": "2026-01-01", "equipment_id": str(equipment.id)}
        )
    ).json()["data"]
    assert jan["stopped_minutes"] == 120

    impact = {
        "product": "MV",
        "batch_no": batch.batch_no,
        "expected_revision": 1,
        "outcome": "moved",
        "loss_kg": 0,
        "note": "换罐完成，已核对无损失",
    }
    updated = await client.put(f"{EVENTS}/{row['id']}/impact", json=impact)
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["revision"] == 2
    assert updated.json()["data"]["impacts"][0]["loss_kg"] == 0
    conflict = await client.put(f"{EVENTS}/{row['id']}/impact", json=impact)
    assert conflict.status_code == 409 and conflict.json()["code"] == 409

    params = {"product": "MV", "batch_no": batch.batch_no}
    response = await client.get(ARCHIVES, params=params)
    assert response.status_code == 200, response.text
    live = response.json()["data"]
    assert live["content"]["downtime"][0]["impacts"][0]["outcome"] == "moved"
    assert live["content"]["photos"][0]["version"] == 1
    archive = await client.post(
        ARCHIVES, json={**params, "expected_version": 0, "digest": live["digest"]}
    )
    assert archive.status_code == 200, archive.text
    assert archive.json()["data"]["version"] == 1
    batch.yield_kg = 1400
    changed = (await client.get(ARCHIVES, params=params)).json()["data"]
    assert changed["content"]["batch"]["yield_kg"] == 1400
    assert changed["digest"] != live["digest"]
    first = (await client.get(ARCHIVES, params={**params, "version": 1})).json()["data"]
    assert first["content"]["batch"]["yield_kg"] == 1200
    missing_reason = await client.post(
        ARCHIVES, json={**params, "expected_version": 1, "digest": changed["digest"]}
    )
    assert missing_reason.status_code == 422
    second = await client.post(
        ARCHIVES,
        json={
            **params,
            "expected_version": 1,
            "digest": changed["digest"],
            "reason": "产量复核",
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["data"]["version"] == 2

    async def missing_source(*_args: object) -> list[ScheduleTrackingBatch]:
        return []

    monkeypatch.setattr(archives, "batch_summary", missing_source)
    archive_after_source_removal = await client.get(ARCHIVES, params=params)
    assert archive_after_source_removal.status_code == 200
    assert archive_after_source_removal.json()["data"]["version"] == 2
    assert (
        archive_after_source_removal.json()["data"]["content"]["batch"]["yield_kg"]
        == 1400
    )
    version_one = await client.get(ARCHIVES, params={**params, "version": 1})
    assert version_one.json()["data"]["content"]["batch"]["yield_kg"] == 1200


async def test_partial_visibility_cannot_drop_photos_from_new_archive(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _equipment, batch, _user = production_case
    params = {"product": "MV", "batch_no": batch.batch_no}
    original = (await client.get(ARCHIVES, params=params)).json()["data"]
    first = await client.post(
        ARCHIVES,
        json={
            **params,
            "expected_version": 0,
            "digest": original["digest"],
        },
    )
    assert first.status_code == 200

    async def no_photo_access(*_args: object) -> bool:
        return False

    monkeypatch.setattr(archives, "photo_access", no_photo_access)
    batch.yield_kg = 1600
    visible = (await client.get(ARCHIVES, params=params)).json()["data"]
    assert visible["content"]["photos"] == []
    response = await client.post(
        ARCHIVES,
        json={
            **params,
            "expected_version": 1,
            "digest": visible["digest"],
            "reason": "修订",
        },
    )
    assert response.status_code == 403
    assert response.json()["code"] == 403
    visible_again = (await client.get(ARCHIVES, params=params)).json()["data"]
    assert len(visible_again["versions"]) == 1


async def test_combined_batch_and_member_cannot_record_same_loss(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
) -> None:
    equipment, batch, _user = production_case
    batch.batch_no = "MV-29998/999"
    batch.members = ["MV-29998", "MV-29999"]
    payload = {
        "equipment_id": str(equipment.id),
        "started_at": "2026-02-01T01:00:00+08:00",
        "ended_at": "2026-02-01T03:00:00+08:00",
        "reason": "测试故障",
    }
    first = await client.post(EVENTS, json=payload)
    assert first.status_code == 200
    second = await client.post(
        EVENTS,
        json={
            **payload,
            "started_at": "2026-02-01T02:00:00+08:00",
        },
    )
    assert second.status_code == 200
    impact = {
        "product": "MV",
        "batch_no": batch.batch_no,
        "expected_revision": 1,
        "outcome": "reduced",
        "loss_kg": 50,
        "note": "合录损失",
    }
    confirmed = await client.put(
        f"{EVENTS}/{first.json()['data']['id']}/impact", json=impact
    )
    assert confirmed.status_code == 200
    partial = await client.put(
        f"{EVENTS}/{second.json()['data']['id']}/impact",
        json={**impact, "batch_no": "MV-29999"},
    )
    assert partial.status_code == 409 and partial.json()["code"] == 409
    monthly = await client.get(EVENTS, params={"month": "2026-02-01"})
    assert monthly.json()["data"]["confirmed_batches"] == 2
    archival = await client.get(
        ARCHIVES, params={"product": "MV", "batch_no": "MV-29999"}
    )
    assert archival.status_code == 200
    child = archival.json()["data"]["content"]["batch"]
    assert child["batch_no"] == "MV-29999"
    assert child["yield_kg"] is None
    assert "MV-29998/999" in child["review_reason"]


async def test_scope_and_batch_validation(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    equipment, batch, user = production_case

    async def scoped_user() -> AsyncIterator[User]:
        token = current_page_visible_sections.set(["101-1"])
        try:
            yield user
        finally:
            current_page_visible_sections.reset(token)

    monkeypatch.setitem(app.dependency_overrides, require_current_user, scoped_user)
    response = await client.post(
        EVENTS,
        json={
            "equipment_id": str(equipment.id),
            "started_at": datetime(2026, 1, 31, 1, tzinfo=UTC).isoformat(),
            "reason": "超范围",
        },
    )
    assert response.status_code == 403 and response.json()["code"] == 403

    async def unavailable(*_args: object, **_kwargs: object) -> set[str]:
        return set()

    monkeypatch.setattr(archives, "visible_batch_products", unavailable)
    refused = await client.get(
        ARCHIVES, params={"product": "MV", "batch_no": batch.batch_no}
    )
    assert refused.status_code == 403 and refused.json()["code"] == 403


async def test_mv_actual_tanks_from_unique_matching_summary(
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
) -> None:
    _equipment, original, _user = production_case
    batch = original.model_copy(update={"actual_tanks": None, "inoculated_at": None})
    source = Fa450SourceRow(
        section="summary",
        row=4,
        batch=batch.batch_no,
        formulas={},
        values={"U": "304B", "V": "2026-01-30", "AQ": "2026-02-01"},
    )
    actual = attach_mv_workbook_actuals([batch], [source])[0]
    assert actual.actual_tanks == ["304B"]
    assert actual.inoculated_at == "2026-01-30"
    assert actual.dumped_at == original.dumped_at
    assert batch.actual_tanks is None
    duplicate = attach_mv_workbook_actuals([batch], [source, source])[0]
    assert duplicate.actual_tanks is None and duplicate.review_reason


async def test_open_stop_is_not_counted_in_future_month(
    client: AsyncClient, production_case: tuple[Equipment, ScheduleTrackingBatch, User]
) -> None:
    equipment, _, _ = production_case
    event = await client.post(
        EVENTS,
        json={
            "equipment_id": str(equipment.id),
            "started_at": "2026-02-01T01:00:00+08:00",
            "reason": "维修中",
        },
    )
    assert event.status_code == 200
    response = await client.get(
        EVENTS,
        params={
            "month": f"{datetime.now(UTC).year + 1}-02-01",
            "equipment_id": str(equipment.id),
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["event_count"] == 0
    assert response.json()["data"]["items"] == []


async def test_candidate_intervals_use_dates_and_long_batches(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    equipment, batch, _ = production_case
    event = await client.post(
        EVENTS,
        json={
            "equipment_id": str(equipment.id),
            "started_at": "2026-02-01T01:00:00+08:00",
            "ended_at": "2026-02-01T03:00:00+08:00",
            "reason": "停机",
        },
    )
    assert event.status_code == 200

    async def source(
        _db: AsyncSession, product: str, *dates: object
    ) -> list[ScheduleTrackingBatch]:
        if product != "MV":
            return []
        rows = [
            batch,
            batch.model_copy(
                update={"batch_no": "MV-20001", "dumped_at": "2026-01-31"}
            ),
            batch.model_copy(
                update={"batch_no": "MV-20002", "dumped_at": "2026-02-01"}
            ),
            batch.model_copy(
                update={
                    "batch_no": "MV-20003",
                    "inoculated_at": "2026-02-02",
                    "dumped_at": None,
                }
            ),
            batch.model_copy(
                update={"batch_no": "MV-20004", "dumped_at": "2026-02-01T01:00:00"}
            ),
            batch.model_copy(
                update={
                    "batch_no": "MV-20005",
                    "inoculated_at": "2026-01-10T02:00:00",
                    "dumped_at": "2026-02-02T01:00:00",
                }
            ),
        ]
        return rows

    monkeypatch.setattr(public_api, "batch_summary", source)
    response = await client.get(f"{EVENTS}/{event.json()['data']['id']}/candidates")
    assert response.status_code == 200
    assert [(item["batch_no"], item["match"]) for item in response.json()["data"]] == [
        ("MV-20005", "actual"),
        ("MV-29999", "actual"),
        ("MV-20002", "review"),
    ]


async def test_archive_pdf_includes_confirmed_loss_and_local_recovery(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    equipment, batch, _ = production_case
    event = await client.post(
        EVENTS,
        json={
            "equipment_id": str(equipment.id),
            "started_at": "2026-02-01T01:00:00+08:00",
            "ended_at": "2026-02-01T03:00:00+08:00",
            "reason": "停机",
        },
    )
    assert event.status_code == 200
    update = await client.put(
        f"{EVENTS}/{event.json()['data']['id']}/impact",
        json={
            "product": "MV",
            "batch_no": batch.batch_no,
            "expected_revision": 1,
            "outcome": "reduced",
            "loss_kg": 12.345,
            "note": "确认 <复核>",
        },
    )
    assert update.status_code == 200
    from app.modules.production.schedule_anomaly_api import ScheduleDailyChange

    batch.changes.append(
        ScheduleDailyChange(
            id="1",
            event_date="2026-02-01",
            stage="ferment",
            stage_label="发酵",
            batch_no=batch.batch_no,
            change_kind="moved",
            change_label="挪批",
            tank_no="301B",
            new_tank_no="304B",
            dismissed=True,
            old_at="2026-02-01T01:00",
            new_at="2026-02-01T01:00",
        )
    )

    async def render(html: str) -> bytes:
        return html.encode()

    monkeypatch.setattr(batch_archive_api, "render_pdf", render)
    response = await client.get(
        ARCHIVES + "/export", params={"product": "MV", "batch_no": batch.batch_no}
    )
    assert response.status_code == 200
    assert "12.345 kg" in response.text and "减批" in response.text
    assert "2026-02-01 03:00" in response.text
    assert "确认 &lt;复核&gt;" in response.text
    assert "301B" in response.text and "304B" in response.text
    assert "不用处理" in response.text


async def _create_stop(
    client: AsyncClient, equipment: Equipment, **changes: object
) -> str:
    payload = {
        "equipment_id": str(equipment.id),
        "started_at": "2026-01-31T23:30:00+08:00",
        "ended_at": "2026-02-01T00:00:00+08:00",
        "reason": "临时检修",
        **changes,
    }
    result = await client.post(EVENTS, json=payload)
    assert result.status_code == 200, result.text
    return result.json()["data"]["id"]


def _impact(batch: str, revision: int = 1, **changes: object) -> dict[str, object]:
    return {
        "product": "MV",
        "batch_no": batch,
        "expected_revision": revision,
        "outcome": "delayed",
        "loss_kg": 10.25,
        "note": "已核实",
        **changes,
    }


async def test_archive_stays_stable_after_another_batch_on_same_stop_changes(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    equipment, batch, _ = production_case
    event = await _create_stop(client, equipment)
    path = f"{EVENTS}/{event}/impact"
    assert (await client.put(path, json=_impact(batch.batch_no))).status_code == 200
    params = {"product": "MV", "batch_no": batch.batch_no}
    first = (await client.get(ARCHIVES, params=params)).json()["data"]
    req = {**params, "digest": first["digest"], "expected_version": 0}
    assert (await client.post(ARCHIVES, json=req)).status_code == 200
    other = batch.model_copy(update={"batch_no": "MV-29998", "members": ["MV-29998"]})

    async def source(*_args: object) -> list[ScheduleTrackingBatch]:
        return [batch, other]

    monkeypatch.setattr(downtime, "batch_summary", source)
    assert (await client.put(path, json=_impact(other.batch_no, 2))).status_code == 200
    current = (await client.get(ARCHIVES, params=params)).json()["data"]
    assert len(current["content"]["downtime"][0]["impacts"]) == 1
    assert first["digest"] == current["digest"]
    repeated = await client.post(ARCHIVES, json=req)
    assert repeated.status_code == 200
    assert repeated.json()["data"]["version"] == 1
    assert (
        await client.put(path, json=_impact(batch.batch_no, 3, loss_kg=12))
    ).status_code == 200
    assert (await client.get(ARCHIVES, params=params)).json()["data"][
        "digest"
    ] != first["digest"]
    stale = await client.post(ARCHIVES, json=req)
    assert stale.status_code == stale.json()["code"] == 409


async def test_midnight_recovery_excludes_next_day_date_only_batch(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    equipment, batch, _ = production_case
    event = await _create_stop(client, equipment)
    batch.inoculated_at = "2026-02-01"
    batch.dumped_at = "2026-02-10"

    async def source(_db: AsyncSession, product: str) -> list[ScheduleTrackingBatch]:
        return [batch] if product == "MV" else []

    monkeypatch.setattr(public_api, "batch_summary", source)
    found = await client.get(f"{EVENTS}/{event}/candidates")
    assert found.status_code == 200
    assert found.json()["data"] == []


async def test_legacy_scope_cannot_widen_archive_visibility_or_downtime_operations(
    db_session: AsyncSession,
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.equipment.downtime_public import downtime_workshops
    from app.platform.identity.page_permissions import PagePermissionService

    equipment, batch, actor = production_case
    event = await _create_stop(client, equipment)
    assert (
        await client.put(f"{EVENTS}/{event}/impact", json=_impact(batch.batch_no))
    ).status_code == 200
    params = {"product": "MV", "batch_no": batch.batch_no}
    live = (await client.get(ARCHIVES, params=params)).json()["data"]
    assert live["content"]["downtime"]
    result = await client.post(
        ARCHIVES, json={**params, "expected_version": 0, "digest": live["digest"]}
    )
    assert result.status_code == 200
    actor.role = "user"
    grants = [
        EffectivePageGrantOut(
            page_key=page,
            module_code="production",
            permissions=["access", "query"],
            visible_sections=["MV"],
            data_scope=PageDataScopeInput(scope_type="all"),
            source="user",
        )
        for page in ("production:overview", "production:anomalies")
    ]
    grants.append(
        EffectivePageGrantOut(
            page_key="equipment:summary",
            module_code="equipment",
            permissions=["access", "query"],
            visible_sections=["101-2"],
            data_scope=PageDataScopeInput(scope_type="all"),
            source="role",
            role_sources=[
                PagePermissionRoleSourceOut(
                    role_id=uuid4(),
                    role_name="查询",
                    permissions=["access", "query"],
                    visible_sections=["101-2"],
                    data_scope=PageDataScopeInput(scope_type="all"),
                ),
                PagePermissionRoleSourceOut(
                    role_id=uuid4(),
                    role_name="旧授权",
                    permissions=["access", "query", "operate"],
                    visible_sections=None,
                    data_scope=PageDataScopeInput(scope_type="department_tree"),
                ),
            ],
        )
    )

    async def resolve(*_args: object, **_kwargs: object) -> list[EffectivePageGrantOut]:
        return grants

    monkeypatch.setattr(PagePermissionService, "effective_grants", resolve)
    for query in (params, {**params, "version": 1}):
        response = await client.get(ARCHIVES, params=query)
        assert response.status_code == 200
        assert response.json()["data"]["content"]["downtime"] == []
        assert response.json()["data"]["content"]["photos"] == []
    assert await downtime_workshops(db_session, actor, write=True) == set()


async def test_archive_rejects_unresolved_missing_fields_and_repeated_requests(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
) -> None:
    _, batch, _ = production_case
    params = {"product": "MV", "batch_no": batch.batch_no}
    batch.inoculated_at = None
    batch.dumped_at = None
    batch.yield_kg = 0
    for end, reason, expected in (
        (None, "放罐待查", 422),
        ("2026-02-01", " ", 422),
        ("2026-02-01", "进罐记录待查", 200),
    ):
        batch.dumped_at = end
        live = (await client.get(ARCHIVES, params=params)).json()["data"]
        assert "实际进罐" in live["missing"] and "单批产量" not in live["missing"]
        req = {
            **params,
            "expected_version": 0,
            "digest": live["digest"],
            "missing_reason": reason,
        }
        response = await client.post(ARCHIVES, json=req)
        assert response.status_code == response.json()["code"] == expected
    repeated = await client.post(ARCHIVES, json=req)
    assert repeated.status_code == 200 and len(repeated.json()["data"]["versions"]) == 1
    missing = await client.get(ARCHIVES, params={**params, "version": 99})
    assert missing.status_code == missing.json()["code"] == 404
    batch.yield_kg = 123
    current = (await client.get(ARCHIVES, params=params)).json()["data"]
    conflict = await client.post(
        ARCHIVES, json={**req, "digest": current["digest"], "reason": "修订"}
    )
    assert conflict.status_code == conflict.json()["code"] == 409


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-01-01T00:00:00", None),
        ("2026-01-01T00:00:00+08:00", "2026-01-01T00:00:00+08:00"),
        ("2026-01-01T00:01:00+08:00", "2026-01-01T00:00:00+08:00"),
        ("2099-01-01T00:00:00+08:00", None),
        ("2026-01-01T00:00:00+08:00", "2099-01-01T00:01:00+08:00"),
    ],
)
async def test_invalid_event_never_persists(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    start: str,
    end: str | None,
) -> None:
    equipment, _, _ = production_case
    invalid = await client.post(
        EVENTS,
        json={
            "equipment_id": str(equipment.id),
            "started_at": start,
            "ended_at": end,
            "reason": "检修",
        },
    )
    assert invalid.status_code == invalid.json()["code"] == 422
    listed = await client.get(
        EVENTS, params={"month": "2026-01-01", "equipment_id": str(equipment.id)}
    )
    assert listed.status_code == 200 and listed.json()["data"]["total"] == 0


async def test_equipment_filter_pagination_recovery_and_optimistic_updates(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
) -> None:
    equipment, _, _ = production_case
    choices = await client.get(
        EVENTS + "/equipment",
        params={"workshop": "103", "keyword": equipment.equipment_no},
    )
    assert choices.status_code == 200
    assert [item["id"] for item in choices.json()["data"]] == [str(equipment.id)]
    stop = await _create_stop(client, equipment, ended_at=None)
    second = await _create_stop(
        client, equipment, started_at="2026-01-31T23:00:00+08:00"
    )
    query = {"month": "2026-01-01", "equipment_id": str(equipment.id), "page_size": 1}
    for page, expected in [(1, stop), (2, second), (3, None)]:
        result = await client.get(EVENTS, params={**query, "page": page})
        assert result.status_code == 200
        data = result.json()["data"]
        assert [row["id"] for row in data["items"]] == ([expected] if expected else [])
        assert data["total"] == 2 and data["stopped_minutes"] == 60
    payload = {
        "started_at": "2026-01-31T23:30:00+08:00",
        "ended_at": "2026-02-01T00:00:00+08:00",
        "expected_revision": 1,
        "reason": "已恢复",
    }
    duplicate = await client.put(
        f"{EVENTS}/{stop}", json={**payload, "started_at": "2026-01-31T23:00:00+08:00"}
    )
    assert duplicate.status_code == duplicate.json()["code"] == 409
    recovered = await client.put(f"{EVENTS}/{stop}", json=payload)
    assert recovered.status_code == 200 and recovered.json()["data"]["revision"] == 2
    stale = await client.put(f"{EVENTS}/{stop}", json=payload)
    assert stale.status_code == stale.json()["code"] == 409
    for filters, count in [
        ({"state": "open"}, 0),
        ({"state": "closed"}, 2),
        ({"event_id": stop}, 1),
        ({"month": "2026-02-01"}, 0),
    ]:
        result = await client.get(EVENTS, params={**query, **filters})
        assert result.status_code == 200 and result.json()["data"]["total"] == count


async def test_loss_reconciliation_and_audit(
    client: AsyncClient,
    db_session: AsyncSession,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
) -> None:
    from sqlalchemy import select

    from app.platform.audit.models import AuditLog

    equipment, batch, _ = production_case
    event = await _create_stop(client, equipment)
    path = f"{EVENTS}/{event}/impact"
    for payload, code in [
        (_impact(batch.batch_no, loss_kg=-1), 422),
        (_impact(batch.batch_no, loss_kg="NaN"), 422),
        (_impact(batch.batch_no, outcome="none"), 422),
        (_impact(batch.batch_no, note="  "), 422),
        (_impact("MV-299"), 404),
        (_impact(batch.batch_no, product="XX"), 403),
    ]:
        result = await client.put(path, json=payload)
        assert result.status_code == result.json()["code"] == code
    confirmed = None
    for revision, amount in enumerate([None, 0, 25.125, 15.125], 1):
        result = await client.put(
            path, json=_impact(batch.batch_no, revision, loss_kg=amount)
        )
        assert result.status_code == 200
        impact = result.json()["data"]["impacts"][0]
        assert impact["loss_kg"] == amount
        if revision == 2:
            confirmed = impact["loss_confirmed_at"]
            assert confirmed
        assert impact["loss_confirmed_at"] == confirmed
        month = datetime.now(public_api.SHANGHAI).strftime("%Y-%m-01")
        metric = await client.get(EVENTS, params={"month": month, "event_id": event})
        assert (
            metric.status_code == 200
            and metric.json()["data"]["confirmed_loss_kg"] == amount
        )
        event_month = await client.get(
            EVENTS, params={"month": "2026-01-01", "event_id": event}
        )
        assert event_month.json()["data"]["pending_losses"] == int(amount is None)
    logs = list(
        await db_session.scalars(
            select(AuditLog).where(
                AuditLog.action == "equipment_downtime_confirm_impact",
                AuditLog.resource_id == event,
            )
        )
    )
    assert len(logs) == 4
    assert any(
        log.old_value
        and log.old_value["loss_kg"] == 25.125
        and log.new_value["loss_kg"] == 15.125
        for log in logs
    )


async def test_archive_and_loss_locks_are_transactional(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    mirror_session_factory,
) -> None:
    equipment, batch, _ = production_case
    event = await _create_stop(client, equipment)
    assert (
        await client.put(f"{EVENTS}/{event}/impact", json=_impact(batch.batch_no))
    ).status_code == 200
    params = {"product": "MV", "batch_no": batch.batch_no}
    live = (await client.get(ARCHIVES, params=params)).json()["data"]
    saved = await client.post(
        ARCHIVES, json={**params, "expected_version": 0, "digest": live["digest"]}
    )
    assert saved.status_code == 200
    async with mirror_session_factory() as other:
        for key, available in [
            ("downtime-loss:MV", False),
            ("downtime-loss:LV", True),
            (f"batch-archive:MV:{batch.batch_no}", False),
            ("batch-archive:MV:MV-29998", True),
        ]:
            obtained = await other.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key,0))"),
                {"key": key},
            )
            assert obtained is available
        await other.rollback()


async def test_planned_downtime_spans_follow_transfers_and_batch_boundaries(
    client: AsyncClient,
    production_case: tuple[Equipment, ScheduleTrackingBatch, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.production.schedule_anomaly_api import ScheduleTrackingStep

    equipment, batch, _ = production_case
    event = await _create_stop(client, equipment)
    tank = equipment.equipment_no

    def step(number: str, stage: str, at: str, device: str) -> ScheduleTrackingStep:
        return ScheduleTrackingStep.model_validate(
            dict(
                batch_no=number,
                stage=stage,
                stage_label=stage,
                tank_no=device,
                date=at[:10],
                planned_time=at[11:] or None,
            )
        )

    def planned(number: str, *steps: tuple[str, str, str]) -> ScheduleTrackingBatch:
        return batch.model_copy(
            update={
                "batch_no": number,
                "members": [number],
                "events": [step(number, *item) for item in steps],
                "actual_tanks": [],
                "inoculated_at": None,
                "dumped_at": None,
                "yield_kg": None,
            }
        )

    enter = ("ferment", "2026-01-27", tank)
    discharge = ("dump", "2026-02-03", tank)
    before = ("ferment", "2026-01-27", "other")
    transfer = ("turn", "2026-01-31T23:30", tank)
    unrelated = planned("MV-20009", enter)
    unrelated.events.append(step("MV-20010", *discharge))
    rows = [
        planned("MV-20001", enter, discharge),
        planned("MV-20002", before, transfer, discharge),
        planned("MV-20003", enter, ("turn", "2026-01-31T23:30", "other")),
        planned("MV-20004", enter, ("dump", "2026-01-31T23:30", tank)),
        planned("MV-20005", ("ferment", "2026-02-01", tank), discharge),
        planned("MV-20006", enter, ("dump", "2026-01-31", tank)),
        planned("MV-20007", before, ("turn", "2026-01-30", tank), discharge),
        planned("MV-20008", enter, ("dump", "2026-02-03", "other")),
        unrelated,
        planned("MV-20011", ("ferment", "2026-01-31", tank)),
    ]

    async def source(_db: AsyncSession, product: str) -> list[ScheduleTrackingBatch]:
        return rows if product == "MV" else []

    monkeypatch.setattr(public_api, "batch_summary", source)
    found = await client.get(f"{EVENTS}/{event}/candidates")
    assert found.status_code == 200
    assert [(r["batch_no"], r["match"]) for r in found.json()["data"]] == [
        (f"MV-200{i:02}", "review") for i in [1, 2, 6, 7, 11]
    ]


async def test_shared_batch_times_do_not_prove_individual_tank_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from app.modules.production.schedule_anomaly_api import ScheduleTrackingStep

    first = ScheduleTrackingBatch(
        actual_tanks=["304B", "301A"],
        batch_no="MV-29990",
        members=["MV-29990"],
        events=[],
        changes=[],
        anomalies=[],
        missing=[],
        inoculated_at="2026-01-25T12:00:00",
        dumped_at="2026-02-02T12:00:00",
        yield_kg=None,
    )
    transfer = ScheduleTrackingStep(
        batch_no="MV-29991",
        stage="turn",
        stage_label="倒罐",
        tank_no="301A",
        planned_time="11:00",
        date="2026-01-28",
    )
    second = first.model_copy(
        update={
            "actual_tanks": ["304B"],
            "batch_no": transfer.batch_no,
            "members": [transfer.batch_no],
            "events": [transfer],
        }
    )
    monkeypatch.setattr(
        public_api, "batch_summary", AsyncMock(return_value=[first, second])
    )
    results = await public_api.find_downtime_candidates(
        AsyncMock(spec=AsyncSession),
        {"MV"},
        "103",
        {"304B"},
        datetime(2026, 1, 31, 1, tzinfo=UTC),
        datetime(2026, 1, 31, 2, tzinfo=UTC),
    )
    assert [(row.batch_no, row.match) for row in results] == [
        ("MV-29990", "review"),
        ("MV-29991", "review"),
    ]
