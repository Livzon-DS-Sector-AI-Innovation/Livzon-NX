"""维保保存与同步交错时的重复生成、空内容和错周期回归。"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import date
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import ReadTimeout

from app.core.exceptions import AppException
from app.modules.quality.service import maintenance_schedule as schedule
from app.platform.integrations.feishu.client import FeishuApiError


class MemoryBitable:
    """保留真实写入结果，查询在网络让出前取得快照。"""

    app_token = "test-base"

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.records = deepcopy(records)
        self.created: list[dict[str, Any]] = []

    async def search_records(
        self, table_id: str, *, filter_str: str, **kwargs: Any
    ) -> list[dict[str, Any]]:
        code = filter_str.split('"')[1]
        result = deepcopy([
            row for row in self.records
            if schedule._record_code(row["fields"]) == code
        ])
        await asyncio.sleep(0)
        return result

    async def search_records_page(self, table_id: str, **kwargs: Any) -> dict[str, Any]:
        records = await self.search_records(table_id, **kwargs)
        return {
            "items": records,
            "total": len(records),
            "has_more": False,
            "page_token": None,
        }

    async def update_record(
        self, table_id: str, record_id: str, fields: dict[str, Any], **kwargs: Any
    ) -> dict[str, str]:
        for row in self.records:
            if row["record_id"] == record_id:
                row["fields"].update(deepcopy(fields))
        return {"record_id": record_id}

    async def create_record(
        self, table_id: str, fields: dict[str, Any], **kwargs: Any
    ) -> dict[str, Any]:
        row = {
            "record_id": f"next-{len(self.created) + 1}",
            "fields": deepcopy(fields),
        }
        self.records.append(row)
        self.created.append(row)
        return deepcopy(row)


def source(code: str, content: str) -> dict[str, Any]:
    return {
        "record_id": f"source-{code}",
        "fields": {
            "设备编号": code,
            "设备名称": "高效液相色谱仪",
            "维护内容": content,
            "维护日期": schedule._to_ms(date(2026, 9, 16)),
            "下次维保时间": schedule._to_ms(date(2026, 10, 7)),
            "是否完成": "是",
            "维护人": [{"id": "ou_test_owner"}],
            "复核人": [{"id": "ou_test_reviewer"}],
            "通知人": [{"id": "ou_test_notify"}],
        },
    }


def install_plans(
    monkeypatch: pytest.MonkeyPatch, plans: list[dict[str, Any]]
) -> None:
    async def load_page(db: Any, entity_code: str) -> dict[str, Any]:
        assert entity_code == "qc_instr_plans"
        return {"items": plans}

    monkeypatch.setattr(schedule, "_load_page", load_page)
    monkeypatch.setattr(schedule, "_today", lambda: date(2026, 9, 16))


@pytest.fixture(autouse=True)
def isolate_unit_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    real_lock = schedule.repo.lock_maintenance_generation

    async def lock(db, source_key):
        if db is not None:
            await real_lock(db, source_key)

    monkeypatch.setattr(schedule.repo, "lock_maintenance_generation", lock)


async def test_screenshot_sources_generate_only_two_correct_tasks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_plans(monkeypatch, [
        {"仪器编号": "QC-1-2-010", "维护内容": "清洗溶剂滤头", "周期（月）": 3},
        {"仪器编号": "QC-1-2-009", "维护内容": "清洗单向阀", "周期（月）": 0.5},
        {
            "仪器编号": "QC-1-2-010、QC-1-2-009",
            "维护内容": "年度保养",
            "周期（月）": 12,
        },
    ])
    records = [source("QC-1-2-010", "清洗溶剂滤头"), source("QC-1-2-009", "清洗单向阀")]
    client = MemoryBitable(records)
    for row in records:
        await schedule.spawn_next_for_fields(
            None, client, "table-test", row["record_id"], row["fields"]
        )
    assert await schedule.maybe_spawn_next_maintenance(
        None, client, "table-test", deepcopy(client.records)
    ) == 0
    assert len(client.created) == 2
    for row, content, expected in zip(client.created, ["清洗溶剂滤头", "清洗单向阀"],
                                      [
                                          date(2026, 12, 16),
                                          date(2026, 10, 1),
                                      ],
                                      strict=True,
                                  ):
        fields = row["fields"]
        assert fields["维护内容"] == content
        assert fields["下次维保时间"] == schedule._to_ms(expected)
        assert fields["是否完成"] == "否"
        assert fields["通知人"] == [{"id": "ou_test_notify"}]
        assert not fields.get("维护人")
        assert not fields.get("复核人")
        assert not fields.get("维护日期")


async def test_save_overlapping_mirror_sync_creates_one_successor(
    monkeypatch: pytest.MonkeyPatch,
    mirror_session_factory,
) -> None:
    install_plans(monkeypatch, [
        {"仪器编号": "QC-1-2-010", "维护内容": "清洗溶剂滤头", "周期（月）": 3},
    ])
    row = source("QC-1-2-010", "清洗溶剂滤头")
    client = MemoryBitable([row])
    async def handle_save():
        async with mirror_session_factory() as db:
            await schedule.spawn_next_for_fields(
                db, client, "table-test", row["record_id"], deepcopy(row["fields"])
            )
            await db.commit()

    async def handle_mirror():
        async with mirror_session_factory() as db:
            await schedule.maybe_spawn_next_maintenance(
                db, client, "table-test", [deepcopy(row)]
            )
            await db.commit()

    await asyncio.wait_for(asyncio.gather(handle_save(), handle_mirror()), timeout=5)
    assert len(client.created) == 1


async def test_lost_create_receipt_keeps_one_successor_while_the_new_row_is_invisible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_plans(
        monkeypatch,
        [
            {"仪器编号": "QC-1-2-010", "维护内容": "清洗溶剂滤头", "周期（月）": 3},
        ],
    )
    row = source("QC-1-2-010", "清洗溶剂滤头")

    class DelayedVisibility(MemoryBitable):
        visible = False

        def __init__(self) -> None:
            super().__init__([row])
            self.tokens: list[str | None] = []

        async def search_records(
            self, table_id: str, **kwargs: Any
        ) -> list[dict[str, Any]]:
            records = await super().search_records(table_id, **kwargs)
            return records if self.visible else records[:1]

        async def create_record(
            self, table_id: str, fields: dict[str, Any], **kwargs: Any
        ) -> dict[str, Any]:
            token = kwargs.get("client_token")
            if token is not None and token in self.tokens:
                self.tokens.append(token)
                raise FeishuApiError(1255006, "synthetic duplicate")
            self.tokens.append(token)
            created = await super().create_record(table_id, fields, **kwargs)
            if len(self.created) == 1:
                raise ReadTimeout("synthetic lost receipt")
            return created

    client = DelayedVisibility()
    with pytest.raises(AppException, match="尚未确认下一期维保任务"):
        await schedule.spawn_next_for_fields(
            None, client, "table-test", row["record_id"], deepcopy(row["fields"])
        )
    result = await schedule.maybe_spawn_next_maintenance(
        None, client, "table-test", [deepcopy(row)]
    )
    assert result == 0
    assert len(client.created) == 1
    assert client.tokens[0] is not None and client.tokens[0] == client.tokens[1]
    client.visible = True
    assert (
        await schedule.maybe_spawn_next_maintenance(
            None, client, "table-test", [deepcopy(row)]
        )
        == 0
    )
    assert len(client.created) == 1


@pytest.mark.parametrize("incomplete", [False, True])
async def test_successor_lookup_checks_every_page_before_creating(
    monkeypatch: pytest.MonkeyPatch, incomplete: bool
) -> None:
    install_plans(
        monkeypatch,
        [
            {"仪器编号": "QC-1-2-010", "维护内容": "清洗溶剂滤头", "周期（月）": 3},
        ],
    )
    row = source("QC-1-2-010", "清洗溶剂滤头")
    successor = {
        "record_id": "already-present",
        "fields": {
            **row["fields"],
            "下次维保时间": schedule._to_ms(date(2026, 12, 16)),
        },
    }
    client = MemoryBitable([row])
    read = AsyncMock(
        side_effect=[
            {"items": [row], "total": 2, "has_more": True, "page_token": "next-page"},
            {"items": [] if incomplete else [successor], "total": 2, "has_more": False},
        ]
    )
    monkeypatch.setattr(client, "search_records_page", read)
    if incomplete:
        with pytest.raises(AppException, match="维保任务查找结果不完整"):
            await schedule.spawn_next_for_fields(
                None, client, "table-test", row["record_id"], row["fields"]
            )
    else:
        assert (
            await schedule.spawn_next_for_fields(
                None, client, "table-test", row["record_id"], row["fields"]
            )
            is None
        )
    assert [call.kwargs["page_token"] for call in read.await_args_list] == [
        None,
        "next-page",
    ]
    assert not client.created


@pytest.mark.parametrize("receipt_mode", ["timeout", "missing_id", "existing"])
async def test_batch_includes_a_confirmed_successor_missing_from_its_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    receipt_mode: str,
) -> None:
    install_plans(
        monkeypatch,
        [
            {"仪器编号": "QC-1-2-010", "维护内容": "清洗溶剂滤头", "周期（月）": 3},
        ],
    )
    row = source("QC-1-2-010", "清洗溶剂滤头")
    client = MemoryBitable([row])
    create = client.create_record

    async def accept_without_receipt(*args: Any, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["retry"] is False
        await create(*args, **kwargs)
        if receipt_mode == "timeout":
            raise ReadTimeout("synthetic lost receipt")
        return {}

    if receipt_mode != "existing":
        monkeypatch.setattr(client, "create_record", accept_without_receipt)
    else:
        await create(
            "table-test",
            {
                "设备编号": "QC-1-2-010",
                "维护内容": "清洗溶剂滤头",
                "是否完成": "否",
                "下次维保时间": schedule._to_ms(date(2026, 12, 16)),
            },
        )
    source_snapshot = [deepcopy(row)]
    assert (
        await schedule.maybe_spawn_next_maintenance(
            None, client, "table-test", source_snapshot
        )
        == 0
    )
    assert source_snapshot[-1] == client.created[0]
    assert len(source_snapshot) == 2
    assert len(client.created) == 1


async def test_unique_plan_supplies_missing_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_plans(monkeypatch, [
        {"仪器编号": "QC-1-2-010", "维护内容": "清洗溶剂滤头", "周期（月）": 3},
    ])
    row = source("QC-1-2-010", "")
    client = MemoryBitable([row])
    await schedule.spawn_next_for_fields(
        None, client, "table-test", row["record_id"], row["fields"]
    )
    assert len(client.created) == 1
    assert client.created[0]["fields"].get("维护内容") == "清洗溶剂滤头"
    assert await schedule.maybe_spawn_next_maintenance(
        None, client, "table-test", deepcopy(client.records)
    ) == 0
    assert len(client.created) == 1


@pytest.mark.parametrize("plans", [
    [{"维护内容": "", "周期（月）": 12}],
    [{"维护内容": "清洗溶剂滤头", "周期（月）": 3},
     {"维护内容": "清洗单向阀", "周期（月）": 3}],
])
async def test_missing_content_does_not_create_blank_or_ambiguous_task(
    monkeypatch: pytest.MonkeyPatch, plans: list[dict[str, Any]]
) -> None:
    install_plans(monkeypatch, [{"仪器编号": "QC-1-2-010", **p} for p in plans])
    row = source("QC-1-2-010", "")
    client = MemoryBitable([row])
    await schedule.spawn_next_for_fields(
        None, client, "table-test", row["record_id"], row["fields"]
    )
    assert client.created == []


async def test_conflicting_cycles_do_not_choose_arbitrary_next_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_plans(monkeypatch, [
        {"仪器编号": "QC-1-2-010", "维护内容": "清洗溶剂滤头", "周期（月）": months}
        for months in (12, 3)
    ])
    row = source("QC-1-2-010", "清洗溶剂滤头")
    client = MemoryBitable([row])
    await schedule.spawn_next_for_fields(
        None, client, "table-test", row["record_id"], row["fields"]
    )
    assert client.created == []
