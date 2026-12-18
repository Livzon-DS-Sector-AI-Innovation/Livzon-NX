import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import (
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory, get_db
from app.core.exceptions import AppException
from app.core.response import paginated_response, success_response
from app.core.upload_security import read_upload_secure, safe_upload_filename
from app.modules.procurement.contract_generator import (
    get_contract_template_metadata,
)
from app.modules.procurement.contract_ledger import (
    ContractLedgerError,
    claim_contract_ledger_sync,
    create_contract_ledger_entry,
    delete_contract_ledger_entry,
    get_contract_ledger_config,
    list_contract_ledger,
    probe_contract_ledger,
    run_contract_ledger_sync,
    save_contract_ledger_config,
)
from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
    procurement_error_response,
)
from app.modules.procurement.hardware_plan_service import (
    check_hardware_plan,
    render_hardware_plan_workbook,
)
from app.modules.procurement.material_source import (
    MATERIAL_SYNC_EXPIRED_MESSAGE,
    MaterialSourceError,
    claim_material_source_sync,
    ensure_material_source_ready,
    get_material_source_config,
    list_material_catalog,
    list_material_options,
    material_source_sync_expired,
    save_material_source_config,
    sync_material_source,
    test_material_source_config,
)
from app.modules.procurement.models import (
    ContractLedgerConfig,
    MaterialSourceConfig,
)
from app.modules.procurement.price_history_import import (
    MAX_UPLOAD_BYTES as PRICE_IMPORT_MAX_UPLOAD_BYTES,
)
from app.modules.procurement.price_history_import import (
    PriceImportSheetPlanItem,
    import_price_history,
    preview_price_import,
)
from app.modules.procurement.price_plan_review import (
    build_grid_review_workbook,
    fill_plan_review_workbook,
    output_file_name,
    preview_plan_review,
    preview_plan_review_grid,
    to_preview_schema,
)
from app.modules.procurement.price_service import (
    get_material_price_detail,
    search_material_prices,
)
from app.modules.procurement.price_table_fill import (
    PREVIEW_ROW_LIMIT,
    ColumnMapping,
    PriceWorkbookFormat,
    fill_workbook,
    preview_fill,
    price_workbook_format,
)
from app.modules.procurement.schemas import (
    ContractCategory,
    ContractExtractApiResponse,
    ContractGenerateRequest,
    ContractLedgerConfigApiResponse,
    ContractLedgerConfigResponse,
    ContractLedgerConfigUpsert,
    ContractLedgerCreate,
    ContractLedgerEntryApiResponse,
    ContractLedgerListResponse,
    ContractLedgerProbeApiResponse,
    ContractLedgerProbeResponse,
    ContractLedgerRowResponse,
    ContractLedgerSyncApiResponse,
    ContractLedgerSyncResult,
    ContractRecordApiResponse,
    ContractRecordListResponse,
    ContractRecordResponse,
    ContractTemplateFileListResponse,
    ContractTemplateMetadata,
    HardwarePlanCheckApiResponse,
    InvoiceRecognitionRecordDeleteRequest,
    InvoiceRecognitionRecordDeleteResponse,
    InvoiceRecognitionRecordDeleteResult,
    InvoiceRecognitionRecordListResponse,
    InvoiceRecognitionRecordResponse,
    InvoiceRecognitionResponse,
    MaterialCatalogListMeta,
    MaterialCatalogListResponse,
    MaterialCatalogRecordResponse,
    MaterialOptionListResponse,
    MaterialPriceDetailApiResponse,
    MaterialPriceFillMapping,
    MaterialPriceFillPreview,
    MaterialPriceFillPreviewApiResponse,
    MaterialPriceFillRow,
    MaterialPriceSummaryListResponse,
    MaterialSourceConfigApiResponse,
    MaterialSourceConfigResponse,
    MaterialSourceConfigUpsert,
    MaterialSourceProbeApiResponse,
    MaterialSourceProbeResponse,
    MaterialSourceSyncApiResponse,
    MaterialSourceSyncResult,
    PlanReviewPreviewApiResponse,
    PriceImportPreviewApiResponse,
    PriceImportResultApiResponse,
    PurchaseApprovalRequest,
    PurchaseApprovalRole,
    PurchaseApprovalView,
    PurchaseOrderListResponse,
    PurchaseRequestApiResponse,
    PurchaseRequestCategory,
    PurchaseRequestCreate,
    PurchaseRequestDeleteResponse,
    PurchaseRequestDeleteResult,
    PurchaseRequestImportResponse,
    PurchaseRequestListResponse,
    PurchaseRequestStatus,
    PurchaseRequestUpdate,
    SupplierImportResponse,
    SupplierListResponse,
    SupplierProfileUpdate,
    SupplierRecordApiResponse,
)
from app.modules.procurement.service import (
    PURCHASE_CATEGORY_LABELS,
    DuplicateInvoiceError,
    approve_purchase_request,
    batch_delete_invoice_recognition_records,
    create_purchase_request,
    delete_invoice_recognition_record,
    delete_purchase_request,
    export_purchase_order_lines_xlsx,
    generate_and_store_contract,
    get_contract_record,
    get_contract_record_file,
    get_purchase_request,
    import_purchase_request_table_file,
    import_supplier_table_file,
    list_contract_records,
    list_invoice_recognition_records,
    list_purchase_order_lines,
    list_purchase_requests,
    list_suppliers,
    recognize_and_store_invoice_pdf,
    reject_purchase_request,
    submit_purchase_request,
    update_purchase_request,
    update_supplier_profile,
)
from app.platform.audit.service import record_audit_log
from app.platform.identity.deps import AdminUser, CurrentUser
from app.platform.integrations.feishu.client import FeishuClient
from app.platform.integrations.feishu.sheets import read_sheet_grid
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE

router = create_module_router(MODULES_BY_CODE["procurement"])

logger = logging.getLogger(__name__)

settings = get_settings()
MAX_INVOICE_PDF_UPLOAD_BYTES = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
INVOICE_UPLOAD_CHUNK_SIZE = 1024 * 1024
# 五金月计划只取明细，20MB 足够；避免超大工作簿占满内存。
HARDWARE_PLAN_MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def _material_source_error(exc: MaterialSourceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.public_message)


def _masked_identifier(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}...{value[-4:]}"


def _material_source_config_response(
    config: MaterialSourceConfig,
) -> MaterialSourceConfigResponse:
    response = MaterialSourceConfigResponse.model_validate(config)
    if material_source_sync_expired(config):
        response.sync_status = "error"
        response.sync_phase = "failed"
        response.sync_error = MATERIAL_SYNC_EXPIRED_MESSAGE
    return response


@router.get(
    "/material-source-config",
    summary="获取采购物料数据源配置",
    description="仅系统管理员可查看采购物料联想使用的飞书多维表格配置。",
    response_model=MaterialSourceConfigApiResponse,
)
async def get_material_source_config_record(
    _admin: AdminUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    config = await get_material_source_config(db)
    data = (
        _material_source_config_response(config).model_dump(mode="json")
        if config is not None
        else None
    )
    return success_response(data=data)


@router.post(
    "/material-source-config/test",
    summary="测试采购物料数据源",
    description="测试飞书多维表格链接、访问权限和物料字段映射。",
    response_model=MaterialSourceProbeApiResponse,
)
async def test_material_source_config_record(
    _admin: AdminUser,
    payload: MaterialSourceConfigUpsert | None = None,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        await ensure_material_source_ready(db)
        probe = await test_material_source_config(db, payload)
    except MaterialSourceError as exc:
        raise _material_source_error(exc) from exc
    return success_response(
        data=MaterialSourceProbeResponse.model_validate(probe.as_dict()).model_dump(
            mode="json"
        )
    )


@router.put(
    "/material-source-config",
    summary="保存采购物料数据源配置",
    description="仅系统管理员可保存配置；保存前会测试飞书访问和必需字段。",
    response_model=MaterialSourceConfigApiResponse,
)
async def save_material_source_config_record(
    payload: MaterialSourceConfigUpsert,
    admin: AdminUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        await ensure_material_source_ready(db)
        config = await save_material_source_config(
            db,
            payload,
            user_id=admin.id,
        )
    except MaterialSourceError as exc:
        raise _material_source_error(exc) from exc

    await record_audit_log(
        db,
        action="procurement_material_source_config_updated",
        user_id=admin.id,
        resource_type="procurement_material_source_config",
        resource_id=config.id,
        new_value={
            "table_id": _masked_identifier(config.table_id),
            "view_id": _masked_identifier(config.view_id),
            "field_mapping": {
                "material_code": config.material_code_field,
                "material_description": config.material_description_field,
                "rule_model": config.rule_model_field,
            },
            "last_test_status": config.last_test_status,
        },
    )
    # save 内部 flush 后 updated_at 等 onupdate 列已过期，直接序列化会触发
    # 异步 session 的同步懒加载（MissingGreenlet）；重新查询以获取完整属性。
    refreshed_config = await get_material_source_config(db)
    if refreshed_config is None:
        raise HTTPException(status_code=404, detail="采购物料数据源配置不存在")
    config = refreshed_config
    return success_response(
        data=_material_source_config_response(config).model_dump(mode="json"),
        message="采购物料数据源配置已保存",
    )


async def _run_material_source_sync(
    config_id: UUID,
    run_id: UUID,
    user_id: UUID,
) -> None:
    async with async_session_factory() as session:
        try:
            result = await sync_material_source(session, run_id=run_id, user_id=user_id)
        except MaterialSourceError as exc:
            logger.warning(
                "Material source sync stopped: %s (%s)",
                exc.public_message,
                type(exc).__name__,
            )
            return
        except Exception:
            logger.exception("Material source sync crashed")
            return
        try:
            await record_audit_log(
                session,
                action="procurement_material_source_synced",
                user_id=user_id,
                resource_type="procurement_material_source_config",
                resource_id=config_id,
                new_value={
                    "synced_count": result.synced_count,
                    "deactivated_count": result.deactivated_count,
                    "sync_status": result.config.sync_status,
                },
            )
            await session.commit()
        except Exception:
            logger.exception("Material source sync audit failed")
            await session.rollback()


@router.post(
    "/material-source-config/sync",
    summary="同步采购物料数据源",
    description=(
        "仅系统管理员可将已保存的飞书多维表格数据同步到物料编码库本地镜像。"
        "同步在后台执行，接口立即返回当前配置状态，前端轮询同步结果。"
    ),
    response_model=MaterialSourceSyncApiResponse,
)
async def sync_material_source_record(
    admin: AdminUser,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        await ensure_material_source_ready(db)
        config, run_id = await claim_material_source_sync(db)
    except MaterialSourceError as exc:
        raise _material_source_error(exc) from exc
    background_tasks.add_task(
        _run_material_source_sync,
        config_id=config.id,
        run_id=run_id,
        user_id=admin.id,
    )
    data = MaterialSourceSyncResult(
        config=_material_source_config_response(config),
        synced_count=0,
        deactivated_count=0,
    )
    return success_response(
        data=data.model_dump(mode="json"),
        message="采购物料数据同步已启动",
    )


@router.get(
    "/material-catalog",
    summary="查询物料编码库",
    description="查询采购设置同步到本地的物料编码库，支持关键词和字段筛选。",
    response_model=MaterialCatalogListResponse,
)
async def list_material_catalog_records(
    keyword: str | None = Query(None, max_length=100, description="搜索关键词"),
    material_code: str | None = Query(None, max_length=255, description="物料编码"),
    material_description: str | None = Query(
        None,
        max_length=255,
        description="物料说明",
    ),
    rule_model: str | None = Query(None, max_length=255, description="规格型号"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页数量"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        records, total, config = await list_material_catalog(
            db,
            keyword=keyword,
            material_code=material_code,
            material_description=material_description,
            rule_model=rule_model,
            page=page,
            page_size=page_size,
        )
    except MaterialSourceError as exc:
        raise _material_source_error(exc) from exc

    sync_state = _material_source_config_response(config)
    meta = MaterialCatalogListMeta(
        page=page,
        page_size=page_size,
        total=total,
        sync_status=sync_state.sync_status,
        sync_error=sync_state.sync_error,
        last_synced_at=config.last_synced_at,
        last_sync_record_count=config.last_sync_record_count,
        sync_total_records=config.sync_total_records,
        sync_fetched_count=config.sync_fetched_count,
    )
    return success_response(
        data=[
            MaterialCatalogRecordResponse.model_validate(record).model_dump(mode="json")
            for record in records
        ],
        meta=meta.model_dump(mode="json"),
    )


@router.get(
    "/material-options",
    summary="联想采购物料编码",
    description="按物料编码关键词实时查询飞书多维表格，最多返回 20 条且保留重复记录。",
    response_model=MaterialOptionListResponse,
)
async def list_material_option_records(
    keyword: str = Query(
        ...,
        min_length=1,
        max_length=64,
        description="物料编码关键词",
    ),
    limit: int = Query(default=20, ge=1, le=20, description="返回数量上限"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        options = await list_material_options(db, keyword=keyword, limit=limit)
    except MaterialSourceError as exc:
        raise _material_source_error(exc) from exc
    return success_response(data=options)


@router.post(
    "/invoices/recognize",
    summary="识别采购发票 PDF",
    description=(
        "从电子发票 PDF 中识别发票号码、开票日期、销售方名称、"
        "税额合计和价税合计（小写）。开启明细识别时额外识别项目名称、单位和数量。"
    ),
    response_model=InvoiceRecognitionResponse,
)
async def recognize_invoice(
    include_details: bool = Form(False, description="是否识别发票明细"),
    file: UploadFile = File(..., description="电子发票 PDF 文件"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    filename = file.filename or ""
    allowed_content_types = {"application/pdf", "application/octet-stream"}
    if file.content_type not in allowed_content_types and not filename.lower().endswith(
        ".pdf"
    ):
        raise HTTPException(status_code=400, detail="请上传 PDF 文件")

    pdf_bytes = await _read_upload_file_with_limit(file)
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空")

    try:
        result = await recognize_and_store_invoice_pdf(
            db,
            pdf_bytes,
            file_name=filename,
            include_details=include_details,
        )
    except DuplicateInvoiceError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"发票识别失败：{exc}") from exc

    return success_response(
        data=InvoiceRecognitionRecordResponse.model_validate(result).model_dump(
            mode="json"
        )
    )


async def _read_upload_file_with_limit(
    file: UploadFile,
    *,
    file_label: str = "PDF 文件",
) -> bytes:
    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(INVOICE_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > MAX_INVOICE_PDF_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"{file_label}不能超过 {settings.MAX_UPLOAD_SIZE_MB}MB",
            )
        chunks.append(chunk)

    return b"".join(chunks)


@router.get(
    "/suppliers",
    summary="查询供应商清单",
    description="查询导入的供应商清单，支持按供应商、物料、厂家、品类和原始字段关键词检索。",
    response_model=SupplierListResponse,
)
async def list_supplier_records(
    keyword: str | None = Query(None, description="跨字段关键词"),
    supplier_name: str | None = Query(None, description="供应商名称"),
    material_name: str | None = Query(None, description="物料名称"),
    purchase_category: str | None = Query(None, description="采购品类名称"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    suppliers, total, columns = await list_suppliers(
        db,
        keyword=keyword,
        supplier_name=supplier_name,
        material_name=material_name,
        purchase_category=purchase_category,
        page=page,
        page_size=page_size,
    )
    data = [supplier.model_dump(mode="json") for supplier in suppliers]
    return success_response(
        data=data,
        meta={
            "page": page,
            "page_size": page_size,
            "total": total,
            "columns": columns,
        },
    )


@router.post(
    "/suppliers/import",
    summary="导入供应商清单表格",
    description=(
        "上传 xlsx、xlsm、csv 或 tsv。按表头识别供应商主数据，"
        "与已有记录按编码、信用代码或全称互补合并，不删除另一份表里的供应商。"
    ),
    response_model=SupplierImportResponse,
    responses={
        413: {"description": "表格文件超过大小限制"},
        415: {"description": "表格文件格式不受支持"},
        422: procurement_error_response(ProcurementErrorCode.INVALID_TABLE),
    },
)
async def import_supplier_records(
    file: UploadFile = File(..., description="供应商清单表格文件"),
    clean: bool = Query(
        True,
        description="合并后去掉没有统一社会信用代码或银行账号的供应商",
    ),
    db: AsyncSession = Depends(get_db),
) -> Any:
    filename = file.filename or ""
    allowed_extensions = (".xlsx", ".xlsm", ".csv", ".tsv")
    if not filename.lower().endswith(allowed_extensions):
        raise AppException(
            status_code=415,
            message="请上传 xlsx、xlsm、csv 或 tsv 文件",
        )

    file_bytes = await _read_upload_file_with_limit(file, file_label="表格文件")
    if not file_bytes:
        raise AppException(status_code=400, message="上传文件为空")
    try:
        result = await import_supplier_table_file(
            db,
            file_bytes,
            file_name=filename,
            clean=clean,
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc

    return success_response(
        data=result.model_dump(mode="json"),
        message="供应商清单导入成功",
    )


@router.put(
    "/suppliers/{supplier_id}",
    summary="修改供应商主数据",
    description="只保留供应商编码、名称、信用代码、经营信息和银行账户。",
    response_model=SupplierRecordApiResponse,
)
async def update_supplier_record(
    supplier_id: UUID,
    payload: SupplierProfileUpdate,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        supplier = await update_supplier_profile(db, supplier_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=supplier.model_dump(mode="json"), message="供应商已保存"
    )


@router.get(
    "/invoices/recognition-records",
    summary="查询采购发票识别记录",
    description="查询已经保存到数据库的采购发票识别结果，支持按关键字、销售方和发票号码筛选。",
    response_model=InvoiceRecognitionRecordListResponse,
)
async def list_invoice_records(
    keyword: str | None = Query(None, description="文件名、发票号码或销售方关键词"),
    seller_name: str | None = Query(None, description="销售方名称"),
    invoice_number: str | None = Query(None, description="发票号码"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    records, total = await list_invoice_recognition_records(
        db,
        keyword=keyword,
        seller_name=seller_name,
        invoice_number=invoice_number,
        page=page,
        page_size=page_size,
    )
    data = [
        InvoiceRecognitionRecordResponse.model_validate(record).model_dump(mode="json")
        for record in records
    ]
    return paginated_response(data, page, page_size, total)


@router.delete(
    "/invoices/recognition-records/{record_id}",
    summary="删除采购发票识别记录",
    description="软删除单条采购发票识别历史记录。",
    response_model=InvoiceRecognitionRecordDeleteResponse,
)
async def delete_invoice_record(
    record_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    deleted = await delete_invoice_recognition_record(db, record_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="识别记录不存在或已删除")

    return success_response(
        data=InvoiceRecognitionRecordDeleteResult(
            success_count=1,
            fail_count=0,
        ).model_dump(mode="json"),
        message="识别记录删除成功",
    )


@router.post(
    "/invoices/recognition-records/batch-delete",
    summary="批量删除采购发票识别记录",
    description="软删除多条采购发票识别历史记录。",
    response_model=InvoiceRecognitionRecordDeleteResponse,
)
async def batch_delete_invoice_records(
    payload: InvoiceRecognitionRecordDeleteRequest,
    db: AsyncSession = Depends(get_db),
) -> Any:
    deleted_count = await batch_delete_invoice_recognition_records(db, payload.ids)
    return success_response(
        data=InvoiceRecognitionRecordDeleteResult(
            success_count=deleted_count,
            fail_count=max(0, len(payload.ids) - deleted_count),
        ).model_dump(mode="json"),
        message="识别记录删除成功",
    )


@router.get(
    "/purchase-orders",
    summary="查询采购订单月度汇总",
    description=(
        "按采购分类、年份和月份汇总整月已审批通过的采购申请明细。"
        "依次按申购部门、申请日期、采购类别、申请 ID、明细序号及明细 ID 排序。"
    ),
    response_model=PurchaseOrderListResponse,
)
async def list_purchase_order_records(
    category: PurchaseRequestCategory | None = Query(None, description="采购分类"),
    year: int = Query(..., ge=2000, le=2100, description="年份"),
    month: int = Query(..., ge=1, le=12, description="月份"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    lines, total = await list_purchase_order_lines(
        db,
        category=category.value if category else None,
        year=year,
        month=month,
        page=page,
        page_size=page_size,
    )
    data = [line.model_dump(mode="json") for line in lines]
    return paginated_response(data, page, page_size, total)


@router.get(
    "/purchase-orders/export",
    summary="导出采购订单月度汇总 Excel",
    description=(
        "按采购分类、年份和月份导出整月已审批通过的采购申请明细 Excel。"
        "按申购部门分组，明细沿用月度汇总列表顺序。"
    ),
)
async def export_purchase_order_records(
    category: PurchaseRequestCategory | None = Query(None, description="采购分类"),
    year: int = Query(..., ge=2000, le=2100, description="年份"),
    month: int = Query(..., ge=1, le=12, description="月份"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    xlsx_bytes = await export_purchase_order_lines_xlsx(
        db,
        category=category.value if category else None,
        year=year,
        month=month,
    )
    category_label = (
        PURCHASE_CATEGORY_LABELS.get(category.value, category.value)
        if category
        else "全部类别"
    )
    filename = f"采购订单_{category_label}_{year}-{month:02d}.xlsx"
    encoded_filename = quote(filename, safe="")
    return Response(
        content=xlsx_bytes,
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}"
        },
    )


@router.get(
    "/purchase-requests",
    summary="查询采购申请",
    description="按采购分类、流程状态、审批角色或申购部门关键词查询采购申请。",
    response_model=PurchaseRequestListResponse,
)
async def list_purchase_request_records(
    category: PurchaseRequestCategory | None = Query(None, description="采购分类"),
    status: PurchaseRequestStatus | None = Query(None, description="流程状态"),
    approval_role: PurchaseApprovalRole | None = Query(
        None,
        description="审批角色。与 approval_view 一起筛选该角色的审批列表。",
    ),
    approval_view: PurchaseApprovalView = Query(
        PurchaseApprovalView.pending,
        description="审批视图：待审批、审批完成或审批驳回。",
    ),
    keyword: str | None = Query(None, description="申购部门关键词"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    requests, total = await list_purchase_requests(
        db,
        category=category.value if category else None,
        status=status.value if status else None,
        approval_role=approval_role,
        approval_view=approval_view,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    data = [request.model_dump(mode="json") for request in requests]
    return paginated_response(data, page, page_size, total)


@router.post(
    "/purchase-requests",
    summary="创建采购申请",
    description="保存采购申请草稿，并按数量和单价自动计算明细总额与合计。",
    response_model=PurchaseRequestApiResponse,
)
async def create_purchase_request_record(
    payload: PurchaseRequestCreate,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        request = await create_purchase_request(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(
        data=request.model_dump(mode="json"),
        message="采购申请已保存",
    )


@router.post(
    "/purchase-requests/import",
    summary="导入采购申请表格",
    description=(
        "上传 xlsx、xls 或 csv 表格文件：每个工作表生成一份采购申请草稿，"
        "按表头别名识别明细字段与采购类型，逐行校验，"
        "返回成功导入的申请与失败的行/工作表明细。"
    ),
    response_model=PurchaseRequestImportResponse,
    responses={
        413: {"description": "表格文件超过大小限制"},
        415: {"description": "表格文件格式不受支持"},
        422: procurement_error_response(ProcurementErrorCode.INVALID_TABLE),
    },
)
async def import_purchase_request_records(
    file: UploadFile = File(..., description="采购申请表格文件"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    filename = file.filename or ""
    if not filename.lower().endswith((".xlsx", ".xls", ".csv")):
        raise AppException(
            status_code=415,
            message="请上传 xlsx、xls 或 csv 文件",
        )

    file_bytes = await _read_upload_file_with_limit(file, file_label="表格文件")
    if not file_bytes:
        raise AppException(status_code=400, message="上传文件为空")
    try:
        result = await import_purchase_request_table_file(
            db,
            file_bytes,
            file_name=filename,
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc

    return success_response(
        data=result.model_dump(mode="json"),
        message="采购申请表格导入完成",
    )


@router.get(
    "/purchase-requests/{request_id}",
    summary="获取采购申请详情",
    response_model=PurchaseRequestApiResponse,
)
async def get_purchase_request_record(
    request_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        request = await get_purchase_request(db, request_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(data=request.model_dump(mode="json"))


@router.put(
    "/purchase-requests/{request_id}",
    summary="更新采购申请",
    description="仅草稿或已驳回的采购申请允许编辑。",
    response_model=PurchaseRequestApiResponse,
)
async def update_purchase_request_record(
    request_id: UUID,
    payload: PurchaseRequestUpdate,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        request = await update_purchase_request(db, request_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(
        data=request.model_dump(mode="json"),
        message="采购申请已更新",
    )


@router.delete(
    "/purchase-requests/{request_id}",
    summary="删除采购申请",
    description="仅草稿状态的采购申请允许删除；软删除申请及其明细、审批记录。",
    response_model=PurchaseRequestDeleteResponse,
)
async def delete_purchase_request_record(
    request_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        deleted = await delete_purchase_request(db, request_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(
        data=PurchaseRequestDeleteResult(
            success_count=1 if deleted else 0,
            fail_count=0 if deleted else 1,
        ).model_dump(mode="json"),
        message="采购申请已删除",
    )


@router.post(
    "/purchase-requests/{request_id}/submit",
    summary="提交采购申请",
    description="将采购申请提交到该采购类型配置的首个审批节点。",
    response_model=PurchaseRequestApiResponse,
    responses={
        404: {"description": "采购申请不存在"},
        409: {"description": "采购申请状态不允许提交"},
        422: procurement_error_response(
            ProcurementErrorCode.ITEMS_MISSING, ProcurementErrorCode.AMOUNT_MISMATCH
        ),
    },
)
async def submit_purchase_request_record(
    request_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        request = await submit_purchase_request(db, request_id)
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc
    return success_response(
        data=request.model_dump(mode="json"),
        message="采购申请已提交",
    )


@router.post(
    "/purchase-requests/{request_id}/approve",
    summary="通过采购申请审批",
    response_model=PurchaseRequestApiResponse,
    responses={
        404: {"description": "采购申请不存在"},
        409: procurement_error_response(
            ProcurementErrorCode.APPROVAL_ALREADY_SIGNED,
            ProcurementErrorCode.APPROVAL_STALE,
            description="当前申请的审批步骤、版本或会签状态已变化",
        ),
    },
)
async def approve_purchase_request_record(
    request_id: UUID,
    payload: PurchaseApprovalRequest,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        request = await approve_purchase_request(db, request_id, payload)
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc
    return success_response(data=request.model_dump(mode="json"), message="审批已通过")


@router.post(
    "/purchase-requests/{request_id}/reject",
    summary="驳回采购申请审批",
    response_model=PurchaseRequestApiResponse,
    responses={
        404: {"description": "采购申请不存在"},
        409: procurement_error_response(
            ProcurementErrorCode.APPROVAL_STALE,
            description="当前申请的审批步骤或版本已变化",
        ),
    },
)
async def reject_purchase_request_record(
    request_id: UUID,
    payload: PurchaseApprovalRequest,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        request = await reject_purchase_request(db, request_id, payload)
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc
    return success_response(data=request.model_dump(mode="json"), message="审批已驳回")


@router.get(
    "/contracts",
    summary="查询采购合同生成记录",
    description="查询合同生成产生的合同记录，支持按标题、合同编号和卖方名称检索。",
    response_model=ContractRecordListResponse,
)
async def list_contract_generation_records(
    keyword: str | None = Query(None, description="合同标题、编号或卖方关键词"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    records, total = await list_contract_records(
        db,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    data = [
        ContractRecordResponse.model_validate(record).model_dump(mode="json")
        for record in records
    ]
    return paginated_response(data, page, page_size, total)


@router.get(
    "/contracts/templates/{category}",
    summary="获取采购合同模板字段",
    description="返回指定合同分类的可填写字段，用于前端动态展示合同生成表单。",
    response_model=ContractTemplateMetadata,
)
async def get_contract_template(category: ContractCategory) -> Any:
    from app.modules.procurement.page_access import constrain_contract_category

    constrain_contract_category(category.value)
    metadata = get_contract_template_metadata(category)
    return success_response(data=metadata.model_dump(mode="json"))


@router.get(
    "/contract-templates",
    summary="查看已上传的合同模板",
    response_model=ContractTemplateFileListResponse,
)
async def list_uploaded_contract_templates() -> Any:
    from app.modules.procurement.contract_templates import list_contract_templates

    data = [
        {
            "category": item.category.value,
            "label": item.label,
            "uploaded": item.uploaded,
            "filename": item.filename,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        }
        for item in list_contract_templates()
    ]
    return success_response(data=data)


@router.post(
    "/contract-templates/{category}",
    summary="上传合同模板",
    description=(
        "上传对应类别的 doc 或 docx。"
        "正文里红色字体或红色底色是生成时要替换的内容。"
    ),
)
async def upload_contract_template_file(
    category: ContractCategory,
    file: UploadFile = File(..., description="doc 或 docx 合同模板"),
) -> Any:
    filename = file.filename or ""
    if not filename.lower().endswith((".doc", ".docx")):
        raise AppException(status_code=415, message="请上传 doc 或 docx 合同模板")
    content = await _read_upload_file_with_limit(file, file_label="合同模板")
    from app.modules.procurement.contract_templates import save_contract_template

    try:
        fill_count = save_contract_template(category, content, filename)
    except ValueError as exc:
        raise AppException(status_code=422, message=str(exc)) from exc
    if fill_count:
        message = f"合同模板已保存，识别到 {fill_count} 处填写内容"
    else:
        message = "合同模板已保存，没有识别到红色填写内容"
    return success_response(message=message)


@router.get(
    "/contract-templates/{category}/layout",
    summary="识别合同模板原文和填写位置",
)
async def get_contract_template_layout(category: ContractCategory) -> Any:
    from app.modules.procurement.contract_templates import template_layout
    from app.modules.procurement.page_access import constrain_contract_category

    constrain_contract_category(category.value)
    try:
        layout = template_layout(category)
    except (FileNotFoundError, ValueError) as exc:
        raise AppException(status_code=422, message=str(exc)) from exc
    return success_response(data=layout)


@router.get(
    "/contract-templates/{category}/file",
    summary="下载当前合同模板",
)
async def download_contract_template_file(category: ContractCategory) -> Any:
    from app.modules.procurement.contract_templates import template_bytes

    try:
        content = template_bytes(category)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    filename = quote(f"{category.value}.docx", safe="")
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{filename}"},
    )


@router.post(
    "/contracts/extract",
    summary="从标书或报价识别合同草稿",
    description=(
        "识别照片、Word、PDF 和表格。不能确定的内容作为问题返回，"
        "供应商资料以供应商管理为准。"
    ),
    response_model=ContractExtractApiResponse,
)
async def extract_contract_source(
    current_user: CurrentUser,
    category: ContractCategory = Form(...),
    files: list[UploadFile] | None = File(None),
    answers: str = Form(""),
    supplier_id: UUID | None = Form(None),
    db: AsyncSession = Depends(get_db),
) -> Any:
    from app.modules.procurement.contract_extract import (
        answers_from_json,
        extract_contract_draft,
    )
    from app.modules.procurement.page_access import constrain_contract_category

    constrain_contract_category(category.value)

    try:
        parsed_answers = answers_from_json(answers)
    except (json.JSONDecodeError, ValueError) as exc:
        raise AppException(status_code=400, message="补充内容格式不正确") from exc
    sources: list[tuple[str, bytes]] = []
    for upload in files or []:
        content = await _read_upload_file_with_limit(upload, file_label="标书或报价")
        if content:
            sources.append((upload.filename or "上传文件", content))
    actor_name = current_user.name if current_user is not None else ""
    try:
        result = await extract_contract_draft(
            db,
            category=category,
            sources=sources,
            answers=parsed_answers,
            supplier_id=supplier_id,
            actor_name=actor_name,
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc
    except ValueError as exc:
        raise AppException(status_code=400, message=str(exc)) from exc
    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/contracts/generate",
    summary="生成采购合同",
    description="根据合同分类、基础信息、供应商信息和明细行生成 Word 合同。",
)
async def create_contract(
    payload: ContractGenerateRequest,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    actor_name = current_user.name if current_user is not None else ""
    try:
        (
            buffer,
            filename,
            media_type,
            record,
            ledger_status,
            ledger_message,
        ) = await generate_and_store_contract(
            db,
            payload,
            actor_name=actor_name,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    encoded_filename = quote(filename, safe="")
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}",
            "X-Contract-Record-Id": str(record.id),
            "X-Contract-Number": quote(record.contract_number),
            "X-Contract-Ledger-Status": ledger_status,
            "X-Contract-Ledger-Message": quote(ledger_message),
            "X-Contract-Notify-Status": str(record.payload.get("notify_status") or ""),
            "X-Contract-Notify-Message": quote(
                str(record.payload.get("notify_message") or "")
            ),
        },
    )


@router.post(
    "/contracts/group-message/recall",
    summary="撤回合同号群里最近一条流水消息",
)
async def recall_contract_group_message_route(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    from app.modules.procurement.contract_numbering import (
        ContractNumberSourceError,
        recall_contract_group_message,
    )

    del current_user
    try:
        await recall_contract_group_message(db)
    except ContractNumberSourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(message="已撤回群里的流水消息")


@router.get(
    "/contracts/{contract_id}",
    summary="获取采购合同详情",
    response_model=ContractRecordApiResponse,
)
async def get_contract_generation_record(
    contract_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        record = await get_contract_record(db, contract_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=ContractRecordResponse.model_validate(record).model_dump(mode="json")
    )


@router.get(
    "/contracts/{contract_id}/file",
    summary="查看采购合同文件",
)
async def get_contract_file(
    contract_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        data, content_type, filename = await get_contract_record_file(db, contract_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    encoded_filename = quote(filename, safe="")
    return StreamingResponse(
        iter([data]),
        media_type=content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}"
        },
    )


def _contract_ledger_error(exc: ContractLedgerError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.public_message)


def _contract_ledger_config_data(config: Any) -> dict[str, Any]:
    return ContractLedgerConfigResponse.model_validate(config).model_dump(mode="json")


@router.get(
    "/contract-ledger-config",
    summary="获取采购合同台账配置",
    description="仅系统管理员可查看合同台账使用的飞书电子表格链接。",
    response_model=ContractLedgerConfigApiResponse,
)
async def get_contract_ledger_config_record(
    _admin: AdminUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    config = await get_contract_ledger_config(db)
    data = _contract_ledger_config_data(config) if config is not None else None
    return success_response(data=data)


@router.post(
    "/contract-ledger-config/test",
    summary="测试采购合同台账",
    description="读取飞书电子表格的全部可见子表，并识别含签订日期和合同名称的表头。",
    response_model=ContractLedgerProbeApiResponse,
)
async def test_contract_ledger_config_record(
    payload: ContractLedgerConfigUpsert,
    _admin: AdminUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        probe = await probe_contract_ledger(db, payload.source_url)
    except ContractLedgerError as exc:
        raise _contract_ledger_error(exc) from exc
    return success_response(
        data=ContractLedgerProbeResponse.model_validate(probe.as_dict()).model_dump(
            mode="json"
        )
    )


@router.put(
    "/contract-ledger-config",
    summary="保存采购合同台账配置",
    description="仅系统管理员可保存。保存前会读取全部可见子表并确认至少一张是合同台账。",
    response_model=ContractLedgerConfigApiResponse,
)
async def save_contract_ledger_config_record(
    payload: ContractLedgerConfigUpsert,
    admin: AdminUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        config = await save_contract_ledger_config(
            db,
            payload.source_url,
            user_id=admin.id,
        )
    except ContractLedgerError as exc:
        raise _contract_ledger_error(exc) from exc
    await record_audit_log(
        db,
        action="procurement_contract_ledger_config_updated",
        user_id=admin.id,
        resource_type="procurement_contract_ledger_config",
        resource_id=config.id,
        new_value={
            "spreadsheet_title": config.spreadsheet_title,
            "sheet_count": len(config.sheets or []),
            "last_test_status": config.last_test_status,
        },
    )
    refreshed = await get_contract_ledger_config(db)
    if refreshed is None:
        raise HTTPException(status_code=404, detail="合同台账配置不存在")
    return success_response(
        data=_contract_ledger_config_data(refreshed),
        message="采购合同台账配置已保存",
    )


async def _run_contract_ledger_sync(config_id: UUID, user_id: UUID) -> None:
    logger.info("Contract ledger sync started for %s", config_id)
    async with async_session_factory() as session:
        try:
            config = await run_contract_ledger_sync(
                session,
                config_id=config_id,
                user_id=user_id,
            )
            await record_audit_log(
                session,
                action="procurement_contract_ledger_synced",
                user_id=user_id,
                resource_type="procurement_contract_ledger_config",
                resource_id=config.id,
                new_value={
                    "synced_row_count": config.synced_row_count,
                    "sheet_count": len(config.sheets or []),
                },
            )
            await session.commit()
        except ContractLedgerError as exc:
            logger.warning(
                "Contract ledger sync stopped: %s (%s)",
                exc.public_message,
                type(exc).__name__,
            )
            await session.commit()
        except Exception:
            logger.exception("Contract ledger sync crashed")
            await session.rollback()
            failed = await session.get(ContractLedgerConfig, config_id)
            if failed is not None:
                failed.sync_status = "error"
                failed.sync_error = "合同台账同步失败"
                await session.commit()


@router.post(
    "/contract-ledger-config/sync",
    summary="同步采购合同台账",
    description="读取已保存电子表格的全部可见子表，替换本地合同台账。同步在后台执行。",
    response_model=ContractLedgerSyncApiResponse,
)
async def sync_contract_ledger_record(
    admin: AdminUser,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        config = await claim_contract_ledger_sync(db, user_id=admin.id)
    except ContractLedgerError as exc:
        raise _contract_ledger_error(exc) from exc
    data = ContractLedgerSyncResult(
        config=ContractLedgerConfigResponse.model_validate(config)
    )
    await db.commit()
    background_tasks.add_task(
        _run_contract_ledger_sync,
        config_id=config.id,
        user_id=admin.id,
    )
    return success_response(
        data=data.model_dump(mode="json"),
        message="采购合同台账同步已启动",
    )


@router.post(
    "/contract-ledger",
    summary="新建采购合同台账",
    description="在合同汇总页新增一行，并追加到已绑定飞书表格中仍在使用的子表。",
    response_model=ContractLedgerEntryApiResponse,
)
async def create_contract_ledger_record(
    payload: ContractLedgerCreate,
    user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    if user is None:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        row = await create_contract_ledger_entry(
            db,
            signed_on=payload.signed_on,
            contract_name=payload.contract_name,
            counterparty=payload.counterparty,
            contract_number=payload.contract_number,
            total_amount=payload.total_amount,
            amount_excluding_tax=payload.amount_excluding_tax,
            signer=payload.signer,
            remark=payload.remark,
            user_id=user.id,
        )
    except ContractLedgerError as exc:
        raise _contract_ledger_error(exc) from exc
    return success_response(
        data=ContractLedgerRowResponse.model_validate(row).model_dump(mode="json"),
        message="合同已写入飞书台账",
    )


@router.delete(
    "/contract-ledger/{row_id}",
    summary="删除采购合同台账",
    description="从飞书表格和本地镜像中删除一行合同。",
    response_model=ContractLedgerEntryApiResponse,
)
async def delete_contract_ledger_record(
    row_id: UUID,
    user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    if user is None:
        raise HTTPException(status_code=401, detail="未登录")
    try:
        row, message = await delete_contract_ledger_entry(
            db,
            row_id=row_id,
            user_id=user.id,
        )
    except ContractLedgerError as exc:
        raise _contract_ledger_error(exc) from exc
    return success_response(
        data=ContractLedgerRowResponse.model_validate(row).model_dump(mode="json"),
        message=message,
    )


@router.get(
    "/contract-ledger",
    summary="查询采购合同台账",
    description="查询已同步的飞书合同台账。未指定年份时默认最新年份，可按月份、签订人、名称和合同对象筛选。",
    response_model=ContractLedgerListResponse,
)
async def list_contract_ledger_records(
    year: int | None = Query(None, ge=1990, le=2100, description="签订年份"),
    month: int | None = Query(None, ge=1, le=12, description="签订月份"),
    signer: str | None = Query(None, max_length=64, description="签订人"),
    contract_name: str | None = Query(None, max_length=255, description="合同名称"),
    counterparty: str | None = Query(None, max_length=255, description="合同对象"),
    all_years: bool = Query(False, description="不按年份过滤"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    rows, total, meta = await list_contract_ledger(
        db,
        year=year,
        month=month,
        signer=signer,
        contract_name=contract_name,
        counterparty=counterparty,
        all_years=all_years,
        page=page,
        page_size=page_size,
    )
    data = [
        ContractLedgerRowResponse.model_validate(row).model_dump(mode="json")
        for row in rows
    ]
    return paginated_response(data, page, page_size, total, extra_meta=meta)


@router.get(
    "/material-prices",
    summary="查询物料历史价格",
    description="按物料编码、名称或别名检索历史采购价格，按物料编码和单位汇总。",
    response_model=MaterialPriceSummaryListResponse,
)
async def list_material_price_records(
    keyword: str | None = Query(
        None, max_length=100, description="编码/名称/别名关键词"
    ),
    source_type: str | None = Query(
        None, max_length=32, description="来源类型：erp_stock/erp_order/manual"
    ),
    cost_category: str | None = Query(None, max_length=64, description="成本类别"),
    sub_inventory: str | None = Query(None, max_length=64, description="子库存"),
    year: int | None = Query(None, ge=1900, le=2100, description="数据年度"),
    page: int = Query(default=1, ge=1, description="页码"),
    page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    rows, total = await search_material_prices(
        db,
        keyword=keyword,
        source_type=source_type,
        cost_category=cost_category,
        sub_inventory=sub_inventory,
        data_year=year,
        page=page,
        page_size=page_size,
    )
    data = [row.model_dump(mode="json") for row in rows]
    return paginated_response(data, page, page_size, total)


def _fill_mapping(raw: str | None) -> ColumnMapping | None:
    """解析前端回传的列映射；空值表示由后端自动识别。"""
    if raw is None or not raw.strip():
        return None
    try:
        payload = MaterialPriceFillMapping.model_validate_json(raw)
    except ValidationError as exc:
        raise AppException(status_code=400, message="列映射格式无效") from exc
    return ColumnMapping(**payload.model_dump())


async def _read_fill_file(file: UploadFile) -> tuple[bytes, str, PriceWorkbookFormat]:
    filename = safe_upload_filename(file.filename, fallback="工作簿")
    supported = {item.extension for item in PriceWorkbookFormat}
    if Path(filename).suffix.lower() not in supported:
        raise AppException(
            status_code=415,
            message="请上传 xlsx 或 xlsm 文件；.xls 请先另存为 xlsx",
        )
    data = await _read_upload_file_with_limit(file, file_label="表格文件")
    if not data:
        raise AppException(status_code=400, message="上传文件为空")
    return data, filename, price_workbook_format(data)


@router.post(
    "/material-prices/fill/preview",
    summary="预览表格补价匹配结果",
    description=(
        "上传 xlsx/xlsm 表格，识别物料编码、名称、计价单位与单价列，"
        "返回同单位的逐行匹配结果。传入 sheet_name 可在该表自动识别列，"
        "回传 mapping 可覆盖列映射。"
    ),
    response_model=MaterialPriceFillPreviewApiResponse,
)
async def preview_material_price_fill(
    file: UploadFile = File(..., description="待补价表格"),
    mapping: str | None = Form(None, description="列映射 JSON，可选"),
    sheet_name: str | None = Form(None, description="仅自动识别该工作表的列"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    file_bytes, _filename, _workbook_format = await _read_fill_file(file)
    parsed = _fill_mapping(mapping)
    if sheet_name and parsed is not None:
        raise AppException(status_code=400, message="请选择工作表或传入完整列映射")
    resolved = await preview_fill(
        db, file_bytes, mapping=parsed, sheet_name=sheet_name or ""
    )
    matches = resolved.matches
    total = len(matches)
    matched = sum(1 for match in matches if match.unit_price is not None)
    preview = MaterialPriceFillPreview(
        mapping=MaterialPriceFillMapping.model_validate(
            resolved.mapping, from_attributes=True
        ),
        sheet_names=resolved.sheet_names,
        mapping_issue=resolved.mapping_issue,
        total_rows=total,
        matched_rows=matched,
        unmatched_rows=total - matched,
        headers=resolved.headers,
        rows=[
            MaterialPriceFillRow(
                row_number=match.row_number,
                material_code=match.material_code,
                material_name=match.material_name,
                matched_code=match.matched_code,
                matched_name=match.matched_name,
                material_unit=match.material_unit,
                unit=match.unit,
                unit_price=match.unit_price,
                source=match.source,
                message=match.message,
            )
            for match in matches[:PREVIEW_ROW_LIMIT]
        ],
    )
    return success_response(data=preview.model_dump(mode="json"))


@router.post(
    "/material-prices/fill",
    summary="下载表格补价结果",
    description=(
        "校验预览映射指向的工作簿和工作表后回填同单位单价，默认只填空白单元格，"
        "按实际工作簿格式返回 xlsx 或 xlsm，并追加包含单位与写入结果的「匹配说明」。"
    ),
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "补价工作簿",
            "content": {
                item.media_type: {"schema": {"type": "string", "format": "binary"}}
                for item in PriceWorkbookFormat
            },
            "headers": {
                "Content-Disposition": {"schema": {"type": "string"}},
                "X-Filled-Count": {"schema": {"type": "integer", "minimum": 0}},
            },
        },
    },
)
async def fill_material_price_table(
    file: UploadFile = File(..., description="待补价表格"),
    mapping: str | None = Form(None, description="预览返回的列映射 JSON，可选"),
    only_blank: bool = Form(True, description="仅填充空白单价单元格"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    file_bytes, filename, workbook_format = await _read_fill_file(file)
    parsed = _fill_mapping(mapping)
    if parsed is not None and parsed.workbook_digest is None:
        raise AppException(status_code=422, message="请先预览并确认列映射后再下载")
    resolved = await preview_fill(
        db,
        file_bytes,
        mapping=parsed,
    )
    if resolved.mapping_issue:
        raise AppException(status_code=422, message=resolved.mapping_issue)
    content, written = fill_workbook(
        file_bytes,
        mapping=resolved.mapping,
        matches=resolved.matches,
        only_blank=only_blank,
        workbook_format=workbook_format,
    )
    output_name = f"补价_{Path(filename).stem}{workbook_format.extension}"
    encoded_filename = quote(output_name, safe="")
    return StreamingResponse(
        iter([content]),
        media_type=workbook_format.media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}",
            "X-Filled-Count": str(written),
        },
    )


@router.post(
    "/material-prices/fill-review",
    summary="生成补价+预审合并回填表",
    description=(
        "在原表副本上一次完成两件事：按预览确认的列映射回填同单位单价，"
        "并按采购标准对阀门与法兰行追加「缺项/问题」一列（有缺项才写内容，"
        "底色区分通过/缺项），返回单个 xlsx/xlsm 文件（另附「匹配说明」工作表）。"
    ),
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "补价+预审回填工作簿",
            "content": {
                item.media_type: {"schema": {"type": "string", "format": "binary"}}
                for item in PriceWorkbookFormat
            },
            "headers": {
                "Content-Disposition": {"schema": {"type": "string"}},
                "X-Filled-Count": {"schema": {"type": "integer", "minimum": 0}},
            },
        },
    },
)
async def fill_and_review_material_price_table(
    admin: AdminUser,
    file: UploadFile = File(..., description="待补价并预审的表格"),
    mapping: str | None = Form(None, description="预览返回的列映射 JSON"),
    only_blank: bool = Form(True, description="仅填充空白单价单元格"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    file_bytes, filename, workbook_format = await _read_fill_file(file)
    parsed = _fill_mapping(mapping)
    if parsed is None or parsed.workbook_digest is None:
        raise AppException(status_code=422, message="请先预览并确认列映射后再下载")
    resolved = await preview_fill(db, file_bytes, mapping=parsed)
    if resolved.mapping_issue:
        raise AppException(status_code=422, message=resolved.mapping_issue)
    content, written = fill_workbook(
        file_bytes,
        mapping=resolved.mapping,
        matches=resolved.matches,
        only_blank=only_blank,
        workbook_format=workbook_format,
    )
    try:
        result = await preview_plan_review(db, content=file_bytes, file_name=filename)
        content = fill_plan_review_workbook(
            content, result=result, include_conclusion=False
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc

    await record_audit_log(
        db,
        action="procurement_plan_reviewed",
        user_id=admin.id,
        resource_type="procurement_material_price",
        extra={
            "file_name": filename,
            "filled_cells": written,
            "total_rows": len(result.rows),
            "counts": result.counts,
        },
    )
    await db.commit()
    output_name = f"补价预审_{Path(filename).stem}{workbook_format.extension}"
    encoded_filename = quote(output_name, safe="")
    return StreamingResponse(
        iter([content]),
        media_type=workbook_format.media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}",
            "X-Filled-Count": str(written),
        },
    )


@router.post(
    "/material-prices/history-import/preview",
    summary="预览历史价格导入",
    description=(
        "上传采购价格表格（.xls/.xlsx），先按表头关键词识别各列含义，"
        "认不出时由模型识别；返回各工作表的年度、记录数与样例，只解析不写库。"
    ),
    response_model=PriceImportPreviewApiResponse,
)
async def preview_price_history_import_records(
    _admin: AdminUser,
    file: UploadFile = File(..., description="历史价格表格"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    filename, content = await read_upload_secure(
        file,
        max_bytes=PRICE_IMPORT_MAX_UPLOAD_BYTES,
        allowed_extensions={".xlsx", ".xls"},
        what="历史价格表格",
    )
    try:
        preview = await preview_price_import(db, content=content, file_name=filename)
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc
    return success_response(data=preview.model_dump(mode="json"))


@router.post(
    "/material-prices/history-import",
    summary="导入历史采购价格",
    description=(
        "按预览确认的列映射写入历史价格库；同一份报表重复上传按冲突更新，"
        "不会产生重复行。写入后自动重算价格离散异常标记。"
    ),
    response_model=PriceImportResultApiResponse,
)
async def import_price_history_records(
    admin: AdminUser,
    file: UploadFile = File(..., description="历史价格表格"),
    sheet_plan: str | None = Form(None, description="预览确认回传 JSON"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    filename, content = await read_upload_secure(
        file,
        max_bytes=PRICE_IMPORT_MAX_UPLOAD_BYTES,
        allowed_extensions={".xlsx", ".xls"},
        what="历史价格表格",
    )
    plan: list[PriceImportSheetPlanItem] | None = None
    if sheet_plan:
        try:
            raw_items = json.loads(sheet_plan)
            plan = [PriceImportSheetPlanItem.model_validate(item) for item in raw_items]
        except (json.JSONDecodeError, ValidationError) as exc:
            raise AppException(
                status_code=422, message="导入确认参数格式不正确"
            ) from exc
    try:
        result = await import_price_history(
            db, content=content, file_name=filename, plan=plan
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc

    await record_audit_log(
        db,
        action="procurement_price_history_imported",
        user_id=admin.id,
        resource_type="procurement_material_price",
        extra={
            "file_name": filename,
            "total_records": result.total_records,
            "inserted": result.inserted,
            "updated": result.updated,
            "sheets": [sheet.sheet_name for sheet in result.sheets],
        },
    )
    await db.commit()
    return success_response(data=result.model_dump(mode="json"))


PLAN_REVIEW_MAX_UPLOAD_BYTES = PRICE_IMPORT_MAX_UPLOAD_BYTES


async def _run_plan_review(
    db: AsyncSession,
    *,
    content: bytes | None,
    sheet_url: str | None,
    file_name: str,
) -> tuple[Any, bytes, str]:
    """按来源执行预审：Excel 上传或飞书表格链接。返回 (结果, 回填字节, 文件名)。"""
    if content is not None:
        result = await preview_plan_review(db, content=content, file_name=file_name)
        filled = fill_plan_review_workbook(content, result=result)
        return to_preview_schema(result), filled, output_file_name(file_name)
    from app.modules.warehouse import public_api as warehouse_public_api

    credentials = await warehouse_public_api.get_active_feishu_credentials(db)
    if credentials is None:
        raise AppException(
            status_code=422,
            message="仓储飞书应用尚未配置，无法读取飞书表格；请先上传 Excel 或配置应用",
        )
    spreadsheet_title, sheet_title, grid = await read_sheet_grid(
        FeishuClient(app_id=credentials.app_id, app_secret=credentials.app_secret),
        link=sheet_url or "",
    )
    result = await preview_plan_review_grid(
        db,
        grid=grid,
        file_name=spreadsheet_title,
        sheet_name=sheet_title,
    )
    filled = build_grid_review_workbook(grid, result=result)
    return (
        to_preview_schema(result),
        filled,
        f"{spreadsheet_title}-预审回填.xlsx",
    )


@router.post(
    "/material-prices/plan-review/preview",
    summary="申购单预审",
    description=(
        "上传五金申购单 Excel 或粘贴飞书电子表格链接，仅对阀门与法兰行按采购标准"
        "逐行审核（阀门需公称压力/DN/执行标准，法兰需类型/DN/压力/密封面/材质/"
        "执行标准），其余物料行不进结果。返回逐行结论与缺项提示。只读不写库。"
    ),
    response_model=PlanReviewPreviewApiResponse,
)
async def preview_plan_review_records(
    _admin: AdminUser,
    file: UploadFile | None = File(None, description="申购单 Excel"),
    sheet_url: str | None = Form(None, description="飞书电子表格链接"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    content: bytes | None = None
    filename = "飞书电子表格"
    if file is not None and (file.filename or ""):
        filename, content = await read_upload_secure(
            file,
            max_bytes=PLAN_REVIEW_MAX_UPLOAD_BYTES,
            allowed_extensions={".xlsx", ".xlsm", ".xls"},
            what="申购单表格",
        )
    if content is None and not sheet_url:
        raise AppException(
            status_code=422,
            message="请上传申购单表格或粘贴飞书表格链接",
        )
    try:
        result, _filled, _name = await _run_plan_review(
            db, content=content, sheet_url=sheet_url, file_name=filename
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc
    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/material-prices/plan-review/download",
    summary="下载申购单预审回填表",
    description=(
        "按与预审相同的规则（仅阀门与法兰行）重新审核后在副本上追加"
        "「预审结论」「缺项提示」两列，其余行结论留空；"
        "Excel 来源在原表副本回填，飞书表格来源生成新表；格式与合并单元格不动。"
    ),
    response_class=StreamingResponse,
)
async def download_plan_review_records(
    admin: AdminUser,
    file: UploadFile | None = File(None, description="申购单 Excel"),
    sheet_url: str | None = Form(None, description="飞书电子表格链接"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    content: bytes | None = None
    filename = "飞书电子表格"
    if file is not None and (file.filename or ""):
        filename, content = await read_upload_secure(
            file,
            max_bytes=PLAN_REVIEW_MAX_UPLOAD_BYTES,
            allowed_extensions={".xlsx", ".xlsm", ".xls"},
            what="申购单表格",
        )
    if content is None and not sheet_url:
        raise AppException(
            status_code=422,
            message="请上传申购单表格或粘贴飞书表格链接",
        )
    try:
        result, filled, output_name = await _run_plan_review(
            db, content=content, sheet_url=sheet_url, file_name=filename
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc

    await record_audit_log(
        db,
        action="procurement_plan_reviewed",
        user_id=admin.id,
        resource_type="procurement_material_price",
        extra={
            "file_name": filename,
            "total_rows": len(result.rows),
            "counts": result.counts,
        },
    )
    await db.commit()
    encoded_filename = quote(output_name, safe="")
    return StreamingResponse(
        iter([filled]),
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}",
            "X-Review-Total": str(len(result.rows)),
        },
    )


@router.get(
    "/material-prices/{material_code}",
    summary="获取物料价格详情",
    description="返回指定物料按年度和单位分组的价格汇总与全部价格记录。",
    response_model=MaterialPriceDetailApiResponse,
)
async def get_material_price_record(
    material_code: str,
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        detail = await get_material_price_detail(db, material_code)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(data=detail.model_dump(mode="json"))


@router.post(
    "/hardware-plan/check",
    summary="核对五金月计划库存",
    description=(
        "上传五金月计划表格（xlsx/xls），自动识别表头并按物料编码比对仓储五金各"
        "库存地点的结存量，逐行返回库存情况。只读分析，不保存计划。"
    ),
    response_model=HardwarePlanCheckApiResponse,
    responses={
        413: {"description": "表格文件超过大小限制"},
        422: procurement_error_response(
            ProcurementErrorCode.INVALID_TABLE,
            ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED,
        ),
        503: procurement_error_response(
            ProcurementErrorCode.HARDWARE_STOCK_NOT_SYNCED,
            ProcurementErrorCode.HARDWARE_PLAN_AI_UNAVAILABLE,
        ),
    },
)
async def check_hardware_plan_stock(
    file: UploadFile = File(..., description="五金月计划表格"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    filename, content = await read_upload_secure(
        file,
        max_bytes=HARDWARE_PLAN_MAX_UPLOAD_BYTES,
        allowed_extensions={".xlsx", ".xls"},
        what="五金月计划表格",
    )
    try:
        result = await check_hardware_plan(
            db,
            content=content,
            extension=Path(filename).suffix.lower(),
            file_name=filename,
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc

    return success_response(data=result.model_dump(mode="json"))


@router.post(
    "/hardware-plan/result",
    summary="下载五金计划核对结果",
    description=(
        "按核对结果在原表副本末尾追加「库存情况」「建议采购数量」两列，"
        "其余内容与格式保持原样，返回核对后的表格文件。"
    ),
    responses={
        413: {"description": "表格文件超过大小限制"},
        422: procurement_error_response(
            ProcurementErrorCode.INVALID_TABLE,
            ProcurementErrorCode.HARDWARE_PLAN_UNRECOGNIZED,
        ),
        503: procurement_error_response(
            ProcurementErrorCode.HARDWARE_STOCK_NOT_SYNCED,
            ProcurementErrorCode.HARDWARE_PLAN_AI_UNAVAILABLE,
        ),
    },
)
async def download_hardware_plan_result(
    file: UploadFile = File(..., description="五金月计划表格"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    filename, content = await read_upload_secure(
        file,
        max_bytes=HARDWARE_PLAN_MAX_UPLOAD_BYTES,
        allowed_extensions={".xlsx", ".xls"},
        what="五金月计划表格",
    )
    try:
        payload, output_name = await render_hardware_plan_workbook(
            db,
            content=content,
            extension=Path(filename).suffix.lower(),
            file_name=filename,
        )
    except ProcurementOperationError as exc:
        raise exc.as_http_error() from exc

    encoded_filename = quote(output_name, safe="")
    return StreamingResponse(
        iter([payload]),
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}",
        },
    )
