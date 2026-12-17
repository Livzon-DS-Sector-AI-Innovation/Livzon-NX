"""Spreadsheet price fill: column detection, matching and workbook writing."""

import json
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import unquote
from uuid import uuid4
from zipfile import ZipFile

import pytest
from httpx import AsyncClient
from openpyxl import Workbook, load_workbook
from openpyxl.xml.constants import (
    ARC_CONTENT_TYPES,
    ARC_WORKBOOK,
    ARC_WORKBOOK_RELS,
    XLSM,
    XLSX,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app
from app.modules.procurement import price_table_fill
from app.modules.procurement.models import MaterialPriceRecord
from app.modules.procurement.repository import (
    HistoricalUnitPrice,
    MaterialPriceRepository,
)
from app.platform.identity.deps import get_current_user


@pytest.fixture
def authorized_price_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_user,
        lambda: SimpleNamespace(role="admin", status="active", id=uuid4()),
    )


def build_workbook(
    headers: list[str],
    rows: list[list[object]],
) -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.append(headers)
    for row in rows:
        worksheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def mark_workbook_as_xlsm(content: bytes, *, has_vba_project: bool) -> bytes:
    output = BytesIO()
    with ZipFile(BytesIO(content)) as source, ZipFile(output, "w") as result:
        for name in source.namelist():
            data = source.read(name)
            if name == ARC_CONTENT_TYPES:
                data = data.replace(XLSX.encode(), XLSM.encode())
            result.writestr(name, data)
        if has_vba_project:
            result.writestr("xl/vbaProject.bin", b"inert test placeholder")
    return output.getvalue()


@pytest.mark.anyio
@pytest.mark.usefixtures("authorized_price_fill")
@pytest.mark.parametrize(
    ("uploaded_suffix", "macro_enabled", "has_vba_project"),
    [
        ("xlsx", False, False),
        ("xlsm", True, True),
        ("xlsx", True, True),
        ("xlsm", False, False),
        ("xlsx", True, False),
        ("xlsm", True, False),
    ],
)
async def test_download_preserves_workbook_format_and_reports_actual_writes(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    uploaded_suffix: str,
    macro_enabled: bool,
    has_vba_project: bool,
) -> None:
    source = Workbook()
    source.active.append(["物料编码", "单价"])
    source.active.append(["51069308", "=20+1"])
    source.active.append(["51069308", None])
    source.active.append(["51999999", None])
    source.create_sheet("匹配说明")["A1"] = "原始备注"
    buffer = BytesIO()
    source.save(buffer)
    source.close()
    uploaded = buffer.getvalue()
    if macro_enabled:
        uploaded = mark_workbook_as_xlsm(uploaded, has_vba_project=has_vba_project)

    archives: list[ZipFile] = []

    def track_archive(*args, **kwargs):
        workbook = load_workbook(*args, **kwargs)
        if workbook.vba_archive is not None:
            archives.append(workbook.vba_archive)
        return workbook

    monkeypatch.setattr(price_table_fill, "load_workbook", track_archive)
    response = await client.post(
        "/api/v1/procurement/material-prices/fill",
        files={"file": (f"申购表.{uploaded_suffix}", uploaded)},
    )

    assert response.status_code == 200
    suffix = "xlsm" if macro_enabled else "xlsx"
    mime = (
        "application/vnd.ms-excel.sheet.macroEnabled.12"
        if macro_enabled
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["content-type"] == mime
    assert unquote(response.headers["content-disposition"]).endswith(f"申购表.{suffix}")
    assert response.headers["X-Filled-Count"] == "1"
    with ZipFile(BytesIO(response.content)) as result:
        manifest = result.read(ARC_CONTENT_TYPES)
        assert (XLSM if macro_enabled else XLSX).encode() in manifest
        assert ("xl/vbaProject.bin" in result.namelist()) is has_vba_project
        assert (b"vbaProject.bin" in result.read(ARC_WORKBOOK_RELS)) is has_vba_project
        if has_vba_project:
            with ZipFile(BytesIO(uploaded)) as package:
                assert result.read("xl/vbaProject.bin") == package.read(
                    "xl/vbaProject.bin"
                )
    assert len(archives) == int(macro_enabled)
    assert all(archive.fp is None for archive in archives)

    workbook = load_workbook(BytesIO(response.content))
    assert workbook.active["B2"].value == "=20+1"
    assert workbook.active["B3"].value == 29
    assert workbook.active["B4"].value is None
    assert workbook["匹配说明"]["A1"].value == "原始备注"
    notes = workbook["匹配说明1"]
    assert [notes[f"K{row}"].value for row in range(1, 5)] == [
        "写入结果", "已有单价，保留原值", "已写入", "未匹配，保留原值",
    ]


@pytest.mark.anyio
@pytest.mark.usefixtures("authorized_price_fill")
@pytest.mark.parametrize("endpoint", ["fill/preview", "fill"])
@pytest.mark.parametrize("missing_part", [False, True])
async def test_corrupt_price_workbook_is_rejected_by_both_endpoints(
    client: AsyncClient, endpoint: str, missing_part: bool
) -> None:
    content = b"not a workbook"
    if missing_part:
        output = BytesIO()
        workbook = build_workbook(["物料编码", "单价"], [["51069308", None]])
        with ZipFile(BytesIO(workbook)) as source, ZipFile(output, "w") as result:
            for name in source.namelist():
                if name != ARC_WORKBOOK:
                    result.writestr(name, source.read(name))
        content = output.getvalue()

    response = await client.post(
        f"/api/v1/procurement/material-prices/{endpoint}",
        files={"file": ("损坏.xlsx", content)},
    )

    assert response.status_code == 422
    assert response.json()["message"] == "无法读取 Excel 工作簿"


@pytest.mark.anyio
@pytest.mark.usefixtures("authorized_price_fill")
async def test_preview_can_recover_from_a_cover_sheet_and_download_only_selected_sheet(
    client: AsyncClient,
) -> None:
    workbook = Workbook()
    workbook.active.title = "封面"
    workbook.active["A1"] = "填报说明"
    details = workbook.create_sheet("采购明细")
    details.append(["计量单位", "单价", "物料编码"])
    details.append(["片", None, "51069308"])
    hidden = workbook.create_sheet("隐藏模板")
    hidden.sheet_state = "hidden"
    hidden["B2"] = 88
    output = BytesIO()
    workbook.save(output)
    files = {"file": ("采购表.xlsx", output.getvalue())}
    path = "/api/v1/procurement/material-prices/fill"

    cover = await client.post(f"{path}/preview", files=files)
    assert cover.status_code == 200
    cover_data = cover.json()["data"]
    assert cover_data["mapping"]["sheet_name"] == "封面"
    assert cover_data["sheet_names"] == ["封面", "采购明细"]
    assert cover_data["mapping_issue"]
    assert cover_data["rows"] == []

    selected = await client.post(
        f"{path}/preview", files=files, data={"sheet_name": "采购明细"}
    )
    assert selected.status_code == 200
    preview = selected.json()["data"]
    assert preview["mapping_issue"] is None
    mapping = preview["mapping"]
    assert mapping["sheet_name"] == "采购明细"
    assert mapping["price_column"] == 2
    assert mapping["code_column"] == 3
    assert preview["matched_rows"] == 1

    unconfirmed = dict(mapping)
    unconfirmed.pop("workbook_digest")
    rejected = await client.post(
        path, files=files, data={"mapping": json.dumps(unconfirmed)}
    )
    assert rejected.status_code == 422
    assert "先预览" in rejected.json()["message"]

    downloaded = await client.post(
        path, files=files, data={"mapping": json.dumps(mapping)}
    )
    assert downloaded.status_code == 200
    result = load_workbook(BytesIO(downloaded.content))
    assert result["采购明细"]["B2"].value == 29
    assert result["封面"]["B2"].value is None
    assert result["隐藏模板"]["B2"].value == 88

    # 位置仍合法，但第二列已改作数量，不能沿用旧映射写入。
    details["B1"] = "数量"
    details["D1"] = "单价"
    newer_file = BytesIO()
    workbook.save(newer_file)
    changed = await client.post(
        path,
        files={"file": ("采购表.xlsx", newer_file.getvalue())},
        data={"mapping": json.dumps(mapping), "only_blank": "false"},
    )
    assert changed.status_code == 422
    assert "重新预览" in changed.json()["message"]

    hidden_selection = await client.post(
        f"{path}/preview", files=files, data={"sheet_name": "隐藏模板"}
    )
    assert hidden_selection.status_code == 422


@pytest.mark.anyio
@pytest.mark.usefixtures("authorized_price_fill")
@pytest.mark.parametrize(
    ("patch", "expected"),
    [
        ({"sheet_name": "已改名"}, 422),
        ({"header_row": 9}, 422),
        ({"price_column": 6}, 422),
        ({"price_column": 1}, 422),
        ({"price_column": "无效"}, 400),
        ({"price_column": True}, 400),
    ],
)
async def test_invalid_mapping_is_rejected_before_writing(
    client: AsyncClient, patch: dict[str, object], expected: int
) -> None:
    content = build_workbook(["物料编码", "单价"], [["51069308", None]])
    files = {"file": ("采购表.xlsx", content)}
    mapping = {
        "sheet_name": "Sheet",
        "code_column": 1,
        "price_column": 2,
        "workbook_digest": sha256(content).hexdigest(),
    } | patch
    path = "/api/v1/procurement/material-prices/fill"
    data = {"mapping": json.dumps(mapping)}

    preview = await client.post(f"{path}/preview", files=files, data=data)
    download = await client.post(path, files=files, data=data | {"only_blank": "false"})

    assert preview.status_code == download.status_code == expected
    assert "X-Filled-Count" not in download.headers


@pytest.mark.anyio
@pytest.mark.usefixtures("authorized_price_fill")
async def test_merged_price_cells_are_skipped_even_when_overwriting(
    client: AsyncClient,
) -> None:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.append(["物料编码", "单价"])
    worksheet.append(["51069308", 81])
    worksheet.append(["51069308", None])
    worksheet.append(["51069308", None])
    worksheet.merge_cells("B2:B3")
    buffer = BytesIO()
    workbook.save(buffer)
    files = {"file": ("采购表.xlsx", buffer.getvalue())}
    path = "/api/v1/procurement/material-prices/fill"

    response = await client.post(f"{path}/preview", files=files)
    assert response.status_code == 200
    preview = response.json()["data"]
    assert preview["matched_rows"] == 1
    for row in preview["rows"][:2]:
        assert row["unit_price"] is None
        assert "合并" in row["message"]

    downloaded = await client.post(
        path,
        files=files,
        data={"mapping": json.dumps(preview["mapping"]), "only_blank": "false"},
    )
    assert downloaded.status_code == 200
    assert downloaded.headers["X-Filled-Count"] == "1"
    result = load_workbook(BytesIO(downloaded.content)).active
    assert result["B2"].value == 81
    assert "B2:B3" in result.merged_cells
    assert result["B4"].value == 29


class FakePriceRepository:
    def __init__(self, session=None) -> None:
        self.session = session

    async def latest_prices_by_unit(self, codes):
        mapping = {
            "51069308": {
                "片": HistoricalUnitPrice("隔膜垫,DN15卫生级", Decimal("34.12")),
            },
            "51015318": {
                "片": HistoricalUnitPrice("隔膜垫,DN50/卫生级", Decimal("83.65")),
            },
            # 只有历史价、没有实时入库价的编码
            "51014401": {
                "个": HistoricalUnitPrice("不锈钢法兰球阀", Decimal("40.00")),
            },
        }
        return {code: mapping[code] for code in codes if code in mapping}

    async def find_price_codes_by_name(self, keyword, *, limit=8):
        if "隔膜垫" in keyword:
            return [
                ("51069308", "隔膜垫,DN15卫生级"),
                ("51015318", "隔膜垫,DN50/卫生级"),
            ]
        return []


@pytest.fixture(autouse=True)
def fake_sources(monkeypatch):
    from datetime import date

    from app.modules.procurement.price_live_source import LivePriceRecord

    monkeypatch.setattr(
        price_table_fill,
        "MaterialPriceRepository",
        FakePriceRepository,
    )

    async def fake_live(db, *, material_codes=None, keyword=None, limit=None):
        records = [
            LivePriceRecord(
                material_code="51069308",
                material_name="隔膜垫,DN15卫生级",
                unit="片",
                unit_price=Decimal("29.00"),
                quantity=Decimal("5"),
                amount=Decimal("145.00"),
                supplier_name="衡水兴合",
                department="101-2 车间",
                batch_no="26-101-2/07-08",
                data_date=date(2026, 7, 7),
            )
        ]
        if material_codes:
            records = [r for r in records if r.material_code in material_codes]
        return records

    monkeypatch.setattr(price_table_fill, "list_live_prices", fake_live)


def test_detect_columns_uses_header_keywords():
    content = build_workbook(
        ["序号", "物料编码", "物料名称", "数量", "单价（元）", "备注"],
        [[1, "51069308", "隔膜垫,DN15卫生级", 10, None, ""]],
    )
    workbook = load_workbook(BytesIO(content))
    worksheet = workbook.active
    mapping = price_table_fill.detect_columns(worksheet)
    assert mapping.header_row == 1
    assert mapping.code_column == 2
    assert mapping.name_column == 3
    assert mapping.quantity_column == 4
    assert mapping.price_column == 5
    assert mapping.fillable is True


def test_detect_columns_falls_back_to_data_shape():
    content = build_workbook(
        ["A", "B", "C"],
        [
            ["51069308", "隔膜垫,DN15卫生级", 12.5],
            ["51015318", "隔膜垫,DN50/卫生级", 80],
            ["51014401", "不锈钢法兰球阀", 56.8],
        ],
    )
    workbook = load_workbook(BytesIO(content))
    mapping = price_table_fill.detect_columns(workbook.active)
    # 无表头关键词时：第一列像编码，最长文本列作名称；价格列识别不到
    assert mapping.code_column == 1
    assert mapping.name_column == 2
    assert mapping.fillable is False


@pytest.mark.anyio
async def test_preview_matches_code_name_and_reports_unmatched():
    content = build_workbook(
        ["序号", "物料编码", "物料名称", "单价"],
        [
            [1, "51069308", "隔膜垫,DN15卫生级", None],
            [2, "", "隔膜垫 DN50 卫生级", None],
            [3, "", "完全不存在的东西", None],
        ],
    )
    preview = await price_table_fill.preview_fill(None, content)
    assert len(preview.matches) == 3
    assert preview.mapping.code_column == 2
    assert preview.mapping.price_column == 4
    by_row = {match.row_number: match for match in preview.matches}
    # 编码命中，实时层优先（实时价按台账原值，不加税）
    assert by_row[2].source == "live"
    assert by_row[2].unit_price == Decimal("29.00")
    # 名称模糊命中，历史均价折算含税：83.65 × 1.13
    assert by_row[3].source == "name_fuzzy"
    assert by_row[3].matched_code == "51015318"
    assert by_row[3].unit_price == Decimal("94.5245")
    # 未匹配
    assert by_row[4].source == "unmatched"
    assert by_row[4].unit_price is None


@pytest.mark.anyio
async def test_history_price_without_live_is_taxed():
    """没有实时入库价时回退历史均价，写入的值应为加 13% 税后的含税价。"""
    content = build_workbook(
        ["物料编码", "物料名称", "单价"],
        [["51014401", "不锈钢法兰球阀", None]],
    )
    preview = await price_table_fill.preview_fill(None, content)
    assert len(preview.matches) == 1
    match = preview.matches[0]
    assert match.source == "history"
    # 40.00 × 1.13
    assert match.unit_price == Decimal("45.2000")


@pytest.mark.anyio
@pytest.mark.parametrize("reverse", [False, True])
async def test_preview_and_download_skip_unresolved_material_identities(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    reverse: bool,
) -> None:
    async def get_admin() -> SimpleNamespace:
        return SimpleNamespace(role="admin", status="active", id=uuid4())

    async def find_price_codes_by_name(self, keyword, *, limit=8):
        if keyword == "同名配件":
            candidates = [
                ("51000001", "同名配件"),
                ("51000002", "同名配件"),
            ]
            if reverse:
                candidates.reverse()
            return candidates[:limit]
        return await original_search(self, keyword, limit=limit)

    original_search = FakePriceRepository.find_price_codes_by_name
    monkeypatch.setattr(
        FakePriceRepository, "find_price_codes_by_name", find_price_codes_by_name
    )
    monkeypatch.setitem(app.dependency_overrides, get_current_user, get_admin)
    content = build_workbook(
        ["物料编码", "物料名称", "单价"],
        [
            ["51999999", "隔膜垫 DN50 卫生级", None],
            ["", "同名配件", 19.5],
            ["51069308", "隔膜垫,DN15卫生级", None],
        ],
    )
    files = {"file": ("prices.xlsx", content)}
    path = "/api/v1/procurement/material-prices/fill"
    preview_response = await client.post(f"{path}/preview", files=files)
    download_response = await client.post(
        path, files=files, data={"only_blank": "false"}
    )

    assert preview_response.status_code == download_response.status_code == 200
    preview = preview_response.json()["data"]
    assert preview["matched_rows"] == 1
    assert preview["unmatched_rows"] == 2
    unknown, ambiguous, known = preview["rows"]
    assert unknown["material_code"] == "51999999"
    assert unknown["message"] == "物料编码无可用价格，请核对物料编码"
    assert ambiguous["message"] == "物料名称匹配到多个编码，请填写物料编码"
    for row in (unknown, ambiguous):
        assert row["source"] == "unmatched"
        assert row["matched_code"] is None
        assert row["unit_price"] is None
    assert known["source"] == "live"

    assert download_response.headers["X-Filled-Count"] == "1"
    workbook = load_workbook(BytesIO(download_response.content))
    assert workbook.active["C2"].value is None
    assert workbook.active["C3"].value == 19.5
    assert workbook.active["C4"].value == 29.0
    notes = workbook["匹配说明"]
    assert notes["H2"].value == unknown["message"]
    assert notes["H3"].value == ambiguous["message"]


@pytest.mark.anyio
async def test_name_lookup_that_exceeds_candidate_limit_does_not_fill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def find_price_codes_by_name(self, keyword, *, limit=8):
        candidates = [("51000001", keyword)]
        candidates.extend(
            (f"510000{number:02}", f"{keyword}{number}") for number in range(2, 9)
        )
        # 编码排序后的第九条，名称相同，前八条记录无法证明首位唯一。
        candidates.append(("51000009", keyword))
        return candidates[:limit]

    monkeypatch.setattr(
        FakePriceRepository, "find_price_codes_by_name", find_price_codes_by_name
    )
    content = build_workbook(["物料名称", "单价"], [["同名配件", None]])

    preview = await price_table_fill.preview_fill(None, content)
    (match,) = preview.matches

    assert match.source == "unmatched"
    assert match.unit_price is None
    assert "请填写物料编码" in match.message


@pytest.mark.anyio
async def test_preview_and_download_only_use_prices_for_the_workbook_unit(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_user,
        lambda: SimpleNamespace(role="admin", status="active", id=uuid4()),
    )
    monkeypatch.setattr(
        price_table_fill, "MaterialPriceRepository", MaterialPriceRepository
    )
    code, name = "51069308", "单位回归隔膜垫"
    for unit, year, price in [
        ("盒", 2024, "80"),
        (" 盒 ", 2024, "100"),
        ("盒", 2023, "400"),
        ("片", 2025, "22"),
        ("", 2025, "999"),
    ]:
        db_session.add(
            MaterialPriceRecord(
                row_key=uuid4().hex,
                material_code=code,
                material_name=name,
                unit=unit,
                data_year=year,
                unit_price=Decimal(price),
            )
        )
    await db_session.flush()
    content = build_workbook(
        ["物料编码", "物料名称", "计量单位", "单价"],
        [
            [code, name, "盒", None],
            ["", name, "盒", None],
            [code, name, "片", None],
            ["", name, "片", None],
            [code, name, "", None],
            [code, name, "箱", 44.0],
        ],
    )
    files = {"file": ("prices.xlsx", content)}
    path = "/api/v1/procurement/material-prices/fill"
    # 旧客户端回传的映射不带 unit_column，仍应识别单位。
    legacy_mapping = json.dumps(
        {
            "sheet_name": "Sheet",
            "header_row": None,
            "code_column": "1",
            "name_column": 2,
            "price_column": 4,
        }
    )
    response = await client.post(
        f"{path}/preview", files=files, data={"mapping": legacy_mapping}
    )
    assert response.status_code == 200
    preview = response.json()["data"]
    assert preview["matched_rows"] == 4
    assert preview["mapping"]["unit_column"] == 3
    box, named_box, piece, named_piece, missing, incompatible = preview["rows"]
    matched = (box, named_box, piece, named_piece)
    assert [row["source"] for row in matched] == [
        "history",
        "name_fuzzy",
        "live",
        "name_fuzzy",
    ]
    assert [Decimal(row["unit_price"]) for row in matched] == [
        # 历史推荐口径：近 3 年（2022-2024）最高价 400×1.13 含税
        Decimal("452.0"),
        Decimal("452.0"),
        Decimal("29"),
        Decimal("29"),
    ]
    assert box["material_unit"] == box["unit"] == "盒"
    assert missing["unit_price"] is None and "填写" in missing["message"]
    assert incompatible["unit_price"] is None and "同单位" in incompatible["message"]

    download = await client.post(
        path,
        files=files,
        data={"mapping": json.dumps(preview["mapping"]), "only_blank": "false"},
    )
    assert download.status_code == 200
    assert download.headers["X-Filled-Count"] == "4"
    workbook = load_workbook(BytesIO(download.content))
    written = [cell.value for cell in workbook.active["D"][1:]]
    assert written == [452.0, 452.0, 29, 29, None, 44]
    notes = workbook["匹配说明"]
    assert notes["I2"].value == notes["J2"].value == "盒"
    assert notes["I7"].value == "箱"
    assert notes["J7"].value is None


@pytest.mark.anyio
async def test_multiple_unit_headers_require_an_explicit_mapping() -> None:
    content = build_workbook(
        ["物料编码", "单位", "采购单位", "单价"],
        [["51069308", "盒", "片", None]],
    )
    preview = await price_table_fill.preview_fill(None, content)
    (ambiguous,) = preview.matches
    assert ambiguous.unit_price is None
    assert "指定单位列" in ambiguous.message
    assert preview.mapping.unit_column is None

    for unit_column, expected in [(2, None), (3, Decimal("29"))]:
        selected = await price_table_fill.preview_fill(
            None,
            content,
            mapping=price_table_fill.ColumnMapping(
                "Sheet", 1, 1, None, 4, unit_column=unit_column
            ),
        )
        assert selected.matches[0].unit_price == expected

    for unit_column in (4, 5):
        with pytest.raises(AppException) as exc:
            await price_table_fill.preview_fill(
                None,
                content,
                mapping=price_table_fill.ColumnMapping(
                    "Sheet", 1, 1, None, 4, unit_column=unit_column
                ),
            )
        assert exc.value.status_code == 422


@pytest.mark.anyio
async def test_fill_workbook_only_writes_blank_and_keeps_structure():
    content = build_workbook(
        ["序号", "物料编码", "物料名称", "单价", "备注"],
        [
            [1, "51069308", "隔膜垫,DN15卫生级", None, "保留我"],
            [2, "51069308", "隔膜垫,DN15卫生级", 99.5, "已有价"],
        ],
    )
    preview = await price_table_fill.preview_fill(None, content)
    output, written = price_table_fill.fill_workbook(
        content,
        mapping=preview.mapping,
        matches=preview.matches,
        only_blank=True,
    )
    assert written == 1
    workbook = load_workbook(BytesIO(output))
    worksheet = workbook.active
    assert workbook.sheetnames == ["Sheet", "匹配说明"]
    # 空白单元格被填入实时价
    assert worksheet.cell(row=2, column=4).value == 29.0
    # 已有价格不被覆盖
    assert worksheet.cell(row=3, column=4).value == 99.5
    # 其他列保持原样
    assert worksheet.cell(row=2, column=5).value == "保留我"
    note = workbook["匹配说明"]
    assert note.cell(row=1, column=1).value == "行号"
    assert note.cell(row=2, column=6).value == 29.0


@pytest.mark.anyio
async def test_fill_workbook_can_overwrite_when_requested():
    content = build_workbook(
        ["物料编码", "单价"],
        [["51069308", 99.5]],
    )
    preview = await price_table_fill.preview_fill(None, content)
    output, written = price_table_fill.fill_workbook(
        content,
        mapping=preview.mapping,
        matches=preview.matches,
        only_blank=False,
    )
    assert written == 1
    worksheet = load_workbook(BytesIO(output)).active
    assert worksheet.cell(row=2, column=2).value == 29.0


def test_fill_workbook_rejects_missing_price_column():
    content = build_workbook(["物料编码", "数量"], [["51069308", 1]])
    mapping = price_table_fill.detect_columns(
        load_workbook(BytesIO(content)).active
    )
    with pytest.raises(ValueError):
        price_table_fill.fill_workbook(
            content,
            mapping=mapping,
            matches=[],
        )
