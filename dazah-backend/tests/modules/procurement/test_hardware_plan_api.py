"""五金月计划库存核对接口：上传校验、汇总响应、业务错误码与结果下载。"""

import io
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import openpyxl
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app
from app.modules.procurement import api
from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)
from app.modules.procurement.schemas import (
    HardwarePlanCheckResult,
    HardwarePlanGroupRow,
    HardwarePlanRecognizedBy,
    HardwarePlanStockLocation,
    HardwarePlanStockStatus,
)

CHECK_PATH = "/api/v1/procurement/hardware-plan/check"
RESULT_PATH = "/api/v1/procurement/hardware-plan/result"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
async def plan_http():
    test_app = FastAPI(exception_handlers=app.exception_handlers)
    test_app.include_router(api.router, prefix="/api/v1/procurement")
    test_app.dependency_overrides[get_db] = lambda: None
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        yield client


def _xlsx_bytes() -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["物料编码", "物料描述", "数量"])
    sheet.append([51019228, "机封,109-18", 5])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _result() -> HardwarePlanCheckResult:
    return HardwarePlanCheckResult(
        file_name="plan.xlsx",
        sheet_name="Sheet",
        title="",
        period=None,
        recognized_by=HardwarePlanRecognizedBy.RULE,
        rows=[
            HardwarePlanGroupRow(
                material_code="51019228",
                material_name="机封,109-18",
                specs=["109-18"],
                unit="套",
                requested_quantity=Decimal("5"),
                departments=["污水处理车间"],
                row_numbers=[2],
                stock_locations=[
                    HardwarePlanStockLocation(
                        location="五金", quantity=Decimal("3"), unit="套"
                    )
                ],
                stock_total=Decimal("3"),
                stock_unit="套",
                stock_status=HardwarePlanStockStatus.PARTIAL,
                suggested_purchase=Decimal("2"),
                stock_remark="有库存：五金 3套；库存不足，建议采购 2套",
                matched_code="51019228",
                match_type="code",
            )
        ],
        total_rows=1,
        group_count=1,
        enough_groups=0,
        partial_groups=1,
        no_stock_groups=0,
        unit_mismatch_groups=0,
        unverified_groups=0,
        stock_synced_at=datetime(2026, 11, 30, 0, 18, tzinfo=UTC),
        unsynced_locations=[],
    )


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    result: HardwarePlanCheckResult | None = None,
    workbook: bytes | None = None,
    error: Exception | None = None,
) -> AsyncMock:
    if error is not None:
        fake = AsyncMock(return_value=None, side_effect=error)
    else:
        fake = AsyncMock(return_value=workbook if workbook is not None else result)
    monkeypatch.setattr(api, "check_hardware_plan", fake)
    monkeypatch.setattr(api, "render_hardware_plan_workbook", fake)
    return fake


async def test_check_returns_grouped_result(
    plan_http: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = _xlsx_bytes()
    fake = _install(monkeypatch, result=_result())

    response = await plan_http.post(
        CHECK_PATH, files={"file": ("plan.xlsx", content, XLSX_MIME)}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["file_name"] == "plan.xlsx"
    assert data["recognized_by"] == "rule"
    assert data["total_rows"] == 1
    assert data["group_count"] == 1
    assert data["partial_groups"] == 1
    assert data["stock_synced_at"] == "2026-11-30T00:18:00Z"
    group = data["rows"][0]
    assert group["material_code"] == "51019228"
    assert group["departments"] == ["污水处理车间"]
    assert group["requested_quantity"] == "5"
    assert group["stock_status"] == "partial"
    assert group["suggested_purchase"] == "2"
    assert group["stock_remark"] == "有库存：五金 3套；库存不足，建议采购 2套"
    # 文件内容原样、文件名和扩展名一起交给核对服务
    fake.assert_awaited_once()
    kwargs = fake.await_args.kwargs
    assert kwargs["content"] == content
    assert kwargs["extension"] == ".xlsx"
    assert kwargs["file_name"] == "plan.xlsx"


async def test_result_download_returns_the_workbook(
    plan_http: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    workbook = _xlsx_bytes()
    render = AsyncMock(return_value=(workbook, "核对_plan.xlsx"))
    monkeypatch.setattr(api, "render_hardware_plan_workbook", render)

    response = await plan_http.post(
        RESULT_PATH, files={"file": ("plan.xlsx", _xlsx_bytes(), XLSX_MIME)}
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "attachment" in response.headers["content-disposition"]
    assert response.content == workbook
    render.assert_awaited_once()


async def test_check_rejects_unsupported_type_mismatched_content_and_empty_file(
    plan_http: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _install(monkeypatch, result=_result())

    wrong_type = await plan_http.post(
        CHECK_PATH, files={"file": ("plan.csv", b"a,b", "text/csv")}
    )
    mismatched = await plan_http.post(
        CHECK_PATH, files={"file": ("plan.xlsx", b"plain text", XLSX_MIME)}
    )
    empty = await plan_http.post(
        CHECK_PATH, files={"file": ("plan.xlsx", b"", XLSX_MIME)}
    )

    assert wrong_type.status_code == 400
    assert mismatched.status_code == 400
    assert empty.status_code == 400
    fake.assert_not_awaited()


async def test_endpoints_reject_oversized_files(
    plan_http: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, result=_result())
    monkeypatch.setattr(api, "HARDWARE_PLAN_MAX_UPLOAD_BYTES", 16)

    too_big = await plan_http.post(
        CHECK_PATH, files={"file": ("plan.xlsx", _xlsx_bytes(), XLSX_MIME)}
    )
    too_big_download = await plan_http.post(
        RESULT_PATH, files={"file": ("plan.xlsx", _xlsx_bytes(), XLSX_MIME)}
    )

    assert too_big.status_code == 413
    assert too_big_download.status_code == 413


@pytest.mark.parametrize(
    ("status", "code", "message"),
    [
        (
            503,
            ProcurementErrorCode.HARDWARE_STOCK_NOT_SYNCED,
            "仓储五金库存尚未同步，请先在仓储模块完成五金库存同步",
        ),
        (
            422,
            ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED,
            "无法识别表格结构，请检查表头是否包含物料编码、物料描述和数量",
        ),
        (
            503,
            ProcurementErrorCode.HARDWARE_PLAN_AI_UNAVAILABLE,
            "AI 服务尚未配置，无法识别该表格的表头",
        ),
        (422, ProcurementErrorCode.INVALID_TABLE, "无法读取五金计划表格"),
    ],
)
@pytest.mark.parametrize(("path",), [(CHECK_PATH,), (RESULT_PATH,)])
async def test_endpoints_report_business_errors_with_stable_codes(
    plan_http: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    status: int,
    code: ProcurementErrorCode,
    message: str,
) -> None:
    _install(
        monkeypatch, error=ProcurementOperationError(status, message, code)
    )

    response = await plan_http.post(
        path, files={"file": ("plan.xlsx", _xlsx_bytes(), XLSX_MIME)}
    )

    assert response.status_code == response.json()["code"] == status
    assert response.json()["detail"] == {"error_code": code.value}


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (429, "AI 服务繁忙，请稍后重试"),
        (504, "AI 服务响应超时，请稍后重试"),
        (502, "AI 服务调用失败，请稍后重试"),
    ],
)
@pytest.mark.parametrize(("path",), [(CHECK_PATH,), (RESULT_PATH,)])
async def test_endpoints_pass_ai_service_errors_through(
    plan_http: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    status: int,
    message: str,
) -> None:
    _install(
        monkeypatch, error=AppException(status_code=status, message=message)
    )

    response = await plan_http.post(
        path, files={"file": ("plan.xlsx", _xlsx_bytes(), XLSX_MIME)}
    )

    assert response.status_code == response.json()["code"] == status
    # 瞬时故障没有稳定业务码，前端按状态码给出通用提示
    assert "detail" not in response.json()
