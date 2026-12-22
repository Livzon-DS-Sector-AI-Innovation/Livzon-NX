from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.modules.energy import ledger_api
from app.modules.energy.ledger_entry import read_entries
from app.modules.energy.ledger_models import EnergyReading, EnergyUsageFact
from app.modules.energy.ledger_schemas import (
    MeterDefinition,
    MeterWrite,
    RuleDefinition,
    RuleTerm,
    RuleWrite,
)
from app.modules.energy.ledger_service import EnergyLedgerService, affected_dates
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from tests.modules.energy.workbook_fixtures import seed_meter, seed_rule


@pytest.mark.asyncio
async def test_workbook_uses_october_relationships_with_legacy_config(db_session):
    service = EnergyLedgerService(db_session)
    day = date(2096, 12, 30)
    month_end = date(2096, 12, 31)
    next_month = date(2097, 1, 1)
    meter = await seed_meter(
        service,
        MeterWrite(
            definition=MeterDefinition(
                code="october_filter",
                name="开发验证·202过滤(月底抄表)",
                category="drinking_water",
                area="202",
                unit="m³",
                source_sheet="饮用水码",
                source_column=6,
                frequency="monthly",
                active_from=day,
            )
        ),
    )
    await seed_rule(
        service,
        RuleWrite(
            definition=RuleDefinition(
                code="october_filter_usage",
                name="饮用水量·202过滤(月底抄表)",
                category="drinking_water",
                unit="m³",
                source_sheet="饮用水量",
                source_column=8,
                frequency="monthly",
                terms=[RuleTerm(metric_key="point:october_filter")],
                active_from=day,
            )
        ),
    )
    for reading_date, value in ((day, 100), (month_end, 110), (next_month, 125)):
        db_session.add(
            EnergyReading(
                id=uuid4(),
                point_id=meter.id,
                task_id=uuid4(),
                reading_date=reading_date,
                value=Decimal(value),
                version=1,
            )
        )

    chilled_rules = []
    for column, label in (
        (6, "103一车间7°"),
        (8, "103二车间7°"),
        (10, "103车间(7°三号管道)"),
        (12, "新北江提炼7°(夏季使用冰水、冬季使用循环水)"),
        (14, "新北江发酵7°"),
    ):
        point = await seed_meter(
            service,
            MeterWrite(
                definition=MeterDefinition(
                    code=f"october_chilled_point_{column}",
                    name=label,
                    category="chilled_water",
                    area=label,
                    unit="m³",
                    source_sheet="冰水码",
                    source_column=column,
                    temperature="7℃",
                    active_from=day,
                )
            ),
        )
        for reading_date, value in ((day, 100), (month_end, 100 + column)):
            db_session.add(
                EnergyReading(
                    id=uuid4(),
                    point_id=point.id,
                    task_id=uuid4(),
                    reading_date=reading_date,
                    value=Decimal(value),
                    version=1,
                )
            )
        child = await seed_rule(
            service,
            RuleWrite(
                definition=RuleDefinition(
                    code=f"october_chilled_usage_{column}",
                    name=f"冰水量·{label}",
                    category="chilled_water",
                    unit="m³",
                    source_sheet="冰水量",
                    source_column=column,
                    temperature="7℃",
                    terms=[RuleTerm(metric_key=f"point:{point.definition.code}")],
                    active_from=day,
                )
            ),
        )
        chilled_rules.append(RuleTerm(metric_key=f"rule:{child.definition.code}"))
    total = await seed_rule(
        service,
        RuleWrite(
            definition=RuleDefinition(
                code="october_chilled_total",
                name="冰水量·7℃冰水总量",
                category="chilled_water",
                unit="m³",
                source_sheet="冰水量",
                source_column=2,
                temperature="7℃",
                terms=chilled_rules[:-1],
                active_from=day,
            )
        ),
    )
    db_session.add(
        EnergyUsageFact(
            id=uuid4(),
            metric_key=f"rule:{total.definition.code}",
            usage_date=day,
            definition=total.definition.model_dump(mode="json"),
            calculated_value=Decimal(36),
            effective_value=Decimal(36),
            status="complete",
            provenance={"calculation_policy": "same-day-formulas-v2-source-review"},
        )
    )
    await db_session.flush()

    app = FastAPI()
    app.include_router(ledger_api.router)
    app.dependency_overrides[ledger_api.ledger_service] = lambda: EnergyLedgerService(
        db_session
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for dataset, column, day_number, status, value in (
            ("饮用水码", "6", 1, "missing_reading", None),
            ("饮用水码", "6", 30, "complete", Decimal(100)),
            ("饮用水量", "8", 29, "missing_dependency", None),
            ("饮用水量", "8", 30, "complete", Decimal(10)),
            ("饮用水量", "8", 31, "complete", Decimal(15)),
            ("冰水量", "2", 30, "complete", Decimal(50)),
        ):
            response = await client.get(
                "/reporting/workbook",
                params={"year": 2096, "month": 12, "dataset": dataset},
            )
            assert response.status_code == 200
            cell = response.json()["data"]["rows"][day_number - 1]["cells"][column]
            assert cell["status"] == status
            actual = Decimal(cell["value"]) if cell["value"] is not None else None
            assert actual == value

    assert affected_dates(next_month, meter.definition) == {month_end, next_month}


@pytest.mark.asyncio
async def test_october_fallback_layout_excludes_legacy_columns(db_session):
    service = EnergyLedgerService(db_session)
    day = date(2096, 12, 1)
    for column, name in ((11, "201-2车间"), (21, "开发验证·固废站主管")):
        await seed_meter(
            service,
            MeterWrite(
                definition=MeterDefinition(
                    code=f"circulation_{column}",
                    name=name,
                    category="circulating_water",
                    area=name,
                    unit="m³",
                    source_sheet="循环水码",
                    source_column=column,
                    active_from=day,
                )
            ),
        )
    await seed_meter(
        service,
        MeterWrite(
            definition=MeterDefinition(
                code="steam_drying_f",
                name="102-2车间(色氨酸烘干和去甲使用)",
                category="steam",
                area="102-2",
                unit="t",
                source_sheet="蒸汽码",
                source_column=6,
                active_from=day,
            )
        ),
    )
    air_meter = await seed_meter(
        service,
        MeterWrite(
            definition=MeterDefinition(
                code="workshop_air_meter",
                name="102车间",
                category="air",
                area="102",
                unit="m³",
                source_sheet="空气码",
                source_column=3,
                active_from=day,
            )
        ),
    )
    for reading_date, value in ((day, 50), (date(2096, 12, 2), 70)):
        db_session.add(
            EnergyReading(
                point_id=air_meter.id,
                task_id=uuid4(),
                reading_date=reading_date,
                value=Decimal(value),
                version=1,
            )
        )
    await seed_rule(
        service,
        RuleWrite(
            definition=RuleDefinition(
                code="air_usage",
                name="空气量·102车间",
                category="air",
                unit="m³",
                source_sheet="空气量",
                source_column=4,
                terms=[RuleTerm(metric_key="point:workshop_air_meter")],
                active_from=day,
            )
        ),
    )
    for code, name, sheet, column in (
        ("old_air_e", "102-1车间·压缩空气", "102-1车间", 5),
        ("old_air_f", "开发验证·102-1车间·压缩空气", "", None),
        ("new_air_f", "102-1车间·压缩空气", "102-1车间", 6),
    ):
        rule = await seed_rule(
            service,
            RuleWrite(
                definition=RuleDefinition(
                    code=code,
                    name=name,
                    category="air",
                    unit="历史单位" if not sheet else "m³",
                    source_sheet=sheet,
                    source_column=column,
                    workshop="102-1车间",
                    terms=[RuleTerm(metric_key="rule:air_usage")],
                    active_from=day,
                )
            ),
        )
        if not sheet:
            legacy_fact = EnergyUsageFact(
                id=uuid4(),
                metric_key=f"rule:{code}",
                usage_date=day,
                definition=rule.definition.model_dump(mode="json"),
                status="missing_dependency",
                provenance={},
            )
            db_session.add(legacy_fact)
    await db_session.flush()

    app = FastAPI()
    app.include_router(ledger_api.router)
    app.dependency_overrides[ledger_api.ledger_service] = lambda: EnergyLedgerService(
        db_session
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/reporting/workbook",
            params={"year": 2096, "month": 12, "dataset": "102-1车间"},
        )
        assert response.status_code == 200
        workbook = response.json()["data"]
        assert {
            c["key"]: c["label"].rsplit("·", 1)[-1] for c in workbook["columns"]
        } == {
            "2": "饮用水",
            "3": "电",
            "4": "蒸汽",
            "5": "大罐数量",
            "6": "压缩空气",
            "7": "循环水",
        }
        air_cell = workbook["rows"][0]["cells"]["6"]
        assert air_cell["status"] == "complete"
        assert Decimal(air_cell["value"]) == 20
        assert workbook["rows"][0]["cells"]["7"]["status"] == "unconfigured"

    readings = await read_entries(service, day, "循环水码")
    assert [item.name for item in readings.items] == ["201-2车间"]
    workbook_service = EnergyWorkbookService(service)
    report = await workbook_service.report(2096, 12, "循环水码")
    assert [column.key for column in report.columns] == [str(i) for i in range(2, 12)]
    air = [
        row for row in await service.rules() if row.definition.workshop == "102-1车间"
    ]
    assert len(air) == 1
    assert air[0].definition.source_sheet == "102-1车间"
    assert air[0].definition.source_column == 6
    steam = await read_entries(service, day, "蒸汽码")
    assert [item.name for item in steam.items] == ["102-2车间(色氨酸烘干使用)"]
