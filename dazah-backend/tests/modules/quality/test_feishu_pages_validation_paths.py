from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core import redis
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.exceptions import AppException
from app.core.read_through_cache import ReadThroughCache
from app.main import app_exception_handler
from app.modules.quality.api import validation
from app.modules.quality.service import quality_feishu_pages as pages
from app.modules.quality.service import quality_feishu_sync as sync


@pytest.fixture(autouse=True)
def validation_redis(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    stored: dict[str, str] = {}

    async def set_cache(key: str, value: str, **_kwargs: int) -> None:
        stored[key] = value

    async def incr(key: str) -> int:
        value = int(stored.get(key, "0")) + 1
        stored[key] = str(value)
        return value

    client = SimpleNamespace(
        get=AsyncMock(side_effect=stored.get),
        set=AsyncMock(side_effect=set_cache),
        incr=AsyncMock(side_effect=incr),
        aclose=AsyncMock(),
        stored=stored,
    )
    monkeypatch.setattr(redis, "redis_client", client)
    monkeypatch.setattr(
        pages,
        "_validation_list_cache",
        ReadThroughCache(
            "validation list", max_loads=3, decode=pages._decode_validation_items
        ),
    )
    return client


class _FeishuSync:
    @staticmethod
    def _to_ms_timestamp(value: datetime | None) -> int | None:
        return int(value.timestamp() * 1000) if value else None

    @staticmethod
    def _parse_feishu_datetime(value: object) -> datetime | None:
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime.combine(value, datetime.min.time(), tzinfo=UTC)
        if isinstance(value, str) and value:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        return None

    @staticmethod
    def _get_record_modified_at(record: dict[str, object]) -> datetime | None:
        return record.get("last_modified_at")  # type: ignore[return-value]

    @staticmethod
    def _normalize_text(value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, list):
            return "、".join(str(item) for item in value)
        return str(value).strip() or None


@pytest.mark.asyncio
async def test_build_validation_fields_covers_people_dates_and_optional_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 遗留纯姓名路径改走人员目录（人事-飞书联系人）解析
    async def _fake_by_name(db, name):
        return {"open_id": f"ou_{name}"} if name in ("张三", "李四") else None

    async def _fake_write_id(db, open_id):
        return f"union_{open_id}"

    monkeypatch.setattr(
        "app.modules.quality.service.person_directory.resolve_person_by_name",
        _fake_by_name,
    )
    monkeypatch.setattr(
        "app.modules.quality.service.person_directory.resolve_person_write_id",
        _fake_write_id,
    )
    monkeypatch.setattr(pages, "feishu_sync_service", _FeishuSync)
    payload = {
        "validation_type": "process_validation",
        "title": "  工艺验证  ",
        "status": "进行中",
        "department": " 质量部 ",
        "equipment_code": " EQ-01 ",
        "product_codes": ["P-1", "P-2"],
        "participants": ["张三", "李四"],
        "owner_name": ["张三", "未知"],
        "plan_name": "方案 A",
        "plan_code": "PLAN-1",
        "report_no": "REPORT-1",
        "planned_end_date": "2026.08",
        "drafted_at": "2026-08-01T08:00:00+00:00",
        "approved_at": date(2026, 8, 2),
        "drafted_at_1": datetime(2026, 8, 3, tzinfo=UTC),
        "approved_at_1": None,
        "revalidation_cycle_years": "3",
    }
    fields = await pages._build_validation_feishu_fields(SimpleNamespace(), payload)
    assert fields["验证类别"] == "工艺验证"
    assert fields["确认名称"] == "工艺验证"
    assert fields["人员"] == [
        {"id": "union_ou_张三"},
        {"id": "union_ou_李四"},
    ]
    assert fields["负责人"] == [{"id": "union_ou_张三"}]
    assert fields["验证到期时间"] == "2026.08"
    assert fields["再验证周期（几年）"] == "3年"
    assert "群组" not in fields

    fields = await pages._build_validation_feishu_fields(
        SimpleNamespace(),
        {
            "product_codes": "P-3",
            "participants": "",
            "owner_name": "unknown",
            "revalidation_cycle_years": "x",
        },
    )
    assert fields["产品代码"] == ["P-3"]
    assert "人员" not in fields and "负责人" not in fields
    assert "再验证周期（几年）" not in fields


def test_validation_mapping_and_parsing_supports_feishu_shapes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pages, "feishu_sync_service", _FeishuSync)
    assert pages._entity_code_for_validation_type("equipment_qualification")
    assert pages._translate_validation_type_c2f("unknown") == "unknown"
    assert pages._translate_validation_type_f2c("未知类别") == "other_validation"
    assert pages._parse_feishu_text_field([{"text": " A "}, "B"]) == "A / B"
    assert pages._parse_feishu_text_field({"text": "名称"}) == "名称"
    assert pages._parse_feishu_text_field(12) == "12"
    assert pages._parse_validation_month_or_date("2026.08") == date(2026, 8, 1)
    assert pages._parse_validation_month_or_date("2026-08-11") == date(2026, 8, 11)
    assert pages._parse_validation_month_or_date("2026.99") is None

    record = {
        "record_id": "rec-1",
        "created_time": "2026-08-01T08:00:00+00:00",
        "last_modified_at": datetime(2026, 8, 4, tzinfo=UTC),
        "fields": {
            "验证类别": [{"text": "工艺验证"}],
            "确认名称": [{"text": "方案确认"}],
            "任务状态": "进行中",
            "部门名称": "质量部",
            "设备编码": [{"text": "EQ-1"}],
            "产品代码": ["P-1", " P-2 "],
            "验证到期时间": "2026.08",
            "人员": [{"name": "张三"}, {"text": "李四"}, "王五"],
            "负责人": [{"text": "张三"}],
            "方案名称": "方案 A",
            "方案编码": "PLAN-1",
            "起草时间": "2026-08-02T00:00:00+00:00",
            "批准时间": date(2026, 8, 3),
            "再验证周期（几年）": "3年",
        },
    }
    item = pages._map_validation_base_item(record)
    assert item["validation_type"] == "process_validation"
    assert item["product_codes"] == ["P-1", "P-2"]
    # 人员/负责人保留结构化信息（name/avatar_url/id），供前端渲染头像
    assert item["participants"] == [
        {"name": "张三", "avatar_url": "", "id": ""},
        {"name": "李四", "avatar_url": "", "id": ""},
        {"name": "王五", "avatar_url": "", "id": ""},
    ]
    assert item["owner_name"] == [{"name": "张三", "avatar_url": "", "id": ""}]
    assert item["revalidation_cycle_years"] == 3
    assert item["drafted_at"] == date(2026, 8, 2)


@pytest.mark.asyncio
async def test_build_validation_fields_resolves_member_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """人员选择器（人事管理-飞书联系人）提交 [{id, name, resolved}]：
    人事 open_id 换发 union_id、回显 id 保留、空数组清空、换发失败明确报错。"""
    monkeypatch.setattr(pages, "feishu_sync_service", _FeishuSync)

    async def _fake_translate(db, open_ids):
        table = {
            "ou_zhang": "on_zhang",
            "ou_li": "on_li",
        }
        return {oid: union_id for oid, union_id in table.items() if oid in open_ids}

    monkeypatch.setattr(
        "app.modules.quality.service.hr_identity.translate_hr_open_ids_to_union_ids",
        _fake_translate,
    )

    fields = await pages._build_validation_feishu_fields(
        SimpleNamespace(),
        {
            "title": "确认A",
            "participants": [
                {"id": "ou_zhang", "name": "张三"},
                {"id": "on_rt", "name": "王五", "resolved": True},
            ],
            "owner_name": [{"id": "ou_li", "name": "李四"}],
        },
    )
    assert fields["人员"] == [{"id": "on_zhang"}, {"id": "on_rt"}]
    assert fields["负责人"] == [{"id": "on_li"}]
    # 出现 union_id 后写接口必须带 user_id_type=union_id
    assert pages._fields_need_union_user_id(fields) is True
    assert pages._fields_need_union_user_id({"人员": [{"id": "ou_other"}]}) is False

    # 换发失败的成员明确报错（人事应用 open_id 与质量应用命名空间不同）
    with pytest.raises(AppException, match="赵六"):
        await pages._build_validation_feishu_fields(
            SimpleNamespace(),
            {
                "title": "确认B",
                "participants": [{"id": "ou_unknown", "name": "赵六"}],
                "owner_name": [],
            },
        )

    # 空负责人数组 = 显式清空
    fields = await pages._build_validation_feishu_fields(
        SimpleNamespace(),
        {
            "title": "确认B2",
            "participants": [{"id": "ou_zhang", "name": "张三"}],
            "owner_name": [],
        },
    )
    assert fields["负责人"] == []


def test_mark_members_resolved_flags_record_read_ids() -> None:
    item = {
        "participants": [{"id": "on_1", "name": "张三"}, "文本"],
        "owner_name": [{"id": "ou_owner", "name": "李四"}],
    }
    marked = pages._mark_members_resolved(item)
    assert marked["participants"][0]["resolved"] is True
    assert marked["participants"][1] == "文本"
    assert marked["owner_name"][0]["resolved"] is True


@pytest.mark.asyncio
async def test_build_validation_fields_clears_empty_participants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pages, "feishu_sync_service", _FeishuSync)

    # 空人员数组 → 显式清空飞书成员字段
    fields = await pages._build_validation_feishu_fields(
        SimpleNamespace(),
        {"title": "确认C", "participants": []},
    )
    assert fields["人员"] == []


@pytest.mark.asyncio
async def test_list_validation_records_filters_and_paginates(
    monkeypatch: pytest.MonkeyPatch,
    validation_source,
) -> None:
    monkeypatch.setattr(
        pages,
        "_resolve_runtime_entity",
        AsyncMock(return_value=validation_source),
    )
    records = [
        {
            "record_id": "r1",
            "created_time": "2026-08-01T00:00:00+00:00",
            "fields": {
                "验证类别": "工艺验证",
                "确认名称": "方案A",
                "任务状态": "进行中",
                "部门名称": "质量部",
                "验证到期时间": "2026.08",
                "起草时间": "2026-08-01T00:00:00+00:00",
            },
        },
        {
            "record_id": "r2",
            "created_time": "2026-07-01T00:00:00+00:00",
            "fields": {
                "验证类别": "设备确认",
                "确认名称": "设备B",
                "任务状态": "已完成",
                "部门名称": "工程部",
                "验证到期时间": "2027.01",
            },
        },
    ]
    monkeypatch.setattr(
        sync.feishu_sync, "search_records", AsyncMock(return_value=records)
    )
    result = await pages.list_validation_records_from_feishu(
        SimpleNamespace(),
        validation_type="process_validation",
        status="进行中",
        keyword="方案",
        department="质量部",
        planned_end_date_from=date(2026, 1, 1),
        planned_end_date_to=date(2026, 12, 31),
        drafted_at_from=date(2026, 1, 1),
        drafted_at_to=date(2026, 12, 31),
        page=1,
        page_size=1,
    )
    assert result["total"] == 1
    assert result["items"][0]["record_id"] == "r1"

    monkeypatch.setattr(
        pages,
        "_resolve_runtime_entity",
        AsyncMock(side_effect=pages.AppException(message="disabled")),
    )
    await pages._invalidate_validation_list_cache(
        pages._entity_code_for_validation_type(None)
    )
    result = await pages.list_validation_records_from_feishu(SimpleNamespace())
    assert result["total"] == 0


@pytest.mark.asyncio
async def test_list_validation_records_returns_valid_cached_json(
    monkeypatch: pytest.MonkeyPatch,
    validation_redis: SimpleNamespace,
    validation_source,
) -> None:
    entity_code = pages._entity_code_for_validation_type(None, 2026)
    cached = json.dumps(
        [
            {"record_id": "cached-1", "drafted_at": "2026-01-01"},
            {"record_id": "cached-2", "drafted_at": "2026-12-01"},
        ]
    )
    snapshot_prefix = f"quality:validation:snapshot:{entity_code}:"
    validation_redis.get.side_effect = (
        lambda key: cached if key.startswith(snapshot_prefix) else None
    )
    monkeypatch.setattr(
        pages, "_resolve_runtime_entity", AsyncMock(return_value=validation_source)
    )
    upstream = AsyncMock()
    monkeypatch.setattr(sync.feishu_sync, "search_records", upstream)

    result = await pages.list_validation_records_from_feishu(
        SimpleNamespace(), year=2026, drafted_at_to=date(2026, 6, 1)
    )

    assert result["items"] == [
        {"record_id": "cached-1", "drafted_at": date(2026, 1, 1)}
    ]
    assert result["total"] == 1
    upstream.assert_not_awaited()


async def test_validation_http_never_reuses_snapshot_from_previous_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity_code = pages._entity_code_for_validation_type(None, 2026)

    def source(table_id: str) -> sync.QualityFeishuRuntimeConfig:
        entity = sync.QualityFeishuEntityRuntimeConfig(
            app_token="fixture-base", table_id=table_id, is_enabled=True,
            enable_push_to_feishu=True, enable_pull_from_feishu=True, field_mappings={},
        )
        return sync.QualityFeishuRuntimeConfig(
            app_id="fixture-app", app_secret="fixture-secret", is_app_enabled=True,
            legacy_app_token=None, entities={entity_code: entity},
        )

    runtime = AsyncMock(return_value=source("table-old"))
    monkeypatch.setattr(sync.feishu_sync, "_resolve_runtime", runtime)
    monkeypatch.setattr(pages, "_apply_ai_validation_categories", AsyncMock())

    async def search(table_id: str, **_kwargs: object) -> list[dict[str, object]]:
        return [{"record_id": table_id, "fields": {"确认名称": table_id}}]

    remote_search = AsyncMock(side_effect=search)
    monkeypatch.setattr(
        sync, "BitableClient", lambda **_: SimpleNamespace(search_records=remote_search)
    )
    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(validation.router)
    db = SimpleNamespace()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="operator")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = await client.get("/feishu/validations", params={"year": 2026})
        assert first.status_code == 200
        assert [record["record_id"] for record in first.json()["data"]] == ["table-old"]
        runtime.assert_awaited_once_with(
            db, entity_code=entity_code, ensure_defaults=True,
        )

        runtime.return_value = source("table-current")
        switched = await client.get("/feishu/validations", params={"year": 2026})
        assert switched.status_code == 200
        assert [record["record_id"] for record in switched.json()["data"]] == [
            "table-current"
        ]
        continued = await client.get("/feishu/validations", params={"year": 2026})
        assert continued.json() == switched.json()
        assert remote_search.await_count == 2

        runtime.return_value.app_secret = "updated-fixture-secret"
        rotated = await client.get("/feishu/validations", params={"year": 2026})
        assert rotated.status_code == 200
        assert [record["record_id"] for record in rotated.json()["data"]] == [
            "table-current"
        ]
        assert remote_search.await_count == 3

        runtime.return_value.entities[entity_code].enable_pull_from_feishu = False
        disabled = await client.get("/feishu/validations", params={"year": 2026})
        assert disabled.status_code == 200
        assert disabled.json()["data"] == []
        refresh = await client.post(
            "/feishu-sync/validations/pull", params={"year": 2026}
        )
        assert refresh.status_code == 400

    assert [call.args[0] for call in remote_search.await_args_list] == [
        "table-old", "table-current", "table-current",
    ]


@pytest.mark.parametrize("redis_down", [False, True])
async def test_validation_queries_share_one_ledger_read_across_filters(
    monkeypatch: pytest.MonkeyPatch,
    validation_redis: SimpleNamespace,
    redis_down: bool,
    validation_source,
) -> None:
    monkeypatch.setattr(
        pages, "_resolve_runtime_entity", AsyncMock(return_value=validation_source)
    )
    monkeypatch.setattr(pages, "_apply_ai_validation_categories", AsyncMock())
    if redis_down:
        validation_redis.get.side_effect = RedisConnectionError("offline")
    started = asyncio.Event()
    release = asyncio.Event()

    async def search(*_args, **_kwargs):
        started.set()
        await release.wait()
        return [{"record_id": "one", "fields": {"确认名称": "方案 A"}}]

    upstream = AsyncMock(side_effect=search)
    monkeypatch.setattr(sync.feishu_sync, "search_records", upstream)
    keywords = ["方案 A", *(f"missing-{i}" for i in range(10))]
    tasks = [
        asyncio.create_task(
            pages.list_validation_records_from_feishu(
                SimpleNamespace(),
                keyword=keyword,
            )
        )
        for keyword in keywords
    ]
    try:
        await asyncio.wait_for(started.wait(), 1)
    finally:
        release.set()
    results = await asyncio.gather(*tasks)
    assert [result["total"] for result in results] == [1, *([0] * 10)]
    upstream.assert_awaited_once()
    if redis_down:
        validation_redis.set.assert_not_awaited()
    else:
        result = await pages.list_validation_records_from_feishu(
            SimpleNamespace(), keyword="new miss"
        )
        assert result["total"] == 0
        upstream.assert_awaited_once()


@pytest.mark.parametrize("redis_down", [False, True])
async def test_validation_refresh_during_fill_reads_new_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    validation_redis: SimpleNamespace,
    redis_down: bool,
    validation_source,
) -> None:
    monkeypatch.setattr(
        pages, "_resolve_runtime_entity", AsyncMock(return_value=validation_source)
    )
    monkeypatch.setattr(pages, "_apply_ai_validation_categories", AsyncMock())
    if redis_down:
        validation_redis.get.side_effect = RedisConnectionError("offline")
        validation_redis.incr.side_effect = RedisConnectionError("offline")
    started = asyncio.Event()
    release = asyncio.Event()

    async def search(*_args, **_kwargs):
        if started.is_set():
            return [
                {"record_id": record_id, "fields": {"确认名称": record_id}}
                for record_id in ("new-1", "new-2")
            ]
        started.set()
        await release.wait()
        return [{"record_id": "old", "fields": {"确认名称": "old"}}]

    upstream = AsyncMock(side_effect=search)
    monkeypatch.setattr(sync.feishu_sync, "search_records", upstream)
    app = FastAPI()
    app.include_router(validation.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="reviewer")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        old = asyncio.create_task(client.get("/feishu/validations"))
        try:
            await asyncio.wait_for(started.wait(), 1)
            refreshed = await asyncio.wait_for(
                client.post("/feishu-sync/validations/pull"), 1
            )
            assert refreshed.status_code == 200
            assert refreshed.json()["data"]["record_count"] == 2
            current = await asyncio.wait_for(client.get("/feishu/validations"), 1)
            assert current.status_code == 200
            assert {item["record_id"] for item in current.json()["data"]} == {
                "new-1", "new-2",
            }
            assert not old.done()
        finally:
            release.set()
            previous = await old
            assert previous.status_code == 200
            assert previous.json()["data"][0]["record_id"] == "old"

    assert upstream.await_count == (3 if redis_down else 2)
    assert len(validation_redis.stored) == (0 if redis_down else 3)


async def test_validation_only_caches_confirmed_empty_ledgers(
    monkeypatch: pytest.MonkeyPatch,
    validation_redis: SimpleNamespace,
    validation_source,
) -> None:
    monkeypatch.setattr(
        pages,
        "_resolve_runtime_entity",
        AsyncMock(return_value=validation_source),
    )
    monkeypatch.setattr(pages, "_apply_ai_validation_categories", AsyncMock())
    monkeypatch.setattr(
        pages, "BitableClient",
        lambda **_: SimpleNamespace(
            list_fields=AsyncMock(side_effect=RuntimeError("offline"))
        ),
    )
    upstream = AsyncMock(side_effect=RuntimeError("Feishu unavailable"))
    monkeypatch.setattr(sync.feishu_sync, "search_records", upstream)

    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(validation.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="b267e9cf-2775-4dea-aa3a-98ba65e627b2"
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        failure = await client.get("/feishu/validations")
        assert failure.status_code == 502
        assert failure.json()["code"] == 502
        failed_refresh = await client.post("/feishu-sync/validations/pull")
        assert failed_refresh.status_code == 502
        assert "data" not in failed_refresh.json()
        validation_redis.set.assert_not_awaited()

        upstream.side_effect = None
        upstream.return_value = []
        ok = await client.get("/feishu/validations")
        assert ok.status_code == 200
        assert ok.json()["data"] == []
        assert 9 <= validation_redis.set.await_args.kwargs["ex"] <= 10
        upstream.reset_mock()
        cached = await client.get("/feishu/validations")
        assert cached.json() == ok.json()
        upstream.assert_not_awaited()


async def test_feishu_validation_http_filters_before_pagination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        {
            "record_id": "wrong-due-date",
            "fields": {
                "验证类别": "工艺验证",
                "报告编号": "REPORT-01",
                "验证到期时间": "2026.12",
            },
        },
        {
            "record_id": "missing-draft-date",
            "fields": {
                "验证类别": "工艺验证",
                "报告编号": "REPORT-02",
                "验证到期时间": "2026.02",
            },
        },
        {
            "record_id": "matching",
            "fields": {
                "验证类别": "工艺验证",
                "确认名称": "工艺验证",
                "报告编号": "REPORT-03",
                "验证到期时间": "2026.02",
                "起草时间": "2026-01-15T00:00:00+00:00",
                "人员": [{"id": "member-1", "name": "测试人员"}],
            },
        },
    ]
    read = AsyncMock(
        return_value=[pages._map_validation_base_item(record) for record in records]
    )
    monkeypatch.setattr(pages, "_read_validation_snapshot", read)
    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(validation.router)
    db = SimpleNamespace()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="user-1")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for params in (
            {"planned_end_date_from": "2026-02-30"},
            {"drafted_at_from": "2026-02-01", "drafted_at_to": "2026-01-01"},
        ):
            rejected = await client.get("/feishu/validations", params=params)
            assert rejected.status_code == 422
        read.assert_not_awaited()

        result = await client.get(
            "/feishu/validations",
            params={
                "year": 2026,
                "validation_type": "process_validation",
                "keyword": "report",
                "planned_end_date_to": "2026-02-01",
                "drafted_at_from": "2026-01-15",
                "drafted_at_to": "2026-01-15",
                "page_size": 1,
            },
        )
    assert result.status_code == 200
    read.assert_awaited_once_with(db, "validation_master_plan_2026")
    body = result.json()
    assert body["meta"] == {"page": 1, "page_size": 1, "total": 1}
    assert len(body["data"]) == 1
    assert body["data"][0]["record_id"] == "matching"
    assert body["data"][0]["planned_end_date"] == "2026.02"
    assert body["data"][0]["drafted_at"] == "2026-01-15"
    assert body["data"][0]["participants"] == [
        {"id": "member-1", "name": "测试人员", "avatar_url": ""}
    ]


async def test_validation_refresh_reads_past_cache_and_counts_selected_type(
    monkeypatch: pytest.MonkeyPatch,
    validation_redis: SimpleNamespace,
    validation_source,
) -> None:
    entity_code = "validation_master_plan_2026"
    resolve = AsyncMock(return_value=validation_source)
    monkeypatch.setattr(pages, "_resolve_runtime_entity", resolve)
    monkeypatch.setattr(pages, "_apply_ai_validation_categories", AsyncMock())
    upstream = AsyncMock(return_value=[
            {
                "record_id": "new-process",
                "fields": {"验证类别": "工艺验证", "确认名称": "工艺"},
            },
            {
                "record_id": "new-equipment",
                "fields": {"验证类别": "设备确认", "确认名称": "设备"},
            },
    ])
    downstream_rows = upstream.return_value
    upstream.side_effect = [
        [{"record_id": "stale", "fields": {"确认名称": "已缓存"}}], downstream_rows,
    ]
    monkeypatch.setattr(sync.feishu_sync, "search_records", upstream)

    app = FastAPI()
    app.add_exception_handler(AppException, app_exception_handler)
    app.include_router(validation.router)
    db = SimpleNamespace()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="b267e9cf-2775-4dea-aa3a-98ba65e627b2"
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        previous = await client.get("/feishu/validations", params={"year": 2026})
        assert previous.status_code == 200
        assert previous.json()["data"][0]["record_id"] == "stale"
        result = await client.post(
            "/feishu-sync/validations/pull",
            params={"year": 2026, "validation_type": "process_validation"},
        )
        assert result.status_code == 200
        assert result.json()["data"] == {
            "entity_code": entity_code,
            "validation_type": "process_validation",
            "record_count": 1,
        }
        resolve.assert_awaited_with(db, entity_code, direction="pull")
        upstream.assert_awaited_with(
            db, entity_code, user_id_type="union_id", runtime=validation_source[0]
        )
        current = await client.get("/feishu/validations", params={"year": 2026})
        assert current.status_code == 200
        assert {record["record_id"] for record in current.json()["data"]} == {
            "new-process",
            "new-equipment",
        }
        assert upstream.await_count == 2
        invalid = await client.post(
            "/feishu-sync/validations/pull", params={"validation_type": "unknown"}
        )
        assert invalid.status_code == 400
        validation_redis.incr.assert_awaited_once()


async def test_validation_refresh_distinguishes_unconfigured_and_empty(
    monkeypatch: pytest.MonkeyPatch,
    validation_redis: SimpleNamespace,
    validation_source,
) -> None:
    resolve = AsyncMock(side_effect=AppException(message="年度表未配置"))
    monkeypatch.setattr(pages, "_resolve_runtime_entity", resolve)
    monkeypatch.setattr(pages, "_apply_ai_validation_categories", AsyncMock())
    upstream = AsyncMock(return_value=[])
    monkeypatch.setattr(sync.feishu_sync, "search_records", upstream)
    with pytest.raises(AppException, match="年度表未配置"):
        await pages.refresh_validation_snapshot_from_feishu(
            SimpleNamespace(), year=2026
        )
    upstream.assert_not_awaited()
    validation_redis.set.assert_not_awaited()

    resolve.side_effect = None
    resolve.return_value = validation_source
    empty = await pages.refresh_validation_snapshot_from_feishu(
        SimpleNamespace(), year=2026
    )
    assert empty.record_count == 0
    upstream.assert_awaited_once()
    validation_redis.set.assert_awaited_once()
