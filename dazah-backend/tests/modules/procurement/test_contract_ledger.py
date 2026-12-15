"""合同台账：表头识别、日期和页面绑定。"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from app.modules.procurement.contract_ledger import (
    SYNC_LEASE,
    _sync_lease_expired,
    appended_row_number,
    build_ledger_append_values,
    choose_ledger_write_sheet,
    header_mapping,
    match_ledger_delete_row,
    parse_ledger_grid,
    parse_signed_date,
    sheet_has_ledger_header,
    sheet_rows_from_find,
)
from app.platform.identity.page_policy import PAGE_API_BINDINGS
from app.platform.integrations.feishu.sheets import (
    normalize_value_grid,
    workbook_sheet_records,
)


def test_parse_signed_date_accepts_sheet_formats() -> None:
    assert parse_signed_date("2023/12/29") == date(2023, 12, 29)
    assert parse_signed_date("2023.01.01") == date(2023, 1, 1)
    assert parse_signed_date("2022.12.12") == date(2022, 12, 12)
    assert parse_signed_date("") is None
    assert parse_signed_date("2022.13.40") is None


def test_parse_ledger_grid_reads_current_and_titled_sheets() -> None:
    current = parse_ledger_grid(
        sheet_id="4FgFFt",
        sheet_name="2024年至今",
        grid=[
            [
                "序号",
                "签订日期",
                "合同名称",
                "合同对象",
                "合同号",
                "合同总价",
                "合同列不含税金额",
                "合同对象纳税人识别号",
                "签订人",
                "备注",
                "",
                "",
                "",
                "税率",
            ],
            [
                "4",
                "2023/12/29",
                "七水硫酸锌",
                "邯郸市多元化工有限公司",
                "LZNX20231229-P1716",
                "￥94,000.00",
                "￥83,185.84",
                "",
                "平祥伟",
                "",
                "",
                "",
                "",
                "0.1300",
            ],
            ["", "", "", "", "", "", "", "", "", "", "", "", "", ""],
        ],
    )
    assert len(current) == 1
    assert current[0].year == 2023
    assert current[0].month == 12
    assert current[0].signer == "平祥伟"
    assert current[0].tax_rate == "0.1300"
    assert current[0].source_row == 2

    titled = parse_ledger_grid(
        sheet_id="1jGamG",
        sheet_name="22年11月",
        grid=[
            ["丽珠集团（宁夏）制药有限公司合同登记表"],
            [
                "序号",
                "签订日期",
                "合同名称",
                "合同对象",
                "合同号",
                "合同总价",
                "不含税金额",
                "合同对象纳税人识别号",
                "备注",
            ],
            [
                "1",
                "2022.11.01",
                "活性炭767",
                "浙江杭木活性炭有限公司",
                "LZNX20221101-L1161",
                "648000",
                "573451.33",
                "",
                "",
            ],
        ],
    )
    assert titled[0].contract_name == "活性炭767"
    assert titled[0].amount_excluding_tax == "573451.33"
    assert titled[0].signer == ""
    assert titled[0].year == 2022
    assert titled[0].month == 11
    assert sheet_has_ledger_header(
        [
            ["丽珠集团（宁夏）制药有限公司合同登记表"],
            ["序号", "签订日期", "合同名称"],
        ]
    )
    assert header_mapping([["标题"], ["备注"]]) is None


def test_new_contract_row_follows_the_sheet_header() -> None:
    values = build_ledger_append_values(
        [
            [
                "序号",
                "签订日期",
                "合同名称",
                "合同对象",
                "合同号",
                "合同总价",
                "合同列不含税金额",
                "合同对象纳税人识别号",
                "签订人",
                "备注",
                "",
                "",
                "",
                "税率",
            ]
        ],
        signed_on=date(2026, 12, 14),
        contract_name="黄豆饼粉",
        counterparty="河南正信生物科技有限公司",
        contract_number="LZNX20261214-P0002",
        total_amount=Decimal("113"),
        amount_excluding_tax=Decimal("100"),
        taxpayer_id="91640000",
        signer="",
        remark="",
        tax_rate=Decimal("13"),
    )
    assert values is not None
    assert values[0] == ""
    assert values[1] == "2026/12/14"
    assert values[2] == "黄豆饼粉"
    assert values[4] == "LZNX20261214-P0002"
    assert values[5] == "￥113.00"
    assert values[7] == "91640000"
    assert values[13] == "0.1300"
    sheets = [
        {"sheet_id": "span", "sheet_name": "20年9月-22年9月", "recognized": True},
        {"sheet_id": "nov", "sheet_name": "22年11月", "recognized": True},
        {"sheet_id": "dec", "sheet_name": "22年12月", "recognized": True},
        {"sheet_id": "year23", "sheet_name": "23年01-12月", "recognized": True},
        {"sheet_id": "current", "sheet_name": "2024年至今", "recognized": True},
    ]

    def sheet_for(signed_on: date | None = None) -> str:
        chosen = choose_ledger_write_sheet(sheets, signed_on)
        assert chosen is not None
        return str(chosen["sheet_id"])

    assert sheet_for() == "current"
    assert sheet_for(date(2026, 12, 14)) == "current"
    assert sheet_for(date(2023, 6, 1)) == "year23"
    assert sheet_for(date(2022, 12, 1)) == "dec"
    assert sheet_for(date(2022, 11, 1)) == "nov"
    assert sheet_for(date(2022, 5, 1)) == "span"


def test_delete_target_uses_the_recorded_row_when_duplicates_exist() -> None:
    header = [["序号", "签订日期", "合同名称", "合同对象", "合同号"]]
    first = ["1", "2026/01/01", "黄豆饼粉", "供应商甲", "HT-1"]
    second = ["2", "2026/02/01", "黄豆饼粉", "供应商甲", "HT-1"]
    same = match_ledger_delete_row(
        header,
        [(2, first), (3, second)],
        contract_number="HT-1",
        contract_name="黄豆饼粉",
        signed_on_text="2026/02/01",
        counterparty="供应商甲",
        source_row=3,
    )
    assert same.sheet_row == 3
    assert not same.ambiguous
    missing = match_ledger_delete_row(
        header,
        [(2, first)],
        contract_number="HT-9",
        contract_name="不存在",
        signed_on_text="2026/01/01",
        counterparty="",
        source_row=2,
    )
    assert missing.sheet_row is None
    assert not missing.ambiguous
    ambiguous = match_ledger_delete_row(
        header,
        [(2, first), (3, second)],
        contract_number="HT-1",
        contract_name="黄豆饼粉",
        signed_on_text="",
        counterparty="供应商甲",
        source_row=99,
    )
    assert ambiguous.sheet_row is None
    assert ambiguous.ambiguous
    assert (
        appended_row_number({"updates": {"updatedRange": "4FgFFt!A3325:N3325"}}) == 3325
    )
    assert sheet_rows_from_find(
        {"find_result": {"matched_cells": ["E12", "E12", "C40"]}}
    ) == [12, 40]


def test_sheet_lookup_and_append_range_edges() -> None:
    from app.modules.procurement.contract_ledger import (
        _same_ledger_row,
        _sheet_row_count,
        appended_row_number,
        sheet_rows_from_find,
    )

    assert _sheet_row_count([{"sheet_id": "a", "row_count": "4"}], "a") == 4
    assert (
        _sheet_row_count(
            ["skip", {"sheet_id": "a", "row_count": "bad"}],
            "a",
        )
        == 0
    )
    assert _sheet_row_count([], "missing") == 0
    assert appended_row_number({}) is None
    assert appended_row_number({"tableRange": "not-a-range"}) is None
    assert sheet_rows_from_find({"matched_cells": ["E4", "bad"]}) == [4]
    header = [["序号", "签订日期", "合同名称", "合同对象", "合同号"]]
    mapping = header_mapping(header)
    assert mapping is not None
    located = mapping[1]
    assert not _same_ledger_row(
        ["1", "2024/01/01", "别的", "供应商", "HT-9"],
        located,
        contract_number="",
        contract_name="黄豆",
        signed_on_text="",
        counterparty="",
    )
    assert not _same_ledger_row(
        ["1", "2024/01/01", "黄豆", "供应商", "HT-1"],
        located,
        contract_number="HT-1",
        contract_name="黄豆",
        signed_on_text="2024/01/01",
        counterparty="别人",
    )
    only = match_ledger_delete_row(
        header,
        [(2, ["1", "2024/01/01", "黄豆", "供应商", "HT-1"])],
        contract_number="HT-1",
        contract_name="黄豆",
        signed_on_text="2024/01/01",
        counterparty="供应商",
        source_row=9,
    )
    assert only.sheet_row == 2
    assert (
        match_ledger_delete_row(
            [["不是表头"]],
            [],
            contract_number="HT-1",
            contract_name="黄豆",
            signed_on_text="",
            counterparty="",
            source_row=2,
        ).sheet_row
        is None
    )


def test_stale_sync_is_no_longer_in_progress() -> None:
    fresh = SimpleNamespace(
        sync_status="syncing",
        sync_started_at=datetime.now(UTC),
    )
    stale = SimpleNamespace(
        sync_status="syncing",
        sync_started_at=datetime.now(UTC) - SYNC_LEASE - timedelta(seconds=1),
    )
    finished = SimpleNamespace(sync_status="success", sync_started_at=None)
    assert not _sync_lease_expired(fresh)
    assert _sync_lease_expired(stale)
    assert not _sync_lease_expired(finished)


def test_workbook_meta_keeps_every_visible_sheet() -> None:
    title, sheets = workbook_sheet_records(
        {
            "properties": {"title": "丽珠（宁夏）采购合同登记表"},
            "sheets": [
                {
                    "sheetId": "4FgFFt",
                    "title": "2024年至今",
                    "rowCount": 3324,
                    "columnCount": 17,
                },
                {
                    "sheetId": "hidden",
                    "title": "隐藏",
                    "hidden": True,
                    "rowCount": 10,
                    "columnCount": 9,
                },
                {
                    "sheetId": "3wRGck",
                    "title": "23年01-12月",
                    "rowCount": 1430,
                    "columnCount": 16,
                },
            ],
        }
    )
    assert title == "丽珠（宁夏）采购合同登记表"
    assert [item["title"] for item in sheets] == ["2024年至今", "23年01-12月"]
    grid = normalize_value_grid(
        {"valueRange": {"values": [["合同名称", None], ["黄豆饼粉", "公司"]]}}
    )
    assert grid == [["合同名称", ""], ["黄豆饼粉", "公司"]]


def test_contract_ledger_routes_use_settings_and_summary_pages() -> None:
    bindings = {(item.method, item.route_path): item for item in PAGE_API_BINDINGS}
    listing = bindings[("GET", "/api/v1/procurement/contract-ledger")]
    assert listing.page_keys == ("purchasing:contract-summary",)
    deleting = bindings[("DELETE", "/api/v1/procurement/contract-ledger/{row_id}")]
    assert deleting.page_keys == ("purchasing:contract-summary",)
    assert deleting.sensitive_action == "delete"
    assert listing.scope_adapter == "not_applicable"
    saving = bindings[("PUT", "/api/v1/procurement/contract-ledger-config")]
    assert saving.page_keys == ("purchasing:settings",)
    generated = bindings[("GET", "/api/v1/procurement/contracts")]
    assert generated.scope_adapter == "procurement.contract_category"
