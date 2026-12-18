"""Procurement request and response schemas live here."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.modules.procurement.request_amounts import (
    PURCHASE_OPERAND_LIMIT,
    normalize_purchase_operand,
)


class InvoiceLineItem(BaseModel):
    project_name: str | None = Field(None, description="项目名称")
    unit: str | None = Field(None, description="单位")
    quantity: Decimal | None = Field(None, description="数量")


class InvoiceRecognitionResult(BaseModel):
    invoice_number: str | None = Field(None, description="发票号码")
    invoice_date: str | None = Field(None, description="开票日期")
    seller_name: str | None = Field(None, description="销售方名称")
    total_tax_amount: Decimal | None = Field(None, description="税额合计")
    total_amount_with_tax_small: Decimal | None = Field(
        None,
        description="价税合计（小写）",
    )
    line_items: list[InvoiceLineItem] = Field(
        default_factory=list,
        description="发票明细",
    )
    raw_text: str = Field("", description="PDF 文本层原文")


class InvoiceRecognitionRecordResponse(InvoiceRecognitionResult):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="识别记录 ID")
    file_name: str = Field(..., description="上传文件名")
    include_details: bool = Field(False, description="是否开启明细识别")
    created_at: datetime | None = Field(None, description="识别时间")


class InvoiceRecognitionResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: InvoiceRecognitionRecordResponse
    meta: dict[str, Any] | None = None


class InvoiceRecognitionRecordListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[InvoiceRecognitionRecordResponse]
    meta: dict[str, Any] | None = None


class InvoiceRecognitionRecordDeleteRequest(BaseModel):
    ids: list[UUID] = Field(default_factory=list, description="识别记录 ID 列表")


class InvoiceRecognitionRecordDeleteResult(BaseModel):
    success_count: int = Field(0, description="成功删除数量")
    fail_count: int = Field(0, description="删除失败数量")


class InvoiceRecognitionRecordDeleteResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: InvoiceRecognitionRecordDeleteResult | None = None
    meta: dict[str, Any] | None = None


class SupplierResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="供应商清单记录 ID")
    supplier_code: str = Field("", description="供应商代码")
    supplier_name: str = Field("", description="供应商名称")
    material_code: str = Field("", description="物料编码")
    material_name: str = Field("", description="物料名称")
    manufacturer_code: str = Field("", description="生产厂家编码")
    manufacturer_name: str = Field("", description="生产厂家名称")
    purchase_category: str = Field("", description="采购品类名称")
    last_updated_by: str = Field("", description="最后更新人")
    last_updated_date: date | None = Field(None, description="最后更新日期")
    import_file_name: str = Field("", description="导入文件名")
    import_sheet_name: str = Field("", description="导入工作表")
    import_row_number: int = Field(..., description="导入文件行号")
    import_columns: list[str] = Field(default_factory=list, description="导入字段")
    raw_data: dict[str, Any] = Field(default_factory=dict, description="原始行数据")
    short_name: str = Field("", description="供应商简称")
    credit_code: str = Field("", description="统一社会信用代码")
    business_model: str = Field("", description="经营模式")
    registered_address: str = Field("", description="注册地址")
    business_scope: str = Field("", description="营业范围")
    bank_name: str = Field("", description="银行名称")
    bank_branch_name: str = Field("", description="开户行名称")
    bank_account: str = Field("", description="银行账号")
    account_name: str = Field("", description="账户名称")
    bank_line_number: str = Field("", description="银行行号")
    bank_province: str = Field("", description="银行省份")
    bank_city: str = Field("", description="银行城市")
    contact_name: str = Field("", description="联系人")
    contact_phone: str = Field("", description="联系方式")
    created_at: datetime | None = Field(None, description="导入时间")
    updated_at: datetime | None = Field(None, description="更新时间")

    @model_validator(mode="after")
    def fill_profile_from_raw(self) -> Self:
        raw = self.raw_data or {}
        pairs = (
            ("short_name", "供应商简称"),
            ("credit_code", "统一社会信用代码"),
            ("business_model", "经营模式"),
            ("registered_address", "注册地址"),
            ("business_scope", "营业范围"),
            ("bank_name", "银行名称"),
            ("bank_branch_name", "开户行名称"),
            ("bank_account", "银行账号"),
            ("account_name", "账户名称"),
            ("bank_line_number", "银行行号"),
            ("bank_province", "银行省份"),
            ("bank_city", "银行城市"),
            ("contact_name", "联系人"),
            ("contact_phone", "联系方式"),
        )
        for field_name, label in pairs:
            if not getattr(self, field_name) and raw.get(label) not in (None, ""):
                setattr(self, field_name, str(raw[label]))
        if not self.supplier_code and raw.get("供应商编码"):
            self.supplier_code = str(raw["供应商编码"])
        if not self.supplier_name and raw.get("供应商全称"):
            self.supplier_name = str(raw["供应商全称"])
        return self


class SupplierListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[SupplierResponse]
    meta: dict[str, Any] | None = None


class SupplierRecordApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: SupplierResponse | None = None
    meta: dict[str, Any] | None = None


class SupplierImportResult(BaseModel):
    imported_count: int = Field(0, description="导入记录数")
    created_count: int = Field(0, description="新增供应商数")
    updated_count: int = Field(0, description="补充更新的供应商数")
    removed_count: int = Field(0, description="清洗掉的不完整供应商数")
    columns: list[str] = Field(default_factory=list, description="导入字段")
    recognized_fields: list[str] = Field(
        default_factory=list, description="识别出的字段"
    )
    recognized_by: str = Field("rules", description="rules 或 rules+ai")
    file_name: str = Field("", description="导入文件名")
    sheet_name: str = Field("", description="导入工作表")


class SupplierProfileUpdate(BaseModel):
    supplier_code: str = Field("", max_length=100, description="供应商编码")
    supplier_name: str = Field("", max_length=255, description="供应商全称")
    short_name: str = Field("", max_length=255, description="供应商简称")
    credit_code: str = Field("", max_length=64, description="统一社会信用代码")
    business_model: str = Field("", max_length=100, description="经营模式")
    registered_address: str = Field("", description="注册地址")
    business_scope: str = Field("", description="营业范围")
    bank_name: str = Field("", max_length=255, description="银行名称")
    bank_branch_name: str = Field("", max_length=255, description="开户行名称")
    bank_account: str = Field("", max_length=64, description="银行账号")
    account_name: str = Field("", max_length=255, description="账户名称")
    bank_line_number: str = Field("", max_length=32, description="银行行号")
    bank_province: str = Field("", max_length=64, description="银行省份")
    bank_city: str = Field("", max_length=64, description="银行城市")
    contact_name: str = Field("", max_length=100, description="联系人")
    contact_phone: str = Field("", max_length=32, description="联系方式")


class SupplierImportResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: SupplierImportResult
    meta: dict[str, Any] | None = None


class PurchaseRequestCategory(StrEnum):
    hardware = "hardware"
    computer = "computer"
    office = "office"
    raw_auxiliary = "raw-auxiliary"
    chemical_glass = "chemical-glass"
    electrical = "electrical"
    advertising_printing = "advertising-printing"
    fire = "fire"
    packaging = "packaging"
    labor_special = "labor-special"
    labor_miscellaneous = "labor-miscellaneous"
    urgent = "urgent"


MATERIAL_FIELD_PURCHASE_CATEGORIES = frozenset(
    {
        PurchaseRequestCategory.hardware,
        PurchaseRequestCategory.electrical,
        PurchaseRequestCategory.chemical_glass,
        PurchaseRequestCategory.raw_auxiliary,
        PurchaseRequestCategory.packaging,
        PurchaseRequestCategory.labor_special,
        PurchaseRequestCategory.labor_miscellaneous,
        PurchaseRequestCategory.fire,
    }
)

NORMAL_PURCHASE_CATEGORIES = frozenset(
    category
    for category in PurchaseRequestCategory
    if category is not PurchaseRequestCategory.urgent
)


class PurchaseRequestImportSummary(BaseModel):
    request_id: UUID = Field(..., description="生成的采购申请草稿 ID")
    sheet_name: str = Field("", description="来源工作表")
    category: PurchaseRequestCategory = Field(..., description="采购分类")
    category_label: str = Field("", description="采购分类名称")
    category_source: str = Field(
        "sheet_name",
        description="采购类型来源：column=表内采购类型列，sheet_name=工作表名称，inferred=按明细字段自动推断",
    )
    request_department: str = Field("", description="申购部门")
    request_date: date = Field(..., description="申请日期")
    items_count: int = Field(..., description="导入明细条数")


class PurchaseRequestImportError(BaseModel):
    sheet_name: str = Field("", description="来源工作表")
    row: int | None = Field(None, description="文件行号；None 表示整个工作表级错误")
    message: str = Field(..., description="错误说明")


class PurchaseRequestImportResult(BaseModel):
    file_name: str = Field("", description="导入文件名")
    total_sheets: int = Field(0, description="文件工作表数（CSV 为 1）")
    imported_requests: list[PurchaseRequestImportSummary] = Field(
        default_factory=list,
        description="成功生成的采购申请草稿",
    )
    failed_rows: list[PurchaseRequestImportError] = Field(
        default_factory=list,
        description="失败的行或工作表，明细有错误时整张工作表未导入",
    )


class PurchaseRequestImportResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: PurchaseRequestImportResult
    meta: dict[str, Any] | None = None


class PurchaseRequestStatus(StrEnum):
    draft = "draft"
    pending_hardware_warehouse = "pending_hardware_warehouse"
    pending_equipment_power = "pending_equipment_power"
    pending_safety_officer = "pending_safety_officer"
    pending_department_head = "pending_department_head"
    pending_responsible_leader = "pending_responsible_leader"
    pending_supervising_leader = "pending_supervising_leader"
    pending_finance_director = "pending_finance_director"
    pending_general_manager = "pending_general_manager"
    approved = "approved"
    rejected = "rejected"


class PurchaseApprovalRole(StrEnum):
    hardware_warehouse = "hardware_warehouse"
    equipment_power = "equipment_power"
    safety_officer = "safety_officer"
    department_head = "department_head"
    responsible_leader = "responsible_leader"
    supervising_leader = "supervising_leader"
    finance_director = "finance_director"
    general_manager = "general_manager"


class PurchaseApprovalResult(StrEnum):
    approved = "approved"
    rejected = "rejected"


class PurchaseApprovalView(StrEnum):
    pending = "pending"
    completed = "completed"
    rejected = "rejected"


class PurchaseRequestItemInput(BaseModel):
    item_category: PurchaseRequestCategory | None = Field(
        None,
        description="明细采购类型，加急单必填",
    )
    product_name: str = Field("", max_length=255, description="商品名称")
    specification: str = Field("", max_length=255, description="规格")
    material_code: str = Field("", max_length=64, description="物料编码")
    material_description: str = Field(
        "",
        max_length=255,
        description="物料说明",
    )
    rule_model: str = Field("", max_length=255, description="规格型号")
    purpose: str = Field("", max_length=255, description="用途")
    material: str = Field("", max_length=255, description="材质")
    brand: str = Field("", max_length=255, description="品牌")
    quantity: Decimal = Field(
        ...,
        ge=0,
        lt=PURCHASE_OPERAND_LIMIT,
        allow_inf_nan=False,
        description="数量，按四位小数入库",
    )
    unit: str = Field("", max_length=64, description="单位")
    unit_price: Decimal = Field(
        ...,
        ge=0,
        lt=PURCHASE_OPERAND_LIMIT,
        allow_inf_nan=False,
        description="单价（元），按四位小数入库",
    )
    remarks: str = Field("", description="备注")

    @field_validator("quantity", "unit_price")
    @classmethod
    def normalize_operand(cls, value: Decimal, info: ValidationInfo) -> Decimal:
        label = "数量" if info.field_name == "quantity" else "单价"
        return normalize_purchase_operand(value, label)


class PurchaseRequestItemResponse(PurchaseRequestItemInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="明细 ID")
    sequence: int = Field(..., description="序号")
    total_amount: Decimal = Field(..., description="总额（元）")


class PurchaseApprovalRequest(BaseModel):
    approval_role: PurchaseApprovalRole = Field(..., description="审批角色")
    approver_name: str = Field("", max_length=100, description="审批人姓名")
    opinion: str = Field("", description="审批意见")
    result: PurchaseApprovalResult = Field(..., description="审批结果")
    expected_status_updated_at: AwareDatetime | None = Field(
        ...,
        description="核对申请时读取的 status_updated_at，历史记录缺少状态时间时传 null",
    )


class PurchaseRequestCreate(BaseModel):
    category: PurchaseRequestCategory = Field(..., description="采购分类")
    request_department: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="申购部门",
    )
    request_date: date = Field(..., description="申请日期")
    attachment_note: str = Field("", description="附件说明")
    items: list[PurchaseRequestItemInput] = Field(
        ...,
        min_length=1,
        description="申请明细",
    )


class PurchaseRequestUpdate(BaseModel):
    request_department: str | None = Field(
        None,
        min_length=1,
        max_length=200,
        description="申购部门",
    )
    request_date: date | None = Field(None, description="申请日期")
    attachment_note: str | None = Field(None, description="附件说明")
    items: list[PurchaseRequestItemInput] | None = Field(
        None,
        min_length=1,
        description="申请明细",
    )


class PurchaseApprovalRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="审批记录 ID")
    approval_role: PurchaseApprovalRole = Field(..., description="审批角色")
    result: PurchaseApprovalResult = Field(..., description="审批结果")
    opinion: str = Field("", description="审批意见")
    approver_name: str = Field("", description="审批人姓名")
    approval_time: datetime = Field(..., description="审批时间")


class PurchaseRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="采购申请 ID")
    category: PurchaseRequestCategory = Field(..., description="采购分类")
    request_department: str = Field(..., description="申购部门")
    request_date: date = Field(..., description="申请日期")
    attachment_note: str = Field("", description="附件说明")
    status: PurchaseRequestStatus = Field(..., description="流程状态")
    total_amount: Decimal = Field(..., description="合计金额")
    rejected_step: PurchaseApprovalRole | None = Field(None, description="驳回步骤")
    status_updated_at: datetime | None = Field(None, description="状态更新时间")
    created_at: datetime | None = Field(None, description="创建时间")
    updated_at: datetime | None = Field(None, description="更新时间")
    items: list[PurchaseRequestItemResponse] = Field(
        default_factory=list,
        description="申请明细",
    )
    approvals: list[PurchaseApprovalRecordResponse] = Field(
        default_factory=list,
        description="审批记录",
    )


class PurchaseRequestApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: PurchaseRequestResponse
    meta: dict[str, Any] | None = None


class PurchaseRequestListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[PurchaseRequestResponse]
    meta: dict[str, Any] | None = None


class PurchaseRequestDeleteResult(BaseModel):
    success_count: int = Field(0, description="成功删除数量")
    fail_count: int = Field(0, description="删除失败数量")


class PurchaseRequestDeleteResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: PurchaseRequestDeleteResult | None = None
    meta: dict[str, Any] | None = None


class PurchaseOrderLineResponse(BaseModel):
    request_id: UUID = Field(..., description="采购申请 ID")
    category: PurchaseRequestCategory = Field(..., description="采购分类")
    category_label: str = Field(..., description="采购分类名称")
    request_department: str = Field(..., description="申购部门")
    request_date: date = Field(..., description="申请日期")
    item_id: UUID = Field(..., description="申请明细 ID")
    item_sequence: int = Field(..., description="明细序号")
    item_category: PurchaseRequestCategory | None = Field(
        None,
        description="明细实际采购类型",
    )
    product_name: str = Field("", description="商品名称")
    specification: str = Field("", description="规格")
    material_code: str = Field("", description="物料编码")
    material_description: str = Field("", description="物料说明")
    rule_model: str = Field("", description="规格型号")
    purpose: str = Field("", description="用途")
    material: str = Field("", description="材质")
    brand: str = Field("", description="品牌")
    quantity: Decimal = Field(..., description="数量")
    unit: str = Field("", description="单位")
    unit_price: Decimal = Field(..., description="单价（元）")
    total_amount: Decimal = Field(..., description="金额（元）")
    remarks: str = Field("", description="备注")


class PurchaseOrderListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[PurchaseOrderLineResponse]
    meta: dict[str, Any] | None = None


class ContractCategory(StrEnum):
    fixed_assets = "fixed-assets"
    consumables = "consumables"
    hardware = "hardware"
    raw_materials = "raw-materials"


class ContractPartyInfo(BaseModel):
    name: str = Field("", description="单位名称")
    representative: str = Field("", description="法定代表人或签约代表")
    address: str = Field("", description="地址")
    postal_code: str = Field("", description="邮编")
    contact_person: str = Field("", description="联系人")
    contact_address: str = Field("", description="联系人地址")
    contact_phone: str = Field("", description="联系人电话")
    mobile: str = Field("", description="联系人手机")
    phone: str = Field("", description="电话")
    bank_name: str = Field("", description="开户行")
    bank_account: str = Field("", description="银行账号")
    tax_id: str = Field("", description="统一社会信用代码或纳税人识别号")
    bank_line_number: str = Field("", description="银行行号")
    email: str = Field("", description="邮箱")


class ContractItemInput(BaseModel):
    item_code: str = Field("", description="物料或物品编码")
    name: str = Field(..., description="商品或产品名称")
    specification: str = Field("", description="规格")
    quality_standard: str = Field("", description="质量标准或第二规格列")
    manufacturer: str = Field("", description="生产厂家或生产单位")
    department: str = Field("", description="申请部门或备注部门")
    quantity: Decimal = Field(..., gt=0, description="数量")
    unit: str = Field("", description="单位")
    unit_price: Decimal = Field(..., ge=0, description="单价")
    amount: Decimal | None = Field(
        None,
        ge=0,
        description="含税金额，不填则按数量*单价计算",
    )
    remarks: str = Field("", description="备注")


class ContractGenerateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255, description="合同标题")
    category: ContractCategory = Field(..., description="合同分类")
    contract_number: str = Field(..., description="合同编号")
    contract_date: date = Field(..., description="签订日期")
    delivery_date: date | None = Field(None, description="最迟交货日期")
    delivery_terms: str = Field("", description="交货日期或交货说明")
    payment_terms: str = Field("", description="付款期限/付款方式完整描述")
    tax_rate: Decimal = Field(Decimal("13"), ge=0, description="增值税税率")
    seller: ContractPartyInfo = Field(
        default_factory=ContractPartyInfo,
        description="卖方信息",
    )
    items: list[ContractItemInput] = Field(..., min_length=1, description="合同明细")

    buyer_invoice_recipient: str = Field("", description="发票接收人")
    buyer_invoice_recipient_mobile: str = Field("", description="发票接收人手机")
    buyer_receiver: str = Field("", description="收货人")
    buyer_receiver_mobile: str = Field("", description="收货人手机")
    buyer_receiver_phone: str = Field("", description="收货人电话")

    attached_documents: str = Field("", description="固定资产随货资料")
    installation_days: int | None = Field(None, ge=0, description="安装调试工作日")
    warranty_months: int | None = Field(None, ge=0, description="质保期（月）")
    response_hours: int | None = Field(None, ge=0, description="质保期响应小时")
    onsite_hours: int | None = Field(None, ge=0, description="质保期到场处理小时")
    maintenance_response_hours: int | None = Field(
        None,
        ge=0,
        description="质保期满维修响应小时",
    )
    overdue_days: int | None = Field(None, ge=0, description="逾期多少天可解除合同")
    jurisdiction: str = Field("", description="争议管辖地")
    attachment_note: str = Field("", description="附件说明")
    copies: int | None = Field(None, ge=1, description="合同总份数")
    buyer_copies: int | None = Field(None, ge=1, description="买方执份数")
    arrival_payment_condition: str = Field("", description="固定资产到货款支付条件")
    arrival_payment_method: str = Field("", description="固定资产到货款支付方式")
    arrival_payment_ratio: Decimal | None = Field(
        None,
        ge=0,
        le=100,
        description="到货款比例",
    )
    warranty_payment_ratio: Decimal | None = Field(
        None,
        ge=0,
        le=100,
        description="质保金比例",
    )
    warranty_payment_method: str = Field("", description="质保金支付方式")
    supplier_id: UUID | None = Field(None, description="供应商主数据 ID")
    assign_contract_number: bool = Field(
        False,
        description="按签订日期、登录人和合同号群流水生成合同编号",
    )
    notify_contract_group: bool = Field(
        False,
        description="生成后把合同号发到合同汇报群",
    )
    highlight_fills: list[str] = Field(
        default_factory=list,
        description="按模板红色底色的顺序，页面上改过的填写内容",
    )
    table_widths: list[float] = Field(
        default_factory=list,
        description="采购明细表各列宽度百分比，按页面上拖好的列宽",
    )


class ContractDraftItem(BaseModel):
    name: str = Field("", description="货物名称")
    specification: str = Field("", description="规格")
    quantity: Decimal | None = Field(None, description="数量")
    unit: str = Field("", description="单位")
    unit_price: Decimal | None = Field(None, description="单价")
    item_code: str = Field("", description="物料编码")
    manufacturer: str = Field("", description="生产厂家")
    department: str = Field("", description="申请部门")
    remarks: str = Field("", description="备注")


class ContractDraft(BaseModel):
    title: str = Field("", description="合同标题")
    category: ContractCategory
    contract_date: date
    delivery_date: date | None = None
    delivery_terms: str = ""
    payment_terms: str = ""
    tax_rate: Decimal = Decimal("13")
    seller: ContractPartyInfo = Field(default_factory=ContractPartyInfo)
    items: list[ContractDraftItem] = Field(default_factory=list)
    attached_documents: str = ""
    installation_days: int | None = None
    warranty_months: int | None = None
    response_hours: int | None = None
    onsite_hours: int | None = None
    maintenance_response_hours: int | None = None
    overdue_days: int | None = None
    jurisdiction: str = ""
    attachment_note: str = ""
    copies: int | None = None
    buyer_copies: int | None = None
    arrival_payment_condition: str = ""
    arrival_payment_method: str = ""
    arrival_payment_ratio: Decimal | None = None
    warranty_payment_ratio: Decimal | None = None
    warranty_payment_method: str = ""


class ContractExtractQuestion(BaseModel):
    field: str
    prompt: str


class ContractAward(BaseModel):
    supplier_name: str = ""
    supplier_id: UUID | None = None
    reason: str = ""
    items: list[ContractDraftItem] = Field(default_factory=list)


class ContractExtractResult(BaseModel):
    draft: ContractDraft
    questions: list[ContractExtractQuestion] = Field(default_factory=list)
    supplier_id: UUID | None = None
    supplier_name: str = ""
    author_letter: str = ""
    author_error: str = ""
    awards: list[ContractAward] = Field(default_factory=list)


class ContractExtractApiResponse(BaseModel):
    code: int = 200
    message: str = "success"
    data: ContractExtractResult
    meta: dict[str, Any] | None = None


class ContractTemplateField(BaseModel):
    name: str = Field(..., description="字段名")
    label: str = Field(..., description="显示名称")
    input_type: str = Field("text", description="输入控件类型")
    required: bool = Field(False, description="是否必填")
    default_value: str | None = Field(None, description="默认值")


class ContractTemplateMetadata(BaseModel):
    category: ContractCategory
    label: str
    fields: list[ContractTemplateField]


class ContractTemplateFile(BaseModel):
    category: ContractCategory
    label: str
    uploaded: bool = False
    filename: str = ""
    updated_at: datetime | None = None


class ContractTemplateFileListResponse(BaseModel):
    code: int = 200
    message: str = "success"
    data: list[ContractTemplateFile]
    meta: dict[str, Any] | None = None


class ContractRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="合同记录 ID")
    title: str = Field(..., description="合同标题")
    category: ContractCategory = Field(..., description="合同分类")
    contract_number: str = Field(..., description="合同编号")
    contract_date: date = Field(..., description="签订日期")
    seller_name: str = Field("", description="卖方名称")
    filename: str = Field(..., description="合同文件名")
    content_type: str = Field(..., description="文件 MIME 类型")
    file_size: int = Field(..., description="文件大小（字节）")
    payload: dict[str, Any] = Field(
        default_factory=dict,
        description="合同生成请求快照",
    )
    created_at: datetime | None = Field(None, description="生成时间")
    updated_at: datetime | None = Field(None, description="更新时间")


class ContractRecordListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[ContractRecordResponse]
    meta: dict[str, Any] | None = None


class MaterialSourceConfigUpsert(BaseModel):
    source_url: str = Field(
        ...,
        min_length=1,
        max_length=1024,
        description="飞书多维表格链接",
    )
    material_code_field: str | None = Field(
        None,
        max_length=128,
        description="物料编码实际字段名，不填则自动识别",
    )
    material_description_field: str | None = Field(
        None,
        max_length=128,
        description="物料说明实际字段名，不填则自动识别",
    )
    rule_model_field: str | None = Field(
        None,
        max_length=128,
        description="规格型号实际字段名，不填则自动识别",
    )
    material_unit_field: str | None = Field(
        None,
        max_length=128,
        description="主要单位实际字段名，不填则自动识别，识别不到留空",
    )
    material_template_field: str | None = Field(
        None,
        max_length=128,
        description="物料模板实际字段名，不填则自动识别，识别不到留空",
    )
    material_category_field: str | None = Field(
        None,
        max_length=128,
        description="物料大类实际字段名，不填则自动识别，识别不到留空",
    )
    material_subcategory_field: str | None = Field(
        None,
        max_length=128,
        description="物料小类实际字段名，不填则自动识别，识别不到留空",
    )
    material_cost_category_field: str | None = Field(
        None,
        max_length=128,
        description="物料成本大类实际字段名，不填则自动识别，识别不到留空",
    )


class MaterialSourceConfigResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="物料数据源配置 ID")
    source_url: str = Field(..., description="飞书多维表格链接")
    app_token: str = Field(..., description="多维表格 app_token")
    table_id: str = Field(..., description="多维表格 table_id")
    view_id: str | None = Field(None, description="多维表格 view_id")
    material_code_field: str = Field(..., description="物料编码字段")
    material_description_field: str = Field(..., description="物料说明字段")
    rule_model_field: str = Field(..., description="规格型号字段")
    material_unit_field: str | None = Field(None, description="主要单位字段")
    material_template_field: str | None = Field(None, description="物料模板字段")
    material_category_field: str | None = Field(None, description="物料大类字段")
    material_subcategory_field: str | None = Field(
        None,
        description="物料小类字段",
    )
    material_cost_category_field: str | None = Field(
        None,
        description="物料成本大类字段",
    )
    last_test_status: str = Field(..., description="最近测试状态")
    last_test_error: str | None = Field(None, description="最近测试错误")
    last_tested_at: datetime | None = Field(None, description="最近测试时间")
    sync_status: str = Field("not_synced", description="最近同步状态")
    sync_error: str | None = Field(None, description="最近同步错误")
    last_synced_at: datetime | None = Field(None, description="最近成功同步时间")
    last_sync_record_count: int = Field(0, description="最近成功同步记录数")
    sync_total_records: int | None = Field(
        None,
        description="本次同步飞书侧预计记录数（同步进行中）",
    )
    sync_fetched_count: int | None = Field(
        None,
        description="本次同步已拉取记录数（同步进行中）",
    )
    sync_phase: str = Field("idle", description="同步阶段")
    sync_persisted_count: int = Field(0, description="本次同步已持久化记录数")
    sync_heartbeat_at: datetime | None = Field(None, description="同步最近心跳时间")
    last_successful_modified_time: int | None = Field(
        None,
        description="最近成功同步观察到的飞书最大修改时间",
    )
    updated_at: datetime | None = Field(None, description="配置更新时间")


class MaterialSourceConfigApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: MaterialSourceConfigResponse | None = None
    meta: dict[str, Any] | None = None


class MaterialSourceProbeResponse(BaseModel):
    source_url: str = Field(..., description="飞书多维表格链接")
    app_token: str = Field(..., description="解析后的多维表格 app_token")
    table_id: str = Field(..., description="解析后的多维表格 table_id")
    view_id: str | None = Field(None, description="解析后的多维表格 view_id")
    material_code_field: str = Field(..., description="识别到的物料编码字段")
    material_description_field: str = Field(..., description="识别到的物料说明字段")
    rule_model_field: str = Field(..., description="识别到的规格型号字段")
    material_unit_field: str | None = Field(
        None,
        description="识别到的主要单位字段，识别不到为 null",
    )
    material_template_field: str | None = Field(
        None,
        description="识别到的物料模板字段，识别不到为 null",
    )
    material_category_field: str | None = Field(
        None,
        description="识别到的物料大类字段，识别不到为 null",
    )
    material_subcategory_field: str | None = Field(
        None,
        description="识别到的物料小类字段，识别不到为 null",
    )
    material_cost_category_field: str | None = Field(
        None,
        description="识别到的物料成本大类字段，识别不到为 null",
    )
    available_fields: list[str] = Field(
        default_factory=list,
        description="多维表格字段名",
    )
    status: str = Field(..., description="测试状态")
    error_message: str | None = Field(None, description="测试错误")
    tested_at: datetime = Field(..., description="测试时间")


class MaterialSourceProbeApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: MaterialSourceProbeResponse
    meta: dict[str, Any] | None = None


class MaterialOptionResponse(BaseModel):
    record_id: str = Field(..., description="飞书记录 ID")
    material_code: str = Field(..., description="物料编码")
    material_description: str = Field(..., description="物料说明")
    rule_model: str = Field(..., description="规格型号")
    material_unit: str = Field("", description="主要单位")
    material_template: str = Field("", description="物料模板")
    material_category: str = Field("", description="物料大类")
    material_subcategory: str = Field("", description="物料小类")
    material_cost_category: str = Field("", description="物料成本大类")


class MaterialOptionListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[MaterialOptionResponse]
    meta: dict[str, Any] | None = None


class MaterialCatalogRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="物料编码库记录 ID")
    feishu_record_id: str = Field(..., description="飞书记录 ID")
    material_code: str = Field("", description="物料编码")
    material_description: str = Field("", description="物料说明")
    rule_model: str = Field("", description="规格型号")
    material_unit: str = Field("", description="主要单位")
    material_template: str = Field("", description="物料模板")
    material_category: str = Field("", description="物料大类")
    material_subcategory: str = Field("", description="物料小类")
    material_cost_category: str = Field("", description="物料成本大类")
    feishu_created_time: int | None = Field(None, description="飞书创建时间")
    feishu_last_modified_time: int | None = Field(
        None,
        description="飞书最近修改时间",
    )
    last_synced_at: datetime | None = Field(None, description="最近同步时间")


class MaterialCatalogListMeta(BaseModel):
    page: int = Field(..., description="当前页码")
    page_size: int = Field(..., description="每页数量")
    total: int = Field(..., description="符合条件的记录总数")
    sync_status: str = Field("not_synced", description="最近同步状态")
    sync_error: str | None = Field(None, description="最近同步错误")
    last_synced_at: datetime | None = Field(None, description="最近成功同步时间")
    last_sync_record_count: int = Field(0, description="最近成功同步记录数")
    sync_total_records: int | None = Field(
        None,
        description="本次同步飞书侧预计记录数（同步进行中）",
    )
    sync_fetched_count: int | None = Field(
        None,
        description="本次同步已拉取记录数（同步进行中）",
    )
    sync_phase: str = Field("idle", description="同步阶段")
    sync_persisted_count: int = Field(0, description="本次同步已持久化记录数")
    sync_heartbeat_at: datetime | None = Field(None, description="同步最近心跳时间")
    last_successful_modified_time: int | None = Field(
        None,
        description="最近成功同步观察到的飞书最大修改时间",
    )


class MaterialCatalogListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[MaterialCatalogRecordResponse]
    meta: MaterialCatalogListMeta


class MaterialSourceSyncResult(BaseModel):
    config: MaterialSourceConfigResponse = Field(..., description="同步后的数据源配置")
    synced_count: int = Field(..., description="本次同步记录数")
    deactivated_count: int = Field(..., description="本次停用的旧记录数")


class MaterialSourceSyncApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: MaterialSourceSyncResult
    meta: dict[str, Any] | None = None


class ContractRecordApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: ContractRecordResponse
    meta: dict[str, Any] | None = None


class MaterialPriceSummary(BaseModel):
    """物料价格检索结果（按物料编码与单位聚合）。"""

    material_code: str = Field(..., description="物料编码")
    material_name: str = Field("", description="物料名称")
    unit: str = Field("", description="主单位")
    cost_category: str = Field("", description="成本类别")
    sub_inventory: str = Field("", description="子库存（多个用顿号连接）")
    batch_count: int = Field(0, description="价格记录数")
    supplier_count: int = Field(0, description="供应商数")
    latest_year: int = Field(..., description="最近年度")
    min_price: Decimal | None = Field(
        ..., description="历史最低单价（含税），单位缺失时为空"
    )
    max_price: Decimal | None = Field(
        ..., description="历史最高单价（含税），单位缺失时为空"
    )
    avg_price: Decimal | None = Field(
        ..., description="历史平均单价（含税），单位缺失时为空"
    )
    has_suspicious: bool = Field(False, description="是否含疑单位异常价格")
    live_batch_count: int = Field(0, description="相同单位的仓储实时入库记录数")
    live_latest_price: Decimal | None = Field(
        None, description="相同单位的仓储最近一次入库单价"
    )
    live_latest_date: date | None = Field(None, description="仓储最近入库日期")


class MaterialPriceSummaryListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[MaterialPriceSummary]
    meta: dict[str, Any] | None = None


class MaterialPriceBatch(BaseModel):
    """单条价格记录。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="记录 ID")
    data_year: int = Field(..., description="数据年度")
    data_date: date | None = Field(None, description="业务日期")
    doc_no: str = Field("", description="单据号")
    department: str = Field("", description="申购部门")
    sub_inventory: str = Field("", description="子库存")
    batch_no: str = Field("", description="批次号")
    supplier_name: str = Field("", description="供应商名称")
    unit: str = Field("", description="主单位")
    unit_price: Decimal = Field(
        ..., description="单位价格（历史批次为含 13% 税价，实时批次为台账原值）"
    )
    quantity: Decimal = Field(..., description="采购数量")
    amount: Decimal = Field(..., description="金额")
    price_flag: str = Field("normal", description="价格标记")
    source_type: str = Field("erp_stock", description="来源类型")


class MaterialPriceYear(BaseModel):
    """按年度与单位汇总的价格区间。"""

    data_year: int = Field(..., description="数据年度")
    unit: str = Field("", description="该组记录的单位")
    batch_count: int = Field(0, description="记录数")
    min_price: Decimal | None = Field(
        ..., description="年度最低单价（含税），单位缺失时为空"
    )
    max_price: Decimal | None = Field(
        ..., description="年度最高单价（含税），单位缺失时为空"
    )
    avg_price: Decimal | None = Field(
        ..., description="年度平均单价（含税），单位缺失时为空"
    )
    quantity: Decimal | None = Field(..., description="年度采购数量，单位缺失时为空")


class MaterialPriceDetail(BaseModel):
    """物料价格详情。"""

    material_code: str = Field(..., description="物料编码")
    material_name: str = Field("", description="物料名称")
    material_alias: str = Field("", description="物料别名")
    unit: str = Field("", description="历史记录中的单位（多个用顿号连接）")
    material_category: str = Field("", description="物料类别")
    cost_category: str = Field("", description="成本类别")
    sub_inventory: str = Field("", description="子库存（多个用顿号连接）")
    years: list[MaterialPriceYear] = Field(
        default_factory=list, description="按年度和单位分组的价格汇总"
    )
    batches: list[MaterialPriceBatch] = Field(
        default_factory=list, description="价格明细"
    )
    live_batches: list[MaterialPriceBatch] = Field(
        default_factory=list, description="仓储实时入库明细（实时镜像）"
    )


class MaterialPriceDetailApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: MaterialPriceDetail
    meta: dict[str, Any] | None = None


class PlanReviewRow(BaseModel):
    """单行预审结论。"""

    row_number: int = Field(..., description="行号（含表头偏移）")
    material_code: str = Field("", description="申报物料编码")
    material_name: str = Field("", description="申报物料名称")
    spec: str = Field("", description="申报规格型号")
    unit: str = Field("", description="申报单位")
    category: str = Field(
        ..., description="分类：valve=阀门 flange=法兰 instrument=仪表 plain=普通五金"
    )
    conclusion: str = Field(
        ..., description="结论：skip/ok=通过 warn=需补项 bad=不通过"
    )
    issues: list[str] = Field(default_factory=list, description="缺项/问题清单")
    suggestion: str = Field("", description="缺项提示（可照抄的补法）")
    notes: list[str] = Field(default_factory=list, description="补充说明")


class PlanReviewPreview(BaseModel):
    """申购单预审结果。"""

    file_name: str = Field(..., description="来源文件名或表格标题")
    sheet_name: str = Field("", description="工作表名")
    header_row: int = Field(0, description="表头行号（0 表示链接来源）")
    rows: list[PlanReviewRow] = Field(default_factory=list, description="逐行结论")
    skipped_rows: int = Field(0, description="空行数量")
    counts: dict[str, int] = Field(
        default_factory=dict, description="结论计数（skip/ok/warn/bad）"
    )


class PlanReviewPreviewApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: PlanReviewPreview
    meta: dict[str, Any] | None = None


class MaterialPriceFillMapping(BaseModel):
    """表格补价的列映射；不传时由后端自动识别。"""

    sheet_name: str = Field("", description="工作表名称，空则用当前工作表")
    header_row: int = Field(1, ge=1, description="表头所在行（1 起）")
    code_column: int | None = Field(None, ge=1, description="物料编码列")
    name_column: int | None = Field(None, ge=1, description="物料名称列")
    price_column: int | None = Field(None, ge=1, description="单价列")
    quantity_column: int | None = Field(None, ge=1, description="数量列")
    amount_column: int | None = Field(None, ge=1, description="金额列")
    unit_column: int | None = Field(None, ge=1, description="原表计价单位列")
    workbook_digest: str | None = Field(
        None, pattern=r"^[0-9a-f]{64}$", description="预览时原工作簿的 SHA-256"
    )

    @field_validator(
        "header_row",
        "code_column",
        "name_column",
        "price_column",
        "quantity_column",
        "amount_column",
        "unit_column",
        mode="before",
    )
    @classmethod
    def parse_column_index(cls, value: object, info: ValidationInfo) -> int | None:
        if value is None:
            return 1 if info.field_name == "header_row" else None
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValueError("行号和列号必须是整数")
        return int(value)

    @field_validator("sheet_name", mode="before")
    @classmethod
    def use_default_sheet_for_null(cls, value: object) -> object:
        return "" if value is None else value


class MaterialPriceFillRow(BaseModel):
    row_number: int = Field(..., description="原表行号")
    material_code: str = Field("", description="原表物料编码")
    material_name: str = Field("", description="原表物料名称")
    material_unit: str = Field("", description="原表物料单位")
    matched_code: str | None = Field(None, description="匹配到的物料编码")
    matched_name: str | None = Field(None, description="匹配到的物料名称")
    unit: str = Field("", description="匹配价格的计价单位")
    unit_price: Decimal | None = Field(None, description="匹配到的单价")
    source: str = Field("unmatched", description="匹配来源")
    message: str = Field("", description="匹配说明")


class MaterialPriceFillPreview(BaseModel):
    mapping: MaterialPriceFillMapping = Field(..., description="实际使用的列映射")
    sheet_names: list[str] = Field(default_factory=list, description="可选的可见工作表")
    mapping_issue: str | None = Field(None, description="导出前需修正的列映射问题")
    total_rows: int = Field(0, description="参与匹配的数据行数")
    matched_rows: int = Field(0, description="已匹配行数")
    unmatched_rows: int = Field(0, description="未匹配行数")
    headers: list[str] = Field(
        default_factory=list, description="表头文本（按列顺序，供手动映射）"
    )
    rows: list[MaterialPriceFillRow] = Field(
        default_factory=list, description="逐行匹配结果（截断预览）"
    )


class MaterialPriceFillPreviewApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: MaterialPriceFillPreview
    meta: dict[str, Any] | None = None


class HardwarePlanStockStatus(StrEnum):
    """汇总项按物料编码核对库存后的结论。"""

    ENOUGH = "enough"
    PARTIAL = "partial"
    NO_STOCK = "no_stock"
    UNIT_MISMATCH = "unit_mismatch"
    UNVERIFIED = "unverified"


class HardwarePlanRecognizedBy(StrEnum):
    """表格列标题的识别方式：规则命中，或规则认不出时由 AI 给出列位。"""

    RULE = "rule"
    AI = "ai"


class HardwarePlanStockLocation(BaseModel):
    """某库存地点对该物料编码的结存量合计。"""

    location: str = Field(..., description="库存地点（车间/库房）")
    quantity: Decimal = Field(..., description="结存量合计")
    unit: str = Field("", description="库存计量单位")


class HardwarePlanGroupRow(BaseModel):
    """按物料编码（无编码时按物料描述与规格）汇总后的核对结果。"""

    material_code: str = Field("", description="物料编码；整组都无编码时为空")
    material_name: str = Field("", description="物料描述")
    specs: list[str] = Field(default_factory=list, description="出现的规格型号")
    unit: str = Field("", description="计划计量单位")
    requested_quantity: Decimal | None = Field(
        None, description="合计请购数量；有行缺数量时为空"
    )
    departments: list[str] = Field(
        default_factory=list, description="申购部门（去重，按出现顺序）"
    )
    row_numbers: list[int] = Field(
        default_factory=list, description="该组包含的原表行号"
    )
    stock_locations: list[HardwarePlanStockLocation] = Field(
        default_factory=list, description="有结存的库存地点"
    )
    stock_total: Decimal | None = Field(
        None, description="库存结存量合计；各地点单位不一致时为空"
    )
    stock_unit: str = Field("", description="库存计量单位；各地点单位不一致时为空")
    stock_status: HardwarePlanStockStatus = Field(..., description="库存核对结论")
    suggested_purchase: Decimal | None = Field(
        None, description="建议采购数量：请购合计减去可用库存，不足则为 0"
    )
    stock_remark: str = Field(..., description="库存情况与建议采购说明")
    matched_code: str | None = Field(None, description="实际比对的物料编码")
    match_type: Literal["code", "name"] | None = Field(
        None, description="比对依据：物料编码或物料描述；无法比对时为空"
    )


class HardwarePlanCheckResult(BaseModel):
    """五金月计划库存核对结果：按物料编码汇总，附库存与建议采购数量。"""

    file_name: str = Field(..., description="上传的文件名")
    sheet_name: str = Field(..., description="核对的工作表")
    title: str = Field("", description="表格标题")
    period: str | None = Field(None, description="计划年月，如 2026-12")
    recognized_by: HardwarePlanRecognizedBy = Field(..., description="列标题识别方式")
    rows: list[HardwarePlanGroupRow] = Field(
        default_factory=list, description="按物料编码汇总的核对结果"
    )
    total_rows: int = Field(0, description="原表明细行数")
    group_count: int = Field(0, description="汇总后的物料项数")
    enough_groups: int = Field(0, description="库存充足的项数")
    partial_groups: int = Field(0, description="库存不足、需部分采购的项数")
    no_stock_groups: int = Field(0, description="无库存的项数")
    unit_mismatch_groups: int = Field(0, description="单位不一致、无法抵扣的项数")
    unverified_groups: int = Field(0, description="无编码且未能按描述匹配的项数")
    stock_synced_at: datetime | None = Field(
        None, description="库存数据截至时间（各库存地点中最早的同步时间）"
    )
    unsynced_locations: list[str] = Field(
        default_factory=list, description="尚未同步、未参与核对的库存地点"
    )


class HardwarePlanCheckApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: HardwarePlanCheckResult
    meta: dict[str, Any] | None = None


class PriceImportSampleRow(BaseModel):
    """预览样例行：识别结果的关键字段。"""

    material_code: str = Field(..., description="物料编码")
    material_name: str = Field("", description="物料名称")
    unit: str = Field("", description="单位")
    unit_price: str = Field(..., description="单价")
    quantity: str = Field("0", description="数量")
    amount: str = Field("0", description="金额")


class PriceImportPreviewSheet(BaseModel):
    """单个工作表的识别结果。"""

    sheet_name: str = Field(..., description="工作表名")
    header_row: int = Field(..., description="列标题行号（1 起）")
    recognized_by: str = Field(
        ..., description="识别方式：rules=表头关键词 / ai=模型识别 / manual=按确认结果"
    )
    columns: dict[str, int] = Field(
        ..., description="字段角色到列号的映射（1 起，供导入确认回传）"
    )
    headers: list[str] = Field(
        default_factory=list, description="表头行各列文本（按列序）"
    )
    year: int | None = Field(
        None, description="识别到的数据年度；无法识别时为空，需在导入时指定"
    )
    record_count: int = Field(0, description="该表解析出的记录数")
    samples: list[PriceImportSampleRow] = Field(
        default_factory=list, description="前几条样例"
    )


class PriceImportPreview(BaseModel):
    """历史价格导入预览：只解析不写库。"""

    file_name: str = Field(..., description="文件名")
    total_records: int = Field(0, description="解析出的记录总数")
    sheets: list[PriceImportPreviewSheet] = Field(
        default_factory=list, description="各工作表识别结果"
    )
    skipped_sheets: list[str] = Field(
        default_factory=list, description="未能识别的工作表及原因"
    )
    ai_used: bool = Field(False, description="是否动用了模型识别表头")
    estimated_new: int = Field(0, description="预计新增行数（库中不存在）")
    estimated_update: int = Field(0, description="预计覆盖行数（库中已存在）")


class PriceImportPreviewApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: PriceImportPreview
    meta: dict[str, Any] | None = None


class PriceImportResult(BaseModel):
    """历史价格导入结果。"""

    file_name: str = Field(..., description="文件名")
    total_records: int = Field(0, description="写入/更新的记录总数")
    inserted: int = Field(0, description="新增行数")
    updated: int = Field(0, description="覆盖行数")
    anomaly_flagged: bool = Field(False, description="是否已重算价格异常标记")
    ai_used: bool = Field(False, description="是否动用了模型识别表头")
    sheets: list[PriceImportPreviewSheet] = Field(
        default_factory=list, description="实际使用的各工作表识别结果"
    )
    skipped_sheets: list[str] = Field(
        default_factory=list, description="未能识别的工作表及原因"
    )


class PriceImportResultApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: PriceImportResult
    meta: dict[str, Any] | None = None


class ContractLedgerSheetInfo(BaseModel):
    sheet_id: str = Field(..., description="子表 ID")
    sheet_name: str = Field(..., description="子表名称")
    recognized: bool = Field(..., description="是否识别为合同台账")
    row_count: int = Field(0, description="已同步的合同行数；测试连接时为 0")


class ContractLedgerConfigUpsert(BaseModel):
    source_url: str = Field(
        ...,
        min_length=1,
        max_length=1024,
        description="飞书电子表格链接",
    )


class ContractLedgerConfigResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="配置 ID")
    source_url: str = Field(..., description="飞书电子表格链接")
    spreadsheet_title: str = Field("", description="电子表格标题")
    sheets: list[ContractLedgerSheetInfo] = Field(
        default_factory=list,
        description="可见子表",
    )
    last_test_status: str = Field("", description="最近测试状态")
    last_test_error: str = Field("", description="最近测试错误")
    last_tested_at: datetime | None = Field(None, description="最近测试时间")
    sync_status: str = Field("", description="同步状态")
    sync_error: str = Field("", description="最近同步错误")
    sync_started_at: datetime | None = Field(None, description="本次同步开始时间")
    last_synced_at: datetime | None = Field(None, description="最近成功同步时间")
    synced_row_count: int = Field(0, description="最近成功同步的合同行数")


class ContractLedgerConfigApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: ContractLedgerConfigResponse | None = None
    meta: dict[str, Any] | None = None


class ContractLedgerProbeResponse(BaseModel):
    spreadsheet_title: str = Field(..., description="电子表格标题")
    sheets: list[ContractLedgerSheetInfo] = Field(
        default_factory=list,
        description="识别到的子表",
    )


class ContractLedgerProbeApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: ContractLedgerProbeResponse
    meta: dict[str, Any] | None = None


class ContractLedgerSyncResult(BaseModel):
    config: ContractLedgerConfigResponse = Field(..., description="同步启动后的配置")


class ContractLedgerSyncApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: ContractLedgerSyncResult
    meta: dict[str, Any] | None = None


class ContractLedgerRowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID = Field(..., description="台账行 ID")
    sheet_id: str = Field(..., description="来源子表 ID")
    sheet_name: str = Field("", description="来源子表名称")
    source_row: int = Field(..., description="来源行号")
    serial_no: str = Field("", description="序号")
    signed_on: date | None = Field(None, description="签订日期")
    signed_on_text: str = Field("", description="签订日期原文")
    year: int | None = Field(None, description="签订年份")
    month: int | None = Field(None, description="签订月份")
    contract_name: str = Field("", description="合同名称")
    counterparty: str = Field("", description="合同对象")
    contract_number: str = Field("", description="合同号")
    total_amount: str = Field("", description="合同总价")
    amount_excluding_tax: str = Field("", description="不含税金额")
    taxpayer_id: str = Field("", description="纳税人识别号")
    signer: str = Field("", description="签订人")
    remark: str = Field("", description="备注")
    tax_rate: str = Field("", description="税率")


class ContractLedgerCreate(BaseModel):
    signed_on: date = Field(..., description="签订日期")
    contract_name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="合同名称",
    )
    counterparty: str = Field("", max_length=255, description="合同对象")
    contract_number: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="合同号",
    )
    total_amount: str = Field("", max_length=64, description="合同总价")
    amount_excluding_tax: str = Field("", max_length=64, description="合同列不含税金额")
    signer: str = Field("", max_length=64, description="签订人")
    remark: str = Field("", max_length=2000, description="备注")


class ContractLedgerEntryApiResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: ContractLedgerRowResponse
    meta: dict[str, Any] | None = None


class ContractLedgerListResponse(BaseModel):
    code: int = Field(200, description="响应状态码")
    message: str = Field("success", description="响应消息")
    data: list[ContractLedgerRowResponse]
    meta: dict[str, Any] | None = None
