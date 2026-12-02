from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, ReadTimeout
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, ForbiddenException
from app.modules.quality.models import CAPA, CapaPlanTrack
from app.modules.quality.schemas.tracking_records import UpdateCapaPlanTrackRequest
from app.modules.quality.service import quality_feishu_sync as sync
from app.modules.quality.service import tracking_records
from app.platform.audit.models import AuditLog
from app.platform.integrations.feishu.client import FeishuApiError


def _runtime(table_id: str) -> sync.QualityFeishuRuntimeConfig:
    return sync.QualityFeishuRuntimeConfig(
        app_id="sample-app",
        app_secret="synthetic",
        is_app_enabled=True,
        legacy_app_token=None,
        entities={
            "capa_plan_track": sync.QualityFeishuEntityRuntimeConfig(
                app_token="sample-base",
                table_id=table_id,
                is_enabled=True,
                enable_push_to_feishu=True,
                enable_pull_from_feishu=True,
                field_mappings={
                    "CAPA编号": "映射编号",
                    "计划内容": "映射计划",
                    "进度": "映射进度",
                },
            )
        },
    )


def _search_page(records: list[dict[str, Any]]) -> dict[str, Any]:
    return {"items": records, "total": len(records), "has_more": False}


@pytest.mark.anyio
async def test_capa_create_retry_replays_the_original_mapped_request(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    mirror_session_factory,
) -> None:
    suffix = uuid4().hex[:10]
    table_id, record_id, code = (
        f"tbl-{suffix}",
        f"rec-{suffix}",
        f"CAPA-REPLAY-{suffix}",
    )
    parent = CAPA(capa_code=code, title="计划新建超时", status="draft")
    db_session.add(parent)
    await db_session.commit()
    parent_id = parent.id
    original_fields = {"映射编号": code, "映射计划": "原计划"}
    committed_requests = []

    async def read_create_intent(*_args: Any, **kwargs: Any) -> None:
        async with mirror_session_factory() as observer:
            saved = await observer.get(CapaPlanTrack, UUID(kwargs["client_token"]))
            assert saved is not None and saved.feishu_create_request is not None
            committed_requests.append(saved.feishu_create_request["fields"])
        raise ReadTimeout("synthetic timeout")

    remote = SimpleNamespace(
        list_fields=AsyncMock(
            return_value=[
                {"field_name": "映射编号", "type": 1},
                {"field_name": "映射计划", "type": 1},
            ],
        ),
        search_records=AsyncMock(return_value=[]),
        search_records_page=AsyncMock(return_value=_search_page([])),
        create_record=AsyncMock(side_effect=read_create_intent),
        update_record=AsyncMock(),
    )
    runtime = _runtime(table_id)
    monkeypatch.setattr(sync, "BitableClient", lambda **_: remote)
    runtime_lookup = AsyncMock(return_value=runtime)
    monkeypatch.setattr(sync.feishu_sync, "_resolve_runtime", runtime_lookup)
    monkeypatch.setattr(sync, "_refresh_capa_plan_derived_fields", AsyncMock())
    path = "/api/v1/quality/capa-plan-tracks"
    try:
        created = await client.post(
            path, json={"capa_id": str(parent_id), "plan_content": "原计划"}
        )
        assert created.status_code == 200
        track_id = UUID(created.json()["data"]["id"])
        remote.create_record.assert_awaited_once()
        assert committed_requests == [original_fields]

        edited = await client.put(f"{path}/{track_id}", json={"plan_content": "新计划"})
        assert edited.status_code == 200
        remote.create_record.assert_awaited_once()

        receipt = {
            "record_id": record_id,
            "last_modified_time": 1783650000000,
            "fields": original_fields,
        }
        remote.search_records.return_value = [receipt]
        runtime_lookup.return_value = replace(runtime, app_id="other-app")
        pulled = await sync.sync_capa_plan_tracks_from_feishu(db_session)
        assert pulled.conflicts == 1
        assert pulled.synced == 0

        retry_path = f"/api/v1/quality/feishu-sync/capa-plan-tracks/{track_id}"
        wrong_app = await client.post(retry_path)
        assert wrong_app.status_code == 409
        remote.create_record.assert_awaited_once()
        runtime_lookup.return_value = _runtime("other-table")
        wrong_source = await client.post(retry_path)
        assert wrong_source.status_code == 409
        remote.create_record.assert_awaited_once()
        runtime_lookup.return_value = runtime
        # Later settings or local edits must not remap a submitted request.
        runtime.entities["capa_plan_track"].field_mappings["计划内容"] = "改名列"
        remote.create_record.side_effect = [
            FeishuApiError(1255006, "private detail"),
            receipt,
        ]
        unavailable = await client.post(retry_path)
        assert unavailable.status_code == 409
        assert "private detail" not in unavailable.text
        recovered = await client.post(retry_path)
        assert recovered.status_code == 200
        assert (
            remote.create_record.await_args_list
            == [remote.create_record.await_args] * 3
        )
        assert remote.create_record.await_args.kwargs["client_token"] == str(track_id)
        assert remote.create_record.await_args.kwargs["retry"] is False
        remote.update_record.assert_not_awaited()

        plan = await db_session.get(CapaPlanTrack, track_id, populate_existing=True)
        assert plan is not None
        assert plan.plan_content == "新计划"
        assert plan.feishu_base_record_id == record_id
        assert plan.feishu_sync_status == "conflict"
        assert plan.feishu_create_request is None
    finally:
        await db_session.rollback()
        await db_session.execute(
            delete(CapaPlanTrack).where(CapaPlanTrack.capa_id == parent_id)
        )
        await db_session.execute(delete(CAPA).where(CAPA.id == parent_id))
        await db_session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("general", [False, True])
async def test_capa_pull_preserves_local_pending_and_the_applied_remote_version(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    general: bool,
) -> None:
    suffix = uuid4().hex[:10]
    table_id = f"tbl-{suffix}"
    code = f"CAPA-VERSION-{suffix}"
    version = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
    synced_at = version + timedelta(minutes=5)
    parent = CAPA(capa_code=code, title="计划同步版本", status="draft")
    db_session.add(parent)
    await db_session.flush()
    plans = {
        key: CapaPlanTrack(
            capa_id=parent.id,
            capa_code=code,
            plan_content=key,
            progress="未开始",
            updated_at=synced_at,
            feishu_base_record_id=f"{key}-{suffix}",
            feishu_base_table_id=table_id,
            feishu_sync_status="synced",
            feishu_synced_at=synced_at,
            feishu_source_updated_at=version,
            feishu_last_sync_direction="base_to_system",
        )
        for key in ("pending", "missing", "clean", "legacy")
    }
    plans["legacy"].progress = "进行中"
    plans["legacy"].feishu_source_updated_at = synced_at
    plans["legacy"].feishu_last_sync_direction = "system_to_base"
    db_session.add_all(plans.values())
    await db_session.commit()
    ids = {key: track.id for key, track in plans.items()}
    remote_ids = {key: track.feishu_base_record_id for key, track in plans.items()}
    monkeypatch.setattr(sync, "auto_sync_capa_plan_track_after_write", AsyncMock())
    for key in ("pending", "missing"):
        await tracking_records.update_capa_plan_track(
            db_session, ids[key], UpdateCapaPlanTrackRequest(progress="进行中"), "test"
        )
    monkeypatch.setattr(
        sync.feishu_sync, "_resolve_runtime", AsyncMock(return_value=_runtime(table_id))
    )
    search = AsyncMock()
    monkeypatch.setattr(sync.feishu_sync, "search_records", search)

    def record(key: str, modified_at: datetime | None, progress: str) -> dict[str, Any]:
        data = {
            "record_id": remote_ids[key],
            "created_time": int((version - timedelta(days=1)).timestamp() * 1000),
            "fields": {"映射编号": code, "映射计划": key, "映射进度": progress},
        }
        if modified_at is not None:
            data["last_modified_time"] = int(modified_at.timestamp() * 1000)
        return data

    async def pull(*rows: dict[str, Any]) -> dict[str, Any]:
        search.return_value = list(rows)
        if general:
            return await sync.pull_quality_records_from_feishu(
                db_session, "capa_plan_track"
            )
        return (await sync.sync_capa_plan_tracks_from_feishu(db_session)).model_dump()

    async def read(key: str) -> CapaPlanTrack:
        track = await db_session.get(CapaPlanTrack, ids[key], populate_existing=True)
        assert track is not None
        return track

    newer = version + timedelta(minutes=10)
    try:
        counts = await pull(
            record("pending", version - timedelta(minutes=1), "未开始"),
            record("missing", None, "已完成"),
            record("clean", newer, "已完成"),
            record("legacy", version, "未开始"),
        )
        pending = await read("pending")
        assert pending.progress == "进行中"
        assert pending.feishu_sync_status == "pending"
        assert pending.feishu_synced_at == synced_at
        assert pending.feishu_source_updated_at == version
        missing = await read("missing")
        assert missing.progress == "进行中"
        assert missing.feishu_sync_status == "conflict"
        assert missing.feishu_source_updated_at == version
        clean = await read("clean")
        assert clean.progress == "已完成"
        assert clean.feishu_source_updated_at == newer
        legacy = await read("legacy")
        assert legacy.progress == "进行中"
        assert legacy.feishu_sync_status == "conflict"
        assert legacy.feishu_source_updated_at == synced_at
        assert (counts["synced"], counts["conflicts"]) == (1, 2)
        if not general:
            assert counts["skipped_unchanged"] == 1

        for readback_version in (version, None, version - timedelta(minutes=1)):
            counts = await pull(record("clean", readback_version, "未开始"))
            assert counts["synced"] == 0
            if not general:
                skipped = (
                    "skipped_unversioned"
                    if readback_version is None
                    else "skipped_unchanged"
                )
                assert counts[skipped] == 1
            clean = await read("clean")
            assert clean.progress == "已完成"
            assert clean.feishu_source_updated_at == newer

        for _ in range(2):
            counts = await pull(record("pending", newer, "已完成"))
            assert counts["conflicts"] == 1
            pending = await read("pending")
            assert pending.progress == "进行中"
            assert pending.feishu_sync_status == "conflict"
            assert pending.feishu_synced_at == synced_at
            assert pending.feishu_source_updated_at == version
    finally:
        await db_session.rollback()
        await db_session.execute(
            delete(CapaPlanTrack).where(CapaPlanTrack.capa_code == code)
        )
        await db_session.execute(delete(CAPA).where(CAPA.capa_code == code))
        await db_session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("remote_state", "expected_status"),
    [
        ("newer", "conflict"),
        ("older", "failed"),
        ("missing_version", "failed"),
        ("unknown_baseline", "failed"),
        ("wrong_record", "failed"),
        ("read_timeout", "failed"),
        ("same", "synced"),
        ("write_timeout", "failed"),
    ],
)
async def test_capa_auto_update_checks_the_same_remote_version_before_writing(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    remote_state: str,
    expected_status: str,
) -> None:
    suffix = uuid4().hex[:10]
    code, table_id, record_id = f"CAPA-AUTO-{suffix}", f"tbl-{suffix}", f"rec-{suffix}"
    version = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    receipt_date = version + timedelta(minutes=10)
    synced_at = version + timedelta(minutes=5)
    baseline = synced_at if remote_state == "unknown_baseline" else version
    parent = CAPA(capa_code=code, title="自动回写版本", status="draft")
    db_session.add(parent)
    await db_session.flush()
    track = CapaPlanTrack(
        capa_id=parent.id,
        capa_code=code,
        plan_content="本地措施",
        progress="未开始",
        feishu_base_record_id=record_id,
        feishu_base_table_id=table_id,
        feishu_sync_status="synced",
        feishu_source_updated_at=baseline,
        feishu_synced_at=synced_at,
        feishu_last_sync_direction="system_to_base",
    )
    db_session.add(track)
    await db_session.commit()
    track_id = track.id
    events: list[str] = []

    async def get_remote(*args: Any, **kwargs: Any) -> dict[str, Any]:
        events.append("read")
        assert args == (table_id, record_id)
        assert kwargs == {"automatic_fields": True, "retry": False}
        if remote_state == "read_timeout":
            raise TimeoutError("provider version unavailable")
        source_version = {
            "newer": receipt_date,
            "older": version - timedelta(minutes=1),
        }.get(remote_state, version)
        return {
            "record_id": "rec-other" if remote_state == "wrong_record" else record_id,
            "last_modified_time": (
                None
                if remote_state == "missing_version"
                else int(source_version.timestamp() * 1000)
            ),
        }

    async def update_remote(*args: Any, **kwargs: Any) -> dict[str, Any]:
        events.append("write")
        if remote_state == "write_timeout":
            raise TimeoutError("provider response unavailable")
        return {
            "record_id": record_id,
            "last_modified_time": int(receipt_date.timestamp() * 1000),
        }

    remote = SimpleNamespace(
        list_fields=AsyncMock(return_value=[{"field_name": "映射进度", "type": 1}]),
        get_record=AsyncMock(side_effect=get_remote),
        update_record=AsyncMock(side_effect=update_remote),
    )
    monkeypatch.setattr(sync, "BitableClient", lambda **_: remote)
    monkeypatch.setattr(
        sync.feishu_sync, "_resolve_runtime", AsyncMock(return_value=_runtime(table_id))
    )
    monkeypatch.setattr(sync, "_refresh_capa_plan_derived_fields", AsyncMock())
    try:
        result = await tracking_records.update_capa_plan_track(
            db_session, track_id, UpdateCapaPlanTrackRequest(progress="进行中"), "test"
        )
        assert result["feishu_sync_status"] == expected_status
        assert track.progress == "进行中"
        if remote_state in {"same", "write_timeout"}:
            assert events == ["read", "write"]
            remote.update_record.assert_awaited_once_with(
                table_id,
                record_id,
                {"映射进度": "正在进行"},
                user_id_type="open_id",
                retry=False,
            )
            if remote_state == "same":
                await sync.auto_sync_capa_plan_track_after_write(db_session, track_id)
                assert events == ["read", "write"]
        elif remote_state == "unknown_baseline":
            assert events == []
        else:
            assert events == ["read"]
        assert track.feishu_source_updated_at == (
            receipt_date if expected_status == "synced" else baseline
        )
        if expected_status != "synced":
            assert track.feishu_synced_at == synced_at
        if remote_state == "read_timeout":
            assert track.feishu_last_sync_error is not None
            assert "飞书版本读取失败" in track.feishu_last_sync_error
    finally:
        await db_session.rollback()
        await db_session.execute(
            delete(CapaPlanTrack).where(CapaPlanTrack.id == track_id)
        )
        await db_session.execute(delete(CAPA).where(CAPA.capa_code == code))
        await db_session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("existing_remote", "known_unsubmitted"),
    [(False, True), (True, True), (False, False)],
)
async def test_capa_auto_write_does_not_overwrite_a_same_named_unbound_record(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    existing_remote: bool,
    known_unsubmitted: bool,
) -> None:
    suffix = uuid4().hex[:10]
    code, table_id, record_id = f"CAPA-NEW-{suffix}", f"tbl-{suffix}", f"rec-{suffix}"
    version = datetime.now(UTC).replace(microsecond=0)
    parent = CAPA(capa_code=code, title="未关联计划", status="draft")
    db_session.add(parent)
    await db_session.flush()
    track = CapaPlanTrack(
        capa_id=parent.id,
        capa_code=code,
        plan_content="同名计划",
        feishu_create_request={} if known_unsubmitted else None,
    )
    db_session.add(track)
    await db_session.commit()
    track_id = track.id
    remote = SimpleNamespace(
        list_fields=AsyncMock(
            return_value=[
                {"field_name": "映射编号", "type": 1},
                {"field_name": "映射计划", "type": 1},
            ]
        ),
        search_records_page=AsyncMock(
            return_value=_search_page(
                [
                    {
                        "record_id": record_id,
                        "fields": {"映射编号": code, "映射计划": "同名计划"},
                    }
                ]
                if existing_remote
                else []
            )
        ),
        get_record=AsyncMock(),
        update_record=AsyncMock(),
        create_record=AsyncMock(
            return_value={
                "record_id": record_id,
                "last_modified_time": int(version.timestamp() * 1000),
            }
        ),
    )
    monkeypatch.setattr(sync, "BitableClient", lambda **_: remote)
    monkeypatch.setattr(
        sync.feishu_sync, "_resolve_runtime", AsyncMock(return_value=_runtime(table_id))
    )
    monkeypatch.setattr(sync, "_refresh_capa_plan_derived_fields", AsyncMock())
    try:
        await sync.auto_sync_capa_plan_track_after_write(db_session, track_id)
        remote.search_records_page.assert_awaited_once()
        remote.get_record.assert_not_awaited()
        remote.update_record.assert_not_awaited()
        if not known_unsubmitted:
            remote.create_record.assert_not_awaited()
            assert track.feishu_base_record_id is None
            assert track.feishu_sync_status == "failed"
            assert "缺少历史CAPA新建请求" in track.feishu_last_sync_error
            return
        assert track.feishu_base_record_id == record_id
        assert track.feishu_base_table_id == table_id
        if existing_remote:
            remote.create_record.assert_not_awaited()
            assert track.feishu_sync_status == "conflict"
            assert track.feishu_source_updated_at is None
        else:
            remote.create_record.assert_awaited_once_with(
                table_id,
                {"映射编号": code, "映射计划": "同名计划"},
                user_id_type="open_id",
                retry=False,
                client_token=str(track_id),
            )
            assert track.feishu_sync_status == "synced"
            assert track.feishu_source_updated_at == version
    finally:
        await db_session.rollback()
        await db_session.execute(
            delete(CapaPlanTrack).where(CapaPlanTrack.id == track_id)
        )
        await db_session.execute(delete(CAPA).where(CAPA.capa_code == code))
        await db_session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("versioned_receipt", [False, True])
async def test_capa_write_keeps_conflict_until_confirmed_and_uses_the_remote_receipt(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    versioned_receipt: bool,
) -> None:
    suffix = uuid4().hex[:10]
    table_id, record_id, code = f"tbl-{suffix}", f"rec-{suffix}", f"CAPA-{suffix}"
    prior = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    receipt_version = prior + timedelta(minutes=10)
    parent = CAPA(capa_code=code, title="回写版本", status="draft")
    db_session.add(parent)
    await db_session.flush()
    track = CapaPlanTrack(
        capa_id=parent.id,
        capa_code=code,
        plan_content="修改措施",
        progress="进行中",
        feishu_base_record_id=record_id,
        feishu_base_table_id=table_id,
        feishu_sync_status="conflict",
        feishu_source_updated_at=prior,
        feishu_synced_at=prior + timedelta(minutes=5),
        feishu_last_sync_direction="base_to_system",
    )
    db_session.add(track)
    await db_session.commit()
    track_id = track.id

    receipt = {"record_id": record_id, "created_time": int(prior.timestamp() * 1000)}
    if versioned_receipt:
        receipt["last_modified_time"] = int(receipt_version.timestamp() * 1000)
    remote = SimpleNamespace(
        list_fields=AsyncMock(return_value=[{"field_name": "映射进度", "type": 1}]),
        update_record=AsyncMock(return_value=receipt),
    )
    monkeypatch.setattr(sync, "BitableClient", lambda **_: remote)
    monkeypatch.setattr(
        sync.feishu_sync, "_resolve_runtime", AsyncMock(return_value=_runtime(table_id))
    )
    monkeypatch.setattr(sync, "_refresh_capa_plan_derived_fields", AsyncMock())
    search = AsyncMock()
    monkeypatch.setattr(sync.feishu_sync, "search_records", search)
    try:
        await sync.auto_sync_capa_plan_track_after_write(db_session, track_id)
        remote.update_record.assert_not_awaited()
        assert track.feishu_sync_status == "conflict"

        remote.update_record.side_effect = RuntimeError("write outcome unavailable")
        with pytest.raises(AppException) as failure:
            await sync.sync_capa_plan_track_to_feishu(db_session, track_id)
        assert failure.value.status_code == 502
        assert track.feishu_sync_status == "conflict"
        assert track.feishu_source_updated_at == prior

        remote.update_record.side_effect = None
        result = await sync.sync_capa_plan_track_to_feishu(db_session, track_id)
        assert result == {"record_id": record_id, "table_id": table_id}
        assert track.feishu_sync_status == "synced"
        assert track.feishu_source_updated_at == (
            receipt_version if versioned_receipt else None
        )

        search.return_value = [
            {
                "record_id": record_id,
                "last_modified_time": int(
                    (prior + timedelta(minutes=1)).timestamp() * 1000
                ),
                "fields": {
                    "映射编号": code,
                    "映射计划": "修改措施",
                    "映射进度": "未开始",
                },
            }
        ]
        pulled = await sync.sync_capa_plan_tracks_from_feishu(db_session)
        assert pulled.synced == 0
        assert (pulled.skipped_unchanged, pulled.conflicts) == (
            (1, 0) if versioned_receipt else (0, 1)
        )
        await db_session.refresh(track)
        assert track.progress == "进行中"
    finally:
        await db_session.rollback()
        await db_session.execute(
            delete(CapaPlanTrack).where(CapaPlanTrack.id == track_id)
        )
        await db_session.execute(delete(CAPA).where(CAPA.capa_code == code))
        await db_session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("general", [False, True])
async def test_both_pull_routes_preserve_tombstones_and_remote_identity(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    general: bool,
) -> None:
    suffix = uuid4().hex[:10]
    table_id = f"tbl-{suffix}"
    code = f"CAPA-PULL-{suffix}"
    unknown_code = f"CAPA-DRAFT-{suffix}"
    parent = CAPA(capa_code=code, title="本地CAPA", status="draft")
    db_session.add(parent)
    await db_session.flush()

    def track(content: str, source: str | None = None) -> CapaPlanTrack:
        return CapaPlanTrack(
            capa_id=parent.id,
            capa_code=code,
            plan_content=content,
            feishu_base_record_id=source,
            feishu_base_table_id=table_id if source else None,
        )

    removed_id, linked_id, another_id, fallback_id, foreign_id, draft_id = (
        f"rec-{name}-{suffix}"
        for name in ("removed", "linked", "another", "fallback", "foreign", "draft")
    )
    removed = track("相同计划", removed_id)
    existing = track("相同计划", linked_id)
    existing.feishu_sync_status = "synced"
    existing.owner_name = "本地负责人"
    existing.owner_confirmed = True
    unlinked = track("待匹配计划")
    unlinked.progress = "进行中"
    foreign = track("旧表计划", foreign_id)
    foreign.feishu_base_table_id = "tbl-other"
    db_session.add_all([removed, existing, unlinked, foreign])
    await db_session.commit()
    removed_track_id, unlinked_track_id = removed.id, unlinked.id

    runtime = _runtime(table_id)
    monkeypatch.setattr(
        sync.feishu_sync, "_resolve_runtime", AsyncMock(return_value=runtime)
    )

    def remote(
        record_id: str, content: str, remote_code: str = code
    ) -> dict[str, object]:
        return {
            "record_id": record_id,
            "fields": {
                "映射编号": remote_code,
                "映射计划": content,
                "映射进度": "完成",
            },
        }

    search = AsyncMock(
        return_value=[
            remote(removed_id, "已删除但飞书改过文字"),
            remote(linked_id, "相同计划"),
            remote(another_id, "相同计划"),
            remote(fallback_id, "待匹配计划"),
            remote(foreign_id, "旧表计划"),
            remote(draft_id, "导入计划", unknown_code),
        ]
    )
    monkeypatch.setattr(sync.feishu_sync, "search_records", search)
    try:
        await tracking_records.delete_capa_plan_track(db_session, removed_track_id)
        if general:
            result = await sync.pull_quality_records_from_feishu(
                db_session, "capa_plan_track"
            )
        else:
            result = (
                await sync.sync_capa_plan_tracks_from_feishu(db_session)
            ).model_dump()
        assert (result["synced"], result["failed"], result["conflicts"]) == (
            (3, 0, 2) if general else (2, 1, 2)
        )
        if not general:
            assert result["skipped_deleted"] == 1
        search.assert_awaited_once_with(db_session, "capa_plan_track", runtime=runtime)

        saved = list(
            await db_session.scalars(
                select(CapaPlanTrack).where(
                    CapaPlanTrack.capa_code.in_([code, unknown_code])
                )
            )
        )
        by_remote = {row.feishu_base_record_id: row for row in saved}
        assert len(saved) == (6 if general else 5)
        assert by_remote[removed_id].is_deleted
        assert by_remote[removed_id].plan_content == "相同计划"
        assert by_remote[linked_id].progress == "完成"
        assert by_remote[linked_id].owner_name == "本地负责人"
        assert by_remote[linked_id].owner_confirmed
        assert not by_remote[another_id].is_deleted
        assert by_remote[fallback_id].id == unlinked_track_id
        assert by_remote[fallback_id].progress == "进行中"
        assert by_remote[fallback_id].feishu_sync_status == "conflict"
        assert by_remote[foreign_id].feishu_base_table_id == "tbl-other"
        assert by_remote[foreign_id].progress is None
        audit = await db_session.scalar(
            select(AuditLog).where(
                AuditLog.resource_id == removed_track_id,
                AuditLog.action == "capa_plan_track_deleted",
            )
        )
        assert audit is not None and audit.new_value == {"is_deleted": True}
    finally:
        await db_session.rollback()
        await db_session.execute(
            delete(AuditLog).where(AuditLog.resource_id == removed_track_id)
        )
        await db_session.execute(
            delete(CapaPlanTrack).where(
                CapaPlanTrack.capa_code.in_([code, unknown_code])
            )
        )
        await db_session.execute(
            delete(CAPA).where(CAPA.capa_code.in_([code, unknown_code]))
        )
        await db_session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("general", [False, True])
async def test_capa_pull_requires_all_departments_before_reading_feishu(
    monkeypatch: pytest.MonkeyPatch, general: bool
) -> None:
    db = SimpleNamespace()
    monkeypatch.setattr(
        sync.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=_runtime("capa-table")),
    )
    monkeypatch.setattr(
        sync,
        "quality_record_page_scope",
        AsyncMock(return_value=SimpleNamespace(is_all=False)),
    )
    search = AsyncMock()
    monkeypatch.setattr(sync.feishu_sync, "search_records", search)

    with pytest.raises(ForbiddenException):
        if general:
            await sync.pull_quality_records_from_feishu(db, "capa_plan_track")
        else:
            await sync.sync_capa_plan_tracks_from_feishu(db)
    search.assert_not_awaited()


@pytest.mark.anyio
async def test_capa_pull_reports_unavailable_source_instead_of_empty_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = SimpleNamespace()
    runtime = _runtime("table-test")
    runtime.is_app_enabled = False
    monkeypatch.setattr(
        sync.feishu_sync, "_resolve_runtime", AsyncMock(return_value=runtime)
    )
    search = AsyncMock(side_effect=RuntimeError("private provider detail"))
    monkeypatch.setattr(sync.feishu_sync, "search_records", search)

    with pytest.raises(AppException) as missing:
        await sync.sync_capa_plan_tracks_from_feishu(db)
    assert missing.value.status_code == 503
    search.assert_not_awaited()

    runtime.is_app_enabled = True
    with pytest.raises(AppException) as unavailable:
        await sync.sync_capa_plan_tracks_from_feishu(db)
    assert unavailable.value.status_code == 502
    assert "private" not in unavailable.value.message


@pytest.mark.anyio
async def test_unlinked_capa_push_cannot_overwrite_a_tombstoned_remote_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = SimpleNamespace(
        list_fields=AsyncMock(
            return_value=[
                {"field_name": "映射编号"},
                {"field_name": "映射计划"},
            ]
        ),
        search_records_page=AsyncMock(
            return_value=_search_page(
                [
                    {
                        "record_id": "rec-deleted",
                        "fields": {"映射编号": "CAPA-1", "映射计划": "计划"},
                    }
                ]
            )
        ),
        update_record=AsyncMock(),
        create_record=AsyncMock(),
    )
    runtime = _runtime("capa-table")
    monkeypatch.setattr(
        sync.feishu_sync, "_resolve_runtime", AsyncMock(return_value=runtime)
    )
    monkeypatch.setattr(sync, "BitableClient", lambda **_: client)
    lock_remote = AsyncMock(return_value=SimpleNamespace(is_deleted=True))
    monkeypatch.setattr(
        sync.repository, "lock_capa_plan_track_by_feishu_id", lock_remote
    )
    db = SimpleNamespace()

    with pytest.raises(AppException) as rejected:
        await sync.feishu_sync._upsert_record(
            db,
            "capa_plan_track",
            None,
            None,
            {"CAPA编号": "CAPA-1", "计划内容": "计划"},
            search_conditions=[("CAPA编号", "CAPA-1"), ("计划内容", "计划")],
        )
    assert rejected.value.status_code == 409
    lock_remote.assert_awaited_once_with(db, "rec-deleted")
    client.update_record.assert_not_awaited()
    client.create_record.assert_not_awaited()

    with pytest.raises(AppException) as wrong_table:
        await sync.feishu_sync._upsert_record(
            db,
            "capa_plan_track",
            "old-table",
            "rec-known",
            {},
        )
    assert wrong_table.value.status_code == 409
    client.list_fields.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize("matched_remote", [False, True])
async def test_unlinked_capa_push_requires_a_consistent_feishu_receipt(
    monkeypatch: pytest.MonkeyPatch, matched_remote: bool
) -> None:
    client = SimpleNamespace(
        list_fields=AsyncMock(
            return_value=[
                {"field_name": "映射编号"},
                {"field_name": "映射计划"},
            ]
        ),
        search_records_page=AsyncMock(
            return_value=_search_page(
                [
                    {
                        "record_id": "rec-target",
                        "fields": {"映射编号": "CAPA-1", "映射计划": "计划"},
                    }
                ]
                if matched_remote
                else []
            ),
        ),
        update_record=AsyncMock(return_value={"record_id": "rec-other"}),
        create_record=AsyncMock(return_value={"record_id": None}),
    )
    monkeypatch.setattr(sync, "BitableClient", lambda **_: client)
    runtime = _runtime("capa-table")
    monkeypatch.setattr(
        sync.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=runtime),
    )
    monkeypatch.setattr(
        sync.repository,
        "lock_capa_plan_track_by_feishu_id",
        AsyncMock(return_value=None),
    )

    plan = None
    if not matched_remote:
        plan = CapaPlanTrack(
            id=uuid4(),
            feishu_create_request={
                "source_key": sync._capa_plan_create_source(
                    runtime.entities["capa_plan_track"]
                ),
                "app_key": sha256(runtime.app_id.encode()).hexdigest(),
                "fields": {"映射编号": "CAPA-1", "映射计划": "计划"},
                "user_id_type": "open_id",
            },
        )

    with pytest.raises(AppException) as invalid_receipt:
        await sync.feishu_sync._upsert_record_with_receipt(
            SimpleNamespace(),
            "capa_plan_track",
            None,
            None,
            {"CAPA编号": "CAPA-1", "计划内容": "计划"},
            search_conditions=[("CAPA编号", "CAPA-1"), ("计划内容", "计划")],
            capa_plan=plan,
        )

    assert invalid_receipt.value.status_code == 502
    assert client.update_record.await_count == int(matched_remote)
    assert client.create_record.await_count == int(not matched_remote)
