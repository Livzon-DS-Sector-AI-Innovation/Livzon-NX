import base64
from datetime import date
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import get_settings
from app.modules.agent.tools import BusinessPreviewChanged, ToolContext, agent_tool
from app.modules.procurement.contract_generator import (
    TEMPLATE_DIR,
    TEMPLATE_FILES,
    generate_contract,
    get_contract_template_metadata,
)
from app.modules.procurement.error_contract import ProcurementOperationError
from app.modules.procurement.material_source import (
    MaterialSourceError,
    list_material_catalog,
)
from app.modules.procurement.office_revision import (
    OfficeRevisionCommit,
    OfficeRevisionInput,
    OfficeRevisionStaleError,
    apply_office_revision,
    office_revision_pilot_department,
    review_office_revision,
)
from app.modules.procurement.page_access import (
    assert_approval_responsibility,
    assert_request_scope,
    constrain_contract_category,
)
from app.modules.procurement.replenishment import (
    BasisInput,
    ReplenishmentBasis,
    ReplenishmentCommit,
    commit_replenishment,
    read_basis,
)
from app.modules.procurement.schemas import (
    ContractCategory,
    ContractGenerateRequest,
    ContractRecordResponse,
    InvoiceRecognitionRecordResponse,
    MaterialCatalogRecordResponse,
    PurchaseApprovalRequest,
    PurchaseApprovalResult,
    PurchaseApprovalRole,
    PurchaseApprovalView,
    PurchaseOrderLineResponse,
    PurchaseRequestCategory,
    PurchaseRequestCreate,
    PurchaseRequestItemInput,
    PurchaseRequestResponse,
    PurchaseRequestStatus,
    PurchaseRequestUpdate,
    SupplierResponse,
)
from app.modules.procurement.service import (
    approve_purchase_request,
    export_purchase_order_lines_xlsx,
    get_purchase_request,
    list_contract_records,
    list_invoice_recognition_records,
    list_purchase_order_lines,
    list_purchase_requests,
    list_suppliers,
    reject_purchase_request,
    submit_purchase_request,
)
from app.modules.procurement.service import (
    create_purchase_request as create_purchase_request_service,
)
from app.modules.procurement.service import (
    update_purchase_request as update_purchase_request_service,
)
from app.platform.identity.page_policy import PAGES_BY_MODULE

_PROCUREMENT_PAGES = PAGES_BY_MODULE["procurement"]
_REQUEST_PAGE_KEYS = tuple(
    page.page_key
    for page in _PROCUREMENT_PAGES
    if page.route_path.startswith("/purchasing/request/")
)
_APPROVAL_PAGE_KEYS = tuple(
    page.page_key
    for page in _PROCUREMENT_PAGES
    if page.route_path.startswith("/purchasing/approval/")
)
_CONTRACT_PAGE_KEYS = tuple(
    page.page_key
    for page in _PROCUREMENT_PAGES
    if page.route_path.startswith("/purchasing/contract-generation/")
)
# Only effective menu pages are eligible to authorize tools.
_SUPPLIER_PAGE_KEYS = tuple(
    page.page_key
    for page in _PROCUREMENT_PAGES
    if page.route_path == "/purchasing/supplier"
)
_RAW_REQUEST_PAGE_KEYS = tuple(
    page.page_key for page in _PROCUREMENT_PAGES
    if page.route_path == "/purchasing/request/raw-auxiliary"
)
_OFFICE_REQUEST_PAGE_KEYS = tuple(
    page.page_key for page in _PROCUREMENT_PAGES
    if page.route_path == "/purchasing/request/office"
)
_ORDER_PAGE_KEYS = tuple(
    page.page_key
    for page in _PROCUREMENT_PAGES
    if page.route_path == "/purchasing/order"
)


class PageInput(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class InvoiceRecordsInput(PageInput):
    keyword: str | None = None
    seller_name: str | None = None
    invoice_number: str | None = None


class MaterialCatalogInput(PageInput):
    keyword: str | None = Field(default=None, max_length=100)
    material_code: str | None = Field(default=None, max_length=255)
    material_description: str | None = Field(default=None, max_length=255)
    rule_model: str | None = Field(default=None, max_length=255)


class ContractRecordsInput(PageInput):
    keyword: str | None = Field(default=None, max_length=100)


@agent_tool(
    name="procurement.list_material_catalog",
    summary="查询采购物料库",
    input_model=MaterialCatalogInput,
    method="GET",
    path="/procurement/material-catalog",
    page_keys=("purchasing:material-library",),
)
async def list_material_catalog_records(
    context: ToolContext,
    data: MaterialCatalogInput,
) -> dict[str, Any]:
    try:
        rows, total, _ = await list_material_catalog(context.db, **data.model_dump())
    except MaterialSourceError as exc:
        raise HTTPException(exc.status_code, exc.public_message) from exc
    return {
        "data": [
            MaterialCatalogRecordResponse.model_validate(row).model_dump(mode="json")
            for row in rows
        ],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="procurement.list_contract_records",
    summary="查询采购合同汇总",
    input_model=ContractRecordsInput,
    method="GET",
    path="/procurement/contracts",
    page_keys=("purchasing:contract-summary",),
    sensitivity="sensitive",
)
async def list_contract_record_summaries(
    context: ToolContext,
    data: ContractRecordsInput,
) -> dict[str, Any]:
    rows, total = await list_contract_records(context.db, **data.model_dump())
    return {
        "data": [
            ContractRecordResponse.model_validate(row).model_dump(mode="json")
            for row in rows
        ],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


class SupplierListInput(PageInput):
    keyword: str | None = None
    supplier_name: str | None = None
    material_name: str | None = None
    purchase_category: str | None = None


class PurchaseRequestListInput(PageInput):
    category: PurchaseRequestCategory | None = Field(
        default=None,
        description="采购类别编码，例如 office。未指定时沿用授权采购菜单的类别。",
    )
    status: str | None = None
    approval_role: PurchaseApprovalRole | None = None
    approval_view: PurchaseApprovalView = PurchaseApprovalView.pending
    keyword: str | None = None


class PurchaseRequestIdInput(BaseModel):
    request_id: UUID


class PurchaseRequestCreateInput(PurchaseRequestCreate):
    pass


class PurchaseDraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    category: PurchaseRequestCategory
    request_department: str = Field(min_length=1, max_length=200)
    request_date: date
    items: list[PurchaseRequestItemInput] = Field(min_length=1, max_length=10)


class ApprovalQueueInput(PageInput):
    category: PurchaseRequestCategory
    approval_role: PurchaseApprovalRole
    approval_view: PurchaseApprovalView = PurchaseApprovalView.pending
    keyword: str | None = Field(default=None, max_length=100)


@agent_tool(
    name="procurement.list_approval_queue",
    summary="查询采购审批岗位的待办或历史",
    input_model=ApprovalQueueInput,
    method="GET", path="/procurement/purchase-requests",
    page_keys=_APPROVAL_PAGE_KEYS,
)
async def list_approval_queue(
    context: ToolContext, data: ApprovalQueueInput,
) -> dict[str, Any]:
    assert_approval_responsibility(data.approval_role.value, "")
    rows, total = await list_purchase_requests(
        context.db, category=data.category.value, approval_role=data.approval_role,
        approval_view=data.approval_view, keyword=data.keyword, page=data.page,
        page_size=data.page_size,
    )
    return {
        "data": [_purchase_request(row) for row in rows],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="procurement.create_purchase_draft",
    runtime_editable=(
        "request_department", "request_date", "items.*.quantity",
        "items.*.unit_price", "items.*.purpose", "items.*.remarks",
    ),
    summary="创建采购申请草稿",
    input_model=PurchaseDraftInput,
    write=True, runtime_write="transaction", workflow_allowed=False,
    method="POST", path="/procurement/purchase-requests",
    page_keys=_REQUEST_PAGE_KEYS,
)
async def create_purchase_draft(
    context: ToolContext, data: PurchaseDraftInput,
) -> dict[str, str]:
    await assert_request_scope(
        context.db, category=data.category.value, department=data.request_department,
    )
    result = await create_purchase_request_service(
        context.db, PurchaseRequestCreate(**data.model_dump()),
        request_id=context.confirmation_id,
    )
    return {"id": str(result.id)}


class PurchaseRequestUpdateInput(PurchaseRequestUpdate):
    request_id: UUID


class PurchaseApprovalInput(PurchaseApprovalRequest):
    request_id: UUID


class PurchaseOrderInput(PageInput):
    category: str | None = None
    year: int = Field(..., ge=2000, le=2100)
    month: int = Field(..., ge=1, le=12)


class PurchaseOrderExportInput(BaseModel):
    category: str | None = None
    year: int = Field(..., ge=2000, le=2100)
    month: int = Field(..., ge=1, le=12)


class ContractTemplateInput(BaseModel):
    category: ContractCategory


def _purchase_request(value: PurchaseRequestResponse) -> dict[str, Any]:
    return value.model_dump(mode="json")


def _purchase_order(value: PurchaseOrderLineResponse) -> dict[str, Any]:
    return value.model_dump(mode="json")


def _artifact_response(
    *,
    filename: str,
    content_type: str,
    content: bytes,
    operation: str,
) -> dict[str, Any]:
    disposition = f"attachment; filename*=utf-8''{quote(filename, safe='')}"
    return {
        "content_type": content_type,
        "content_disposition": disposition,
        "size": len(content),
        "operation": operation,
        "artifact": {
            "kind": "file",
            "filename": filename,
            "content_type": content_type,
            "base64": base64.b64encode(content).decode("ascii"),
            "size": len(content),
        },
    }


def _contract_template_info(category: ContractCategory) -> dict[str, Any]:
    metadata = get_contract_template_metadata(category)
    template_file = TEMPLATE_FILES[category]
    template_path = TEMPLATE_DIR / template_file
    fields = [field.model_dump(mode="json") for field in metadata.fields]
    required_fields = [field["name"] for field in fields if field.get("required")]
    return {
        "category": metadata.category.value,
        "label": metadata.label,
        "template": {
            "file": template_file,
            "exists": template_path.exists(),
            "size": template_path.stat().st_size if template_path.exists() else 0,
        },
        "fields": fields,
        "required_fields": required_fields,
        "item_required_fields": ["name", "quantity", "unit_price"],
        "generate_required_fields": [
            "title",
            "category",
            "contract_number",
            "contract_date",
            "items",
        ],
        "notes": (
            "生成合同时必须提供 title 合同标题并至少提供一条 items 明细；"
            "items 每条至少需要 "
            "name、quantity、unit_price。seller 字段可逐项补充，未提供时为空。"
        ),
    }


@agent_tool(
    name="procurement.list_invoice_records",
    summary="查询发票识别记录",
    input_model=InvoiceRecordsInput,
    method="GET",
    path="/procurement/invoices/recognition-records",
    page_keys=("purchasing:invoice-recognition",),
)
async def list_invoice_records(
    context: ToolContext, data: InvoiceRecordsInput
) -> dict[str, Any]:
    records, total = await list_invoice_recognition_records(
        context.db,
        keyword=data.keyword,
        seller_name=data.seller_name,
        invoice_number=data.invoice_number,
        page=data.page,
        page_size=data.page_size,
    )
    return {
        "data": [
            InvoiceRecognitionRecordResponse.model_validate(record).model_dump(
                mode="json"
            )
            for record in records
        ],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="procurement.list_suppliers",
    summary="查询供应商清单",
    input_model=SupplierListInput,
    method="GET",
    path="/procurement/suppliers",
    page_keys=_SUPPLIER_PAGE_KEYS,
    input_schema={
        "params": {
            "keyword": "跨供应商、物料、厂家、品类和原始字段关键词",
            "supplier_name": "供应商名称模糊查询",
            "material_name": "物料名称模糊查询",
            "purchase_category": "采购品类名称精确查询",
            "page": "页码，默认 1",
            "page_size": "每页条数，默认 20，最大 100",
        }
    },
    output_hint="返回供应商代码、供应商名称、物料、厂家、品类和导入原始字段。",
)
async def list_supplier_records(
    context: ToolContext, data: SupplierListInput
) -> dict[str, Any]:
    suppliers, total, columns = await list_suppliers(
        context.db,
        keyword=data.keyword,
        supplier_name=data.supplier_name,
        material_name=data.material_name,
        purchase_category=data.purchase_category,
        page=data.page,
        page_size=data.page_size,
    )
    return {
        "data": [
            SupplierResponse.model_validate(supplier).model_dump(mode="json")
            for supplier in suppliers
        ],
        "meta": {
            "page": data.page,
            "page_size": data.page_size,
            "total": total,
            "columns": columns,
        },
    }


@agent_tool(
    name="procurement.list_purchase_requests",
    summary="查询采购申请",
    input_model=PurchaseRequestListInput,
    method="GET",
    path="/procurement/purchase-requests",
    page_keys=_REQUEST_PAGE_KEYS,
    output_hint=(
        "采购类别由授权菜单约束。category 使用业务编码，例如办公用品是 office。"
    ),
)
async def list_purchase_request_records(
    context: ToolContext, data: PurchaseRequestListInput
) -> dict[str, Any]:
    requests, total = await list_purchase_requests(
        context.db,
        category=data.category,
        status=data.status,
        approval_role=data.approval_role,
        approval_view=data.approval_view,
        keyword=data.keyword,
        page=data.page,
        page_size=data.page_size,
    )
    return {
        "data": [_purchase_request(request) for request in requests],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="procurement.get_purchase_request",
    summary="查看采购申请详情",
    input_model=PurchaseRequestIdInput,
    method="GET",
    path="/procurement/purchase-requests/{request_id}",
    page_keys=_REQUEST_PAGE_KEYS,
)
async def get_purchase_request_record(
    context: ToolContext, data: PurchaseRequestIdInput
) -> dict[str, Any]:
    return _purchase_request(await get_purchase_request(context.db, data.request_id))


@agent_tool(
    name="procurement.review_rejected_office_purchase",
    summary="核对办公用品采购驳回意见、明细及数量修正差额",
    input_model=OfficeRevisionInput,
    method="GET", path="/procurement/purchase-requests/{request_id}",
    page_keys=_OFFICE_REQUEST_PAGE_KEYS,
    model_result_fields=("status", "request_date", "item_count"),
    output_hint=(
        "按原申请编号查看驳回意见和明细。只核对时不传 edits。"
        "要求看更改差额时，edits 仅填用户明确给出的明细序号和新数量。"
    ),
)
async def review_rejected_office_purchase(
    context: ToolContext, data: OfficeRevisionInput,
) -> dict[str, Any]:
    try:
        review = await review_office_revision(context.db, data)
    except ProcurementOperationError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    source = review.source
    summary = (
        f"{source.request_department}的办公用品采购申请，"
        f"当前合计 {source.total_amount} 元。"
    )
    display = {
        "原采购申请编号": str(source.id),
        "申购部门": source.request_department,
        "驳回意见": review.rejection or "未登记驳回意见",
        "原合计金额（元）": str(source.total_amount),
        "修改后合计金额（元）": str(review.new_total),
        "金额差额（元）": str(review.new_total - source.total_amount),
        "数量变更": [
            {
                "序号": change.sequence, "商品": change.product_name,
                "单位": change.unit,
                "原数量": str(change.old_quantity), "新数量": str(change.new_quantity),
                "单价（元）": str(change.unit_price),
                "原金额（元）": str(change.old_amount),
                "新金额（元）": str(change.new_amount),
            }
            for change in review.changes
        ],
        "保存效果": "修正原单数量，保留驳回状态及审批记录。",
    }
    arguments = None
    if source.status != PurchaseRequestStatus.rejected:
        summary += "当前未处于驳回状态，本轮无法保存数量修正。"
    elif review.changes:
        summary += (
            f"拟修正 {len(review.changes)} 条明细，修改后合计 {review.new_total} 元。"
            "确认后保存原单，仍为已驳回。"
        )
        arguments = OfficeRevisionCommit(
            **data.model_dump(), basis=review.basis(),
        ).model_dump(mode="json")
    else:
        summary += "本次没有待保存的数量变更。"
    return {
        "summary": summary,
        "confirmation_arguments": arguments,
        "display_arguments": display,
        "status": source.status.value,
        "request_date": source.request_date.isoformat(),
        "item_count": len(source.items),
        "data": [
            {
                "sequence": item.sequence, "product_name": item.product_name,
                "quantity": str(item.quantity), "unit": item.unit,
                "unit_price": str(item.unit_price),
                "total_amount": str(item.total_amount),
            }
            for item in source.items[:40]
        ],
    }


@agent_tool(
    name="procurement.correct_rejected_office_quantities",
    summary="保存驳回办公用品采购申请的数量修正",
    input_model=OfficeRevisionCommit,
    method="PUT", path="/procurement/purchase-requests/{request_id}",
    page_keys=_OFFICE_REQUEST_PAGE_KEYS,
    write=True, runtime_write="transaction", workflow_allowed=False,
    runtime_preview="procurement.review_rejected_office_purchase",
    pilot_department=office_revision_pilot_department,
    output_hint=(
        "用户明确要求确认后保存原单数量修正时使用。"
        "只需原申请编号和用户明确指定的明细序号、新数量。"
        "金额由系统计算，操作不会新建申请或提交审批。"
    ),
)
async def correct_rejected_office_quantities(
    context: ToolContext, data: OfficeRevisionCommit,
) -> dict[str, str]:
    if context.confirmation_id is None:
        raise HTTPException(403, "保存数量修正需要确认")
    try:
        request_id = await apply_office_revision(context.db, data)
    except OfficeRevisionStaleError as exc:
        raise BusinessPreviewChanged() from exc
    except ProcurementOperationError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    receipt = await get_purchase_request(context.db, request_id)
    return {
        "id": str(receipt.id), "status": receipt.status.value,
        "total_amount": str(receipt.total_amount),
    }


@agent_tool(
    name="procurement.create_purchase_request",
    summary="创建采购申请",
    input_model=PurchaseRequestCreateInput,
    write=True,
    risk_level="medium",
    method="POST",
    path="/procurement/purchase-requests",
    page_keys=_REQUEST_PAGE_KEYS,
)
async def create_purchase_request(
    context: ToolContext, data: PurchaseRequestCreateInput
) -> dict[str, Any]:
    return _purchase_request(await create_purchase_request_service(context.db, data))


@agent_tool(
    name="procurement.update_purchase_request",
    summary="更新采购申请",
    input_model=PurchaseRequestUpdateInput,
    write=True,
    risk_level="medium",
    method="PUT",
    path="/procurement/purchase-requests/{request_id}",
    page_keys=_REQUEST_PAGE_KEYS,
)
async def update_purchase_request(
    context: ToolContext, data: PurchaseRequestUpdateInput
) -> dict[str, Any]:
    payload = PurchaseRequestUpdate.model_validate(
        data.model_dump(exclude={"request_id"})
    )
    return _purchase_request(
        await update_purchase_request_service(context.db, data.request_id, payload)
    )


@agent_tool(
    name="procurement.submit_purchase_request",
    summary="提交采购申请",
    input_model=PurchaseRequestIdInput,
    write=True,
    risk_level="medium",
    method="POST",
    path="/procurement/purchase-requests/{request_id}/submit",
    page_keys=_REQUEST_PAGE_KEYS,
)
async def submit_purchase_request_record(
    context: ToolContext, data: PurchaseRequestIdInput
) -> dict[str, Any]:
    return _purchase_request(await submit_purchase_request(context.db, data.request_id))


@agent_tool(
    name="procurement.approve_purchase_request",
    summary="审批通过采购申请",
    input_model=PurchaseApprovalInput,
    write=True,
    risk_level="high",
    workflow_allowed=False,
    human_decision_required=True,
    method="POST",
    path="/procurement/purchase-requests/{request_id}/approve",
    page_keys=_APPROVAL_PAGE_KEYS,
    sensitive_action="approve",
)
async def approve_purchase_request_record(
    context: ToolContext, data: PurchaseApprovalInput
) -> dict[str, Any]:
    payload = data.model_copy(update={"result": PurchaseApprovalResult.approved})
    return _purchase_request(
        await approve_purchase_request(context.db, data.request_id, payload)
    )


@agent_tool(
    name="procurement.reject_purchase_request",
    summary="驳回采购申请",
    input_model=PurchaseApprovalInput,
    write=True,
    risk_level="high",
    workflow_allowed=False,
    human_decision_required=True,
    method="POST",
    path="/procurement/purchase-requests/{request_id}/reject",
    page_keys=_APPROVAL_PAGE_KEYS,
    sensitive_action="reject",
)
async def reject_purchase_request_record(
    context: ToolContext, data: PurchaseApprovalInput
) -> dict[str, Any]:
    payload = data.model_copy(update={"result": PurchaseApprovalResult.rejected})
    return _purchase_request(
        await reject_purchase_request(context.db, data.request_id, payload)
    )


@agent_tool(
    name="procurement.list_purchase_orders",
    summary="查询采购订单",
    input_model=PurchaseOrderInput,
    method="GET",
    path="/procurement/purchase-orders",
    page_keys=_ORDER_PAGE_KEYS,
)
async def list_purchase_order_records(
    context: ToolContext, data: PurchaseOrderInput
) -> dict[str, Any]:
    lines, total = await list_purchase_order_lines(
        context.db,
        category=data.category,
        year=data.year,
        month=data.month,
        page=data.page,
        page_size=data.page_size,
    )
    return {
        "data": [_purchase_order(line) for line in lines],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="procurement.export_purchase_orders",
    summary="导出采购订单",
    input_model=PurchaseOrderExportInput,
    method="GET",
    path="/procurement/purchase-orders/export",
    page_keys=_ORDER_PAGE_KEYS,
    sensitive_action="sensitive_export",
)
async def export_purchase_orders(
    context: ToolContext, data: PurchaseOrderExportInput
) -> dict[str, Any]:
    content = await export_purchase_order_lines_xlsx(
        context.db,
        category=data.category,
        year=data.year,
        month=data.month,
    )
    filename = f"采购订单_{data.year}-{data.month:02d}.xlsx"
    return _artifact_response(
        filename=filename,
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        content=content,
        operation="procurement.export_purchase_orders",
    )


@agent_tool(
    name="procurement.list_contract_templates",
    summary="查询四类合同模板字段",
    method="GET",
    path="/procurement/contracts/templates",
    page_keys=_CONTRACT_PAGE_KEYS,
)
async def list_contract_templates(context: ToolContext, _: BaseModel) -> dict[str, Any]:
    allowed_category = constrain_contract_category()
    return {
        "templates": [
            _contract_template_info(category)
            for category in ContractCategory
            if allowed_category is None or category == allowed_category
        ],
        "generate_operation": "procurement.generate_contract",
        "template_lookup_operation": "procurement.get_contract_template",
    }


@agent_tool(
    name="procurement.get_contract_template",
    summary="查询合同模板",
    input_model=ContractTemplateInput,
    method="GET",
    path="/procurement/contracts/templates/{category}",
    page_keys=_CONTRACT_PAGE_KEYS,
)
async def get_contract_template(
    context: ToolContext, data: ContractTemplateInput
) -> dict[str, Any]:
    constrain_contract_category(data.category)
    return _contract_template_info(data.category)


@agent_tool(
    name="procurement.generate_contract",
    summary="生成采购合同",
    input_model=ContractGenerateRequest,
    write=True,
    risk_level="medium",
    method="POST",
    path="/procurement/contracts/generate",
    page_keys=_CONTRACT_PAGE_KEYS,
)
async def generate_purchase_contract(
    context: ToolContext, data: ContractGenerateRequest
) -> dict[str, Any]:
    constrain_contract_category(data.category)
    buffer, filename, media_type = generate_contract(data)
    return _artifact_response(
        filename=filename,
        content_type=media_type,
        content=buffer.getvalue(),
        operation="procurement.generate_contract",
    )


@agent_tool(
    name="procurement.get_replenishment_basis",
    summary="核对原辅料补货的采购申请与订单记录",
    input_model=BasisInput,
    method="GET",
    path="/procurement/purchase-requests",
    page_keys=_RAW_REQUEST_PAGE_KEYS,
)
async def get_replenishment_basis(
    context: ToolContext, data: BasisInput,
) -> ReplenishmentBasis:
    return await read_basis(context.db, data)


@agent_tool(
    name="procurement.submit_replenishment",
    summary="确认后创建补货采购申请并提交人工审批",
    input_model=ReplenishmentCommit,
    method="POST",
    path="/procurement/purchase-requests",
    page_keys=_RAW_REQUEST_PAGE_KEYS,
    write=True,
    confirmation_required=True,
    workflow_allowed=False,
    idempotent=True,
)
async def submit_replenishment(
    context: ToolContext, data: ReplenishmentCommit,
) -> dict[str, Any]:
    settings = get_settings()
    if (
        not settings.agent_procurement_write_enabled
        or context.confirmation_id is None
        or context.raw_request.execution_context.get("source") != "runtime_purchase"
    ):
        raise HTTPException(403, "补货采购写入仅在已启用的隔离试验中开放")
    result = await commit_replenishment(
        context.db, data, action_id=context.confirmation_id,
        trace_id=context.raw_request.trace_id,
    )
    return result.model_dump(mode="json")
