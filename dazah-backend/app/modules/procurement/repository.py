"""Procurement database queries live here."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from typing import cast as typing_cast
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    DateTime,
    Select,
    String,
    Table,
    Uuid,
    case,
    cast,
    delete,
    false,
    func,
    literal,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.models import (
    ContractRecord,
    InvoiceRecognitionRecord,
    MaterialCatalogRecord,
    MaterialCatalogSnapshotStage,
    MaterialPriceRecord,
    MaterialSourceConfig,
    PurchaseRequest,
    PurchaseRequestApproval,
    PurchaseRequestItem,
    Supplier,
)
from app.modules.procurement.page_access import (
    PurchaseRequestScopeDenied,
    assert_request_scope,
    constrain_contract_category,
    constrain_request_category,
    request_department_names,
)


def _escape_like(value: str) -> str:
    """转义 LIKE 通配符，用户输入按字面匹配。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class MaterialSourceConfigRepository:
    """Persistence operations for the single procurement material source."""

    CONFIG_KEY = "material-master"

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(
        self,
        *,
        for_update: bool = False,
        for_share: bool = False,
    ) -> MaterialSourceConfig | None:
        statement = select(MaterialSourceConfig).where(
            MaterialSourceConfig.config_key == self.CONFIG_KEY,
            MaterialSourceConfig.is_deleted.is_(False),
        )
        if for_update or for_share:
            statement = statement.with_for_update(read=for_share).execution_options(
                populate_existing=True
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def save(
        self,
        config: MaterialSourceConfig,
    ) -> MaterialSourceConfig:
        existing = await self.get(for_update=True)
        if existing is None:
            self.session.add(config)
        else:
            existing.source_url = config.source_url
            existing.app_token = config.app_token
            existing.table_id = config.table_id
            existing.view_id = config.view_id
            existing.material_code_field = config.material_code_field
            existing.material_code_field_type = config.material_code_field_type
            existing.material_description_field = config.material_description_field
            existing.rule_model_field = config.rule_model_field
            existing.material_unit_field = config.material_unit_field
            existing.material_template_field = config.material_template_field
            existing.material_category_field = config.material_category_field
            existing.material_subcategory_field = config.material_subcategory_field
            existing.material_cost_category_field = config.material_cost_category_field
            existing.last_test_status = config.last_test_status
            existing.last_test_error = config.last_test_error
            existing.last_tested_at = config.last_tested_at
            existing.updated_by = config.updated_by
            config = existing
        await self.session.flush()
        return config

    async def invalidate_catalog(self, source_config_id: UUID) -> None:
        await self.session.execute(
            update(MaterialCatalogRecord)
            .where(
                MaterialCatalogRecord.source_config_id == source_config_id,
                MaterialCatalogRecord.is_deleted.is_(False),
            )
            .values(is_deleted=True)
        )


class MaterialCatalogRepository:
    """Persistence operations for the procurement material-code mirror."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def stage_snapshot_page(
        self,
        run_id: UUID,
        rows: list[tuple[str, dict[str, str | int | None]]],
    ) -> int:
        if not rows:
            return 0
        stage = typing_cast(Table, MaterialCatalogSnapshotStage.__table__)
        statement = (
            postgresql_insert(stage)
            .values(
                [
                    {
                        "run_id": run_id,
                        "feishu_record_id": record_id,
                        "payload": payload,
                    }
                    for record_id, payload in rows
                ]
            )
            .on_conflict_do_nothing(
                index_elements=[stage.c.run_id, stage.c.feishu_record_id]
            )
            .returning(stage.c.feishu_record_id)
        )
        return len((await self.session.scalars(statement)).all())

    async def discard_snapshot(self, run_id: UUID) -> None:
        await self.session.execute(
            delete(MaterialCatalogSnapshotStage).where(
                MaterialCatalogSnapshotStage.run_id == run_id
            )
        )

    async def publish_snapshot(
        self,
        *,
        run_id: UUID,
        source_config_id: UUID,
        synced_at: datetime,
        user_id: UUID,
    ) -> int:
        """Apply and clear one stage in the caller's locked publication transaction."""
        stage = MaterialCatalogSnapshotStage
        table = typing_cast(Table, MaterialCatalogRecord.__table__)
        text_fields = (
            "material_code",
            "material_description",
            "rule_model",
            "material_unit",
            "material_template",
            "material_category",
            "material_subcategory",
            "material_cost_category",
        )
        timestamp_fields = ("feishu_created_time", "feishu_last_modified_time")
        projected_fields = text_fields + timestamp_fields
        rows = select(
            func.gen_random_uuid(),
            literal(source_config_id, Uuid()),
            stage.feishu_record_id,
            *(
                func.coalesce(stage.payload[field].as_string(), "")
                for field in text_fields
            ),
            *(
                stage.payload[field].as_string().cast(BigInteger)
                for field in timestamp_fields
            ),
            literal(synced_at, DateTime(timezone=True)),
            false(),
            literal(user_id, Uuid()),
            literal(user_id, Uuid()),
        ).where(stage.run_id == run_id)
        # A server-side UUID is generated per inserted row. SQLAlchemy's Python
        # callable defaults would run only once for the INSERT ... SELECT.
        statement = postgresql_insert(table).from_select(
            (
                "id",
                "source_config_id",
                "feishu_record_id",
                *projected_fields,
                "last_synced_at",
                "is_deleted",
                "created_by",
                "updated_by",
            ),
            rows,
            include_defaults=False,
        )
        updated_fields = (
            *projected_fields,
            "last_synced_at",
            "is_deleted",
            "updated_by",
        )
        statement = statement.on_conflict_do_update(
            index_elements=[table.c.source_config_id, table.c.feishu_record_id],
            set_={field: statement.excluded[field] for field in updated_fields},
        )
        await self.session.execute(statement)

        record = MaterialCatalogRecord
        staged_record = (
            select(stage.feishu_record_id)
            .where(
                stage.run_id == run_id,
                stage.feishu_record_id == record.feishu_record_id,
            )
            .exists()
        )
        result = await self.session.execute(
            update(record)
            .where(
                record.source_config_id == source_config_id,
                record.is_deleted.is_(False),
                ~staged_record,
            )
            .values(is_deleted=True, updated_by=user_id)
        )
        await self.discard_snapshot(run_id)
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def list_records(
        self,
        *,
        source_config_id: UUID,
        keyword: str | None = None,
        material_code: str | None = None,
        material_description: str | None = None,
        rule_model: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[MaterialCatalogRecord], int]:
        filters = [
            MaterialCatalogRecord.source_config_id == source_config_id,
            MaterialCatalogRecord.is_deleted.is_(False),
        ]
        for column, value in (
            (MaterialCatalogRecord.material_code, material_code),
            (MaterialCatalogRecord.material_description, material_description),
            (MaterialCatalogRecord.rule_model, rule_model),
        ):
            if value:
                filters.append(column.ilike(f"%{_escape_like(value)}%", escape="\\"))
        if keyword:
            keyword_filter = f"%{_escape_like(keyword)}%"
            filters.append(
                or_(
                    MaterialCatalogRecord.material_code.ilike(
                        keyword_filter, escape="\\"
                    ),
                    MaterialCatalogRecord.material_description.ilike(
                        keyword_filter, escape="\\"
                    ),
                    MaterialCatalogRecord.rule_model.ilike(keyword_filter, escape="\\"),
                )
            )

        count = await self.session.scalar(
            select(func.count(MaterialCatalogRecord.id)).where(*filters)
        )
        result = await self.session.execute(
            select(MaterialCatalogRecord)
            .where(*filters)
            .order_by(
                MaterialCatalogRecord.material_code.asc(),
                MaterialCatalogRecord.material_description.asc(),
                MaterialCatalogRecord.feishu_record_id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all()), int(count or 0)

    async def list_option_records(
        self,
        *,
        source_config_id: UUID,
        keyword: str,
        limit: int,
    ) -> list[MaterialCatalogRecord]:
        """List active local mirror rows for bounded material autocomplete."""
        literal_keyword = _escape_like(keyword)
        code = MaterialCatalogRecord.material_code
        match_rank = case(
            (code.ilike(literal_keyword, escape="\\"), 0),
            (code.ilike(f"{literal_keyword}%", escape="\\"), 1),
            else_=2,
        )
        result = await self.session.execute(
            select(MaterialCatalogRecord)
            .where(
                MaterialCatalogRecord.source_config_id == source_config_id,
                MaterialCatalogRecord.is_deleted.is_(False),
                code.ilike(f"%{literal_keyword}%", escape="\\"),
            )
            .order_by(
                match_rank,
                MaterialCatalogRecord.material_code.asc(),
                MaterialCatalogRecord.material_description.asc(),
                MaterialCatalogRecord.feishu_record_id.asc(),
            )
            .limit(limit)
        )
        return list(result.scalars().all())


class InvoiceRecognitionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        record: InvoiceRecognitionRecord,
    ) -> InvoiceRecognitionRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def find_duplicate(
        self,
        *,
        duplicate_key: str | None,
        source_file_sha256: str | None,
    ) -> InvoiceRecognitionRecord | None:
        filters = []
        if duplicate_key:
            filters.append(InvoiceRecognitionRecord.duplicate_key == duplicate_key)
        if source_file_sha256:
            filters.append(
                InvoiceRecognitionRecord.source_file_sha256 == source_file_sha256
            )
        if not filters:
            return None

        result = await self.session.execute(
            select(InvoiceRecognitionRecord)
            .where(
                InvoiceRecognitionRecord.is_deleted.is_(False),
                or_(*filters),
            )
            .order_by(InvoiceRecognitionRecord.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_records(
        self,
        *,
        keyword: str | None = None,
        seller_name: str | None = None,
        invoice_number: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[InvoiceRecognitionRecord], int]:
        base_query = select(InvoiceRecognitionRecord).where(
            InvoiceRecognitionRecord.is_deleted.is_(False)
        )
        count_query = select(func.count(InvoiceRecognitionRecord.id)).where(
            InvoiceRecognitionRecord.is_deleted.is_(False)
        )

        if seller_name:
            seller_filter = InvoiceRecognitionRecord.seller_name.ilike(
                f"%{seller_name}%"
            )
            base_query = base_query.where(seller_filter)
            count_query = count_query.where(seller_filter)
        if invoice_number:
            invoice_filter = InvoiceRecognitionRecord.invoice_number == invoice_number
            base_query = base_query.where(invoice_filter)
            count_query = count_query.where(invoice_filter)
        if keyword:
            like_pattern = f"%{keyword}%"
            keyword_filter = or_(
                InvoiceRecognitionRecord.file_name.ilike(like_pattern),
                InvoiceRecognitionRecord.invoice_number.ilike(like_pattern),
                InvoiceRecognitionRecord.seller_name.ilike(like_pattern),
            )
            base_query = base_query.where(keyword_filter)
            count_query = count_query.where(keyword_filter)

        total_result = await self.session.execute(count_query)
        total = total_result.scalar() or 0

        result = await self.session.execute(
            base_query.order_by(InvoiceRecognitionRecord.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all()), total

    async def delete_record(self, record_id: UUID) -> bool:
        stmt = (
            update(InvoiceRecognitionRecord)
            .where(
                InvoiceRecognitionRecord.id == record_id,
                InvoiceRecognitionRecord.is_deleted.is_(False),
            )
            .values(is_deleted=True)
        )
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0) > 0

    async def batch_delete_records(self, record_ids: list[UUID]) -> int:
        if not record_ids:
            return 0

        stmt = (
            update(InvoiceRecognitionRecord)
            .where(
                InvoiceRecognitionRecord.id.in_(record_ids),
                InvoiceRecognitionRecord.is_deleted.is_(False),
            )
            .values(is_deleted=True)
        )
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)


class SupplierRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_active(self, supplier_id: UUID) -> Supplier | None:
        result = await self.session.execute(
            select(Supplier).where(
                Supplier.id == supplier_id,
                Supplier.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def merge_suppliers(self, suppliers: list[Supplier]) -> tuple[int, int]:
        from app.modules.procurement.supplier_profile import (
            canonical_profile,
            merge_profiles,
        )

        result = await self.session.execute(
            select(Supplier).where(Supplier.is_deleted.is_(False))
        )
        existing = list(result.scalars().all())
        by_code = {row.supplier_code: row for row in existing if row.supplier_code}
        by_credit: dict[str, Supplier] = {}
        by_name: dict[str, Supplier] = {}
        for row in existing:
            profile = canonical_profile(row.raw_data)
            credit = profile.get("统一社会信用代码", "")
            if credit and credit not in by_credit:
                by_credit[credit] = row
            if row.supplier_name and row.supplier_name not in by_name:
                by_name[row.supplier_name] = row
        created = 0
        updated = 0
        for incoming in suppliers:
            profile = canonical_profile(incoming.raw_data)
            current = (
                by_code.get(incoming.supplier_code) if incoming.supplier_code else None
            )
            credit = profile.get("统一社会信用代码", "")
            if current is None and credit:
                current = by_credit.get(credit)
            if (
                current is None
                and not incoming.supplier_code
                and incoming.supplier_name
            ):
                current = by_name.get(incoming.supplier_name)
            if current is None:
                self.session.add(incoming)
                created += 1
                if incoming.supplier_code:
                    by_code[incoming.supplier_code] = incoming
                if credit:
                    by_credit[credit] = incoming
                if incoming.supplier_name:
                    by_name[incoming.supplier_name] = incoming
                continue
            merged = merge_profiles(
                canonical_profile(current.raw_data),
                profile,
                overwrite=True,
            )
            current.raw_data = merged
            if merged.get("供应商编码"):
                current.supplier_code = merged["供应商编码"]
            if merged.get("供应商全称"):
                current.supplier_name = merged["供应商全称"]
            current.import_file_name = incoming.import_file_name
            current.import_sheet_name = incoming.import_sheet_name
            current.import_row_number = incoming.import_row_number
            current.import_columns = list(incoming.import_columns)
            updated += 1
        await self.session.flush()
        return created, updated

    async def remove_incomplete_suppliers(self) -> int:
        from app.modules.procurement.supplier_profile import (
            canonical_profile,
            profile_is_complete,
        )

        result = await self.session.execute(
            select(Supplier).where(Supplier.is_deleted.is_(False))
        )
        removed = 0
        for supplier in result.scalars():
            if profile_is_complete(canonical_profile(supplier.raw_data)):
                continue
            supplier.is_deleted = True
            removed += 1
        await self.session.flush()
        return removed

    async def replace_all(self, suppliers: list[Supplier]) -> int:
        await self.session.execute(
            update(Supplier)
            .where(Supplier.is_deleted.is_(False))
            .values(is_deleted=True)
        )
        if not suppliers:
            await self.session.flush()
            return 0

        self.session.add_all(suppliers)
        await self.session.flush()
        return len(suppliers)

    async def list_suppliers(
        self,
        *,
        keyword: str | None = None,
        supplier_name: str | None = None,
        material_name: str | None = None,
        purchase_category: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Supplier], int, list[str]]:
        base_query = select(Supplier).where(Supplier.is_deleted.is_(False))
        count_query = select(func.count(Supplier.id)).where(
            Supplier.is_deleted.is_(False)
        )

        if supplier_name:
            supplier_filter = Supplier.supplier_name.ilike(f"%{supplier_name}%")
            base_query = base_query.where(supplier_filter)
            count_query = count_query.where(supplier_filter)
        if material_name:
            material_filter = Supplier.material_name.ilike(f"%{material_name}%")
            base_query = base_query.where(material_filter)
            count_query = count_query.where(material_filter)
        if purchase_category:
            category_filter = Supplier.purchase_category == purchase_category
            base_query = base_query.where(category_filter)
            count_query = count_query.where(category_filter)
        if keyword:
            like_pattern = f"%{keyword}%"
            keyword_filter = or_(
                Supplier.supplier_code.ilike(like_pattern),
                Supplier.supplier_name.ilike(like_pattern),
                Supplier.material_code.ilike(like_pattern),
                Supplier.material_name.ilike(like_pattern),
                Supplier.manufacturer_code.ilike(like_pattern),
                Supplier.manufacturer_name.ilike(like_pattern),
                Supplier.purchase_category.ilike(like_pattern),
                Supplier.last_updated_by.ilike(like_pattern),
                cast(Supplier.raw_data, String).ilike(like_pattern),
            )
            base_query = base_query.where(keyword_filter)
            count_query = count_query.where(keyword_filter)

        total_result = await self.session.execute(count_query)
        total = total_result.scalar() or 0

        result = await self.session.execute(
            base_query.order_by(
                Supplier.import_row_number.asc(),
                Supplier.created_at.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        suppliers = list(result.scalars().all())
        columns = await self.get_latest_columns()
        return suppliers, total, columns

    async def get_latest_columns(self) -> list[str]:
        result = await self.session.execute(
            select(Supplier.import_columns)
            .where(Supplier.is_deleted.is_(False))
            .order_by(Supplier.created_at.desc(), Supplier.import_row_number.asc())
            .limit(1)
        )
        columns = result.scalar_one_or_none()
        return list(columns or [])


class ContractRecordRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, record: ContractRecord) -> ContractRecord:
        constrain_contract_category(record.category)
        self.session.add(record)
        await self.session.flush()
        return record

    async def get(self, record_id: UUID) -> ContractRecord | None:
        result = await self.session.execute(
            select(ContractRecord).where(
                ContractRecord.id == record_id,
                ContractRecord.is_deleted.is_(False),
            )
        )
        record = result.scalar_one_or_none()
        if record is not None:
            constrain_contract_category(record.category)
        return record

    async def list_records(
        self,
        *,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ContractRecord], int]:
        category = constrain_contract_category()
        base_query = select(ContractRecord).where(ContractRecord.is_deleted.is_(False))
        count_query = select(func.count(ContractRecord.id)).where(
            ContractRecord.is_deleted.is_(False)
        )
        if category is not None:
            base_query = base_query.where(ContractRecord.category == category)
            count_query = count_query.where(ContractRecord.category == category)

        if keyword:
            like_pattern = f"%{keyword}%"
            keyword_filter = or_(
                ContractRecord.title.ilike(like_pattern),
                ContractRecord.contract_number.ilike(like_pattern),
                ContractRecord.seller_name.ilike(like_pattern),
            )
            base_query = base_query.where(keyword_filter)
            count_query = count_query.where(keyword_filter)

        total_result = await self.session.execute(count_query)
        total = total_result.scalar() or 0

        result = await self.session.execute(
            base_query.order_by(ContractRecord.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all()), total


class PurchaseRequestRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        request: PurchaseRequest,
        items: list[PurchaseRequestItem],
    ) -> PurchaseRequest:
        await assert_request_scope(
            self.session,
            category=request.category,
            department=request.request_department,
        )
        self.session.add(request)
        await self.session.flush()
        request_id = str(request.id)
        for item in items:
            item.purchase_request_id = request_id
        self.session.add_all(items)
        await self.session.flush()
        return request

    async def get(self, request_id: UUID) -> PurchaseRequest | None:
        result = await self.session.execute(
            select(PurchaseRequest).where(
                PurchaseRequest.id == request_id,
                PurchaseRequest.is_deleted.is_(False),
            )
        )
        request = result.scalar_one_or_none()
        if request is not None:
            await assert_request_scope(
                self.session,
                category=request.category,
                department=request.request_department,
            )
        return request

    async def lock_and_check_import_duplicate(self, duplicate_key: str) -> bool:
        """Serialize the check and creation within the current import transaction."""
        lock_key = f"procurement.purchase-request-import:{duplicate_key}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0)))
        )
        result = await self.session.execute(
            select(PurchaseRequest.category, PurchaseRequest.request_department)
            .where(
                PurchaseRequest.import_duplicate_key == duplicate_key,
                PurchaseRequest.is_deleted.is_(False),
            )
            .distinct()
        )
        scopes = result.all()
        for category, department in scopes:
            try:
                await assert_request_scope(
                    self.session, category=category, department=department
                )
            except PurchaseRequestScopeDenied:
                continue
            return True
        if scopes:
            raise PurchaseRequestScopeDenied("采购申请不在当前页面授权范围内")
        return False

    async def get_for_update(self, request_id: UUID) -> PurchaseRequest | None:
        result = await self.session.execute(
            select(PurchaseRequest)
            .where(
                PurchaseRequest.id == request_id,
                PurchaseRequest.is_deleted.is_(False),
            )
            .with_for_update()
        )
        request = result.scalar_one_or_none()
        if request is not None:
            await assert_request_scope(
                self.session,
                category=request.category,
                department=request.request_department,
            )
        return request

    @staticmethod
    def _items_query() -> Select[tuple[PurchaseRequestItem]]:
        return (
            select(PurchaseRequestItem)
            .where(PurchaseRequestItem.is_deleted.is_(False))
            .order_by(PurchaseRequestItem.sequence.asc())
        )

    @staticmethod
    def _approvals_query() -> Select[tuple[PurchaseRequestApproval]]:
        return (
            select(PurchaseRequestApproval)
            .where(PurchaseRequestApproval.is_deleted.is_(False))
            .order_by(
                PurchaseRequestApproval.approval_time,
                PurchaseRequestApproval.created_at,
                PurchaseRequestApproval.id,
            )
        )

    async def list_items(self, request_id: UUID) -> list[PurchaseRequestItem]:
        rows = await self.session.scalars(
            self._items_query().where(
                PurchaseRequestItem.purchase_request_id == str(request_id)
            )
        )
        return list(rows.all())

    async def list_approvals(self, request_id: UUID) -> list[PurchaseRequestApproval]:
        rows = await self.session.scalars(
            self._approvals_query().where(
                PurchaseRequestApproval.purchase_request_id == str(request_id)
            )
        )
        return list(rows.all())

    async def list_page_children(
        self, requests: list[PurchaseRequest]
    ) -> tuple[
        dict[str, list[PurchaseRequestItem]], dict[str, list[PurchaseRequestApproval]]
    ]:
        if not requests:
            return {}, {}

        # Match the authorized page rows again if a request was moved or deleted.
        page_keys = [
            (request.id, request.category, request.request_department)
            for request in requests
        ]
        request_ids = select(cast(PurchaseRequest.id, String(36))).where(
            PurchaseRequest.is_deleted.is_(False),
            tuple_(
                PurchaseRequest.id,
                PurchaseRequest.category,
                PurchaseRequest.request_department,
            ).in_(page_keys),
        )
        items = await self.session.scalars(
            self._items_query().where(
                PurchaseRequestItem.purchase_request_id.in_(request_ids)
            )
        )
        items_by_request: dict[str, list[PurchaseRequestItem]] = defaultdict(list)
        for item in items:
            items_by_request[item.purchase_request_id].append(item)

        approvals = await self.session.scalars(
            self._approvals_query().where(
                PurchaseRequestApproval.purchase_request_id.in_(request_ids)
            )
        )
        approvals_by_request: dict[str, list[PurchaseRequestApproval]] = defaultdict(
            list
        )
        for approval in approvals:
            approvals_by_request[approval.purchase_request_id].append(approval)
        return items_by_request, approvals_by_request

    async def list_requests(
        self,
        *,
        category: str | None = None,
        status: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[PurchaseRequest], int]:
        query = select(PurchaseRequest).order_by(PurchaseRequest.created_at.desc())
        if status:
            query = query.where(PurchaseRequest.status == status)
        return await self._list_request_page(
            query, category=category, keyword=keyword, page=page, page_size=page_size
        )

    async def _list_request_page(
        self,
        query: Select[tuple[PurchaseRequest]],
        *,
        category: str | None,
        keyword: str | None,
        page: int,
        page_size: int,
    ) -> tuple[list[PurchaseRequest], int]:
        category = constrain_request_category(category)
        departments = await request_department_names(self.session)
        query = query.where(PurchaseRequest.is_deleted.is_(False))
        if departments is not None:
            query = query.where(PurchaseRequest.request_department.in_(departments))
        if category:
            query = query.where(PurchaseRequest.category == category)
        if keyword:
            query = query.where(
                PurchaseRequest.request_department.ilike(f"%{keyword}%")
            )

        total = await self.session.scalar(
            query.order_by(None).with_only_columns(func.count(PurchaseRequest.id))
        )
        result = await self.session.scalars(
            query.order_by(PurchaseRequest.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.all()), total or 0

    async def list_purchase_order_lines(
        self,
        *,
        start_date: date,
        end_date: date,
        status: str,
        category: str | None = None,
        page: int | None = None,
        page_size: int | None = None,
    ) -> tuple[list[tuple[PurchaseRequest, PurchaseRequestItem]], int]:
        category = constrain_request_category(category)
        departments = await request_department_names(self.session)
        request_item_match = PurchaseRequestItem.purchase_request_id == cast(
            PurchaseRequest.id, String
        )
        filters = [
            PurchaseRequest.is_deleted.is_(False),
            PurchaseRequestItem.is_deleted.is_(False),
            PurchaseRequest.status == status,
            PurchaseRequest.request_date >= start_date,
            PurchaseRequest.request_date < end_date,
        ]
        if category:
            filters.append(PurchaseRequest.category == category)
        if departments is not None:
            filters.append(PurchaseRequest.request_department.in_(departments))

        query = (
            select(PurchaseRequest, PurchaseRequestItem)
            .select_from(PurchaseRequest)
            .join(PurchaseRequestItem, request_item_match)
            .where(*filters)
        )
        total = None
        if page is not None and page_size is not None:
            total = await self.session.scalar(
                query.with_only_columns(func.count(PurchaseRequestItem.id))
            )
            query = query.offset((page - 1) * page_size).limit(page_size)

        # Match the workbook's department blocks and resolve all pagination ties.
        query = query.order_by(
            PurchaseRequest.request_department.collate("C").asc(),
            PurchaseRequest.request_date.asc(),
            PurchaseRequest.category.collate("C").asc(),
            PurchaseRequest.id.asc(),
            PurchaseRequestItem.sequence.asc(),
            PurchaseRequestItem.id.asc(),
        )
        result = await self.session.execute(query)
        rows = [(row[0], row[1]) for row in result.all()]
        return rows, len(rows) if total is None else total

    async def list_requests_by_approval(
        self,
        *,
        approval_role: str,
        result: str,
        category: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[PurchaseRequest], int]:
        approval_subquery = (
            select(
                PurchaseRequestApproval.purchase_request_id,
                func.max(PurchaseRequestApproval.approval_time).label(
                    "latest_approval_time"
                ),
            )
            .where(
                PurchaseRequestApproval.is_deleted.is_(False),
                PurchaseRequestApproval.approval_role == approval_role,
                PurchaseRequestApproval.result == result,
            )
            .group_by(PurchaseRequestApproval.purchase_request_id)
            .subquery()
        )
        request_id_match = (
            cast(PurchaseRequest.id, String(36))
            == approval_subquery.c.purchase_request_id
        )
        query = (
            select(PurchaseRequest)
            .join(approval_subquery, request_id_match)
            .order_by(approval_subquery.c.latest_approval_time.desc())
        )
        return await self._list_request_page(
            query, category=category, keyword=keyword, page=page, page_size=page_size
        )

    async def replace_items(
        self,
        request_id: UUID,
        items: list[PurchaseRequestItem],
    ) -> None:
        await self.session.execute(
            update(PurchaseRequestItem)
            .where(
                PurchaseRequestItem.purchase_request_id == str(request_id),
                PurchaseRequestItem.is_deleted.is_(False),
            )
            .values(is_deleted=True)
        )
        for item in items:
            item.purchase_request_id = str(request_id)
        self.session.add_all(items)
        await self.session.flush()

    async def add_approval(
        self,
        approval: PurchaseRequestApproval,
    ) -> PurchaseRequestApproval:
        self.session.add(approval)
        await self.session.flush()
        return approval

    async def delete(self, request_id: UUID) -> bool:
        """软删除采购申请及其明细、审批记录。"""
        stmt = (
            update(PurchaseRequest)
            .where(
                PurchaseRequest.id == request_id,
                PurchaseRequest.is_deleted.is_(False),
            )
            .values(is_deleted=True)
        )
        result = await self.session.execute(stmt)
        if int(getattr(result, "rowcount", 0) or 0) == 0:
            return False
        request_id_str = str(request_id)
        await self.session.execute(
            update(PurchaseRequestItem)
            .where(PurchaseRequestItem.purchase_request_id == request_id_str)
            .values(is_deleted=True)
        )
        await self.session.execute(
            update(PurchaseRequestApproval)
            .where(PurchaseRequestApproval.purchase_request_id == request_id_str)
            .values(is_deleted=True)
        )
        return True


@dataclass(frozen=True)
class HistoricalUnitPrice:
    material_name: str
    unit_price: Decimal


class MaterialPriceRepository:
    """查询历史物料价格记录。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def search(
        self,
        *,
        keyword: str | None = None,
        source_type: str | None = None,
        cost_category: str | None = None,
        sub_inventory: str | None = None,
        data_year: int | None = None,
        material_codes: set[str] | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        model = MaterialPriceRecord
        filters: list[ColumnElement[bool]] = [model.is_deleted.is_(False)]
        if keyword:
            pattern = f"%{_escape_like(keyword)}%"
            filters.append(
                or_(
                    model.material_code.ilike(pattern, escape="\\"),
                    model.material_name.ilike(pattern, escape="\\"),
                    model.material_alias.ilike(pattern, escape="\\"),
                )
            )
        if material_codes is not None:
            if not material_codes:
                return [], 0
            filters.append(model.material_code.in_(material_codes))
        if source_type:
            filters.append(model.source_type == source_type)
        if cost_category:
            filters.append(model.cost_category == cost_category)
        if sub_inventory:
            filters.append(model.sub_inventory == sub_inventory)
        if data_year is not None:
            filters.append(model.data_year == data_year)

        unit = func.btrim(model.unit)
        # 历史价推荐口径：单价统计只取该物料近 3 年（最新年度-2 起），
        # 批次/供应商计数与异常标记保留全历史
        base = (
            select(
                model.material_code.label("material_code"),
                model.material_name.label("material_name"),
                unit.label("unit"),
                model.cost_category.label("cost_category"),
                model.sub_inventory.label("sub_inventory"),
                model.supplier_name.label("supplier_name"),
                model.unit_price.label("unit_price"),
                model.price_flag.label("price_flag"),
                model.data_year.label("data_year"),
                func.max(model.data_year)
                .over(partition_by=[model.material_code, unit])
                .label("group_latest_year"),
            )
            .where(*filters)
            .subquery()
        )
        recent = base.c.group_latest_year - base.c.data_year <= 2
        grouped = (
            select(
                base.c.material_code.label("material_code"),
                func.max(base.c.material_name).label("material_name"),
                base.c.unit.label("unit"),
                func.max(base.c.cost_category).label("cost_category"),
                func.string_agg(
                    func.distinct(base.c.sub_inventory),
                    "、",
                ).label("sub_inventory"),
                func.count().label("batch_count"),
                func.count(func.distinct(base.c.supplier_name)).label("supplier_count"),
                func.max(base.c.data_year).label("latest_year"),
                case(
                    (base.c.unit != "", func.min(base.c.unit_price).filter(recent))
                ).label("min_price"),
                case(
                    (base.c.unit != "", func.max(base.c.unit_price).filter(recent))
                ).label("max_price"),
                case(
                    (base.c.unit != "", func.avg(base.c.unit_price).filter(recent))
                ).label("avg_price"),
                func.coalesce(
                    func.bool_or(base.c.price_flag == "suspicious"),
                    False,
                ).label("has_suspicious"),
            )
            .group_by(base.c.material_code, base.c.unit)
            .subquery()
        )
        total = await self.session.scalar(select(func.count()).select_from(grouped))
        result = await self.session.execute(
            select(grouped)
            .order_by(grouped.c.material_code, grouped.c.unit)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return [dict(row._mapping) for row in result.all()], int(total or 0)

    async def search_matched_pairs(
        self,
        *,
        keyword: str | None = None,
        source_type: str | None = None,
        cost_category: str | None = None,
        sub_inventory: str | None = None,
        data_year: int | None = None,
    ) -> list[tuple[str, str]]:
        """关键词命中的（物料编码, 计价单位）组合（升序），用于与台账命中合并分页。"""
        model = MaterialPriceRecord
        unit = func.btrim(model.unit)
        filters: list[ColumnElement[bool]] = [model.is_deleted.is_(False)]
        if keyword:
            pattern = f"%{_escape_like(keyword)}%"
            filters.append(
                or_(
                    model.material_code.ilike(pattern, escape="\\"),
                    model.material_name.ilike(pattern, escape="\\"),
                    model.material_alias.ilike(pattern, escape="\\"),
                )
            )
        if source_type:
            filters.append(model.source_type == source_type)
        if cost_category:
            filters.append(model.cost_category == cost_category)
        if sub_inventory:
            filters.append(model.sub_inventory == sub_inventory)
        if data_year is not None:
            filters.append(model.data_year == data_year)
        result = await self.session.execute(
            select(model.material_code, unit)
            .where(*filters)
            .distinct()
            .order_by(model.material_code.asc(), unit.asc())
        )
        return [(row[0], row[1] or "") for row in result.all()]

    async def list_records(self, material_code: str) -> list[MaterialPriceRecord]:
        result = await self.session.execute(
            select(MaterialPriceRecord)
            .where(
                MaterialPriceRecord.material_code == material_code,
                MaterialPriceRecord.is_deleted.is_(False),
            )
            .order_by(
                MaterialPriceRecord.data_year.asc(),
                MaterialPriceRecord.batch_no.asc(),
                MaterialPriceRecord.id.asc(),
            )
        )
        return list(result.scalars().all())

    async def latest_prices_by_unit(
        self, codes: set[str]
    ) -> dict[str, dict[str, HistoricalUnitPrice]]:
        """补价推荐价：每个物料和单位近 3 年（最新年度-2 起）的最高价（不含税原值）。"""
        if not codes:
            return {}
        model = MaterialPriceRecord
        unit = func.btrim(model.unit)
        base = (
            select(
                model.material_code.label("material_code"),
                model.material_name.label("material_name"),
                unit.label("unit"),
                model.unit_price.label("unit_price"),
                model.data_year.label("data_year"),
                func.max(model.data_year)
                .over(partition_by=[model.material_code, unit])
                .label("group_latest_year"),
            )
            .where(
                model.material_code.in_(codes),
                model.is_deleted.is_(False),
                model.unit_price > 0,
            )
            .subquery()
        )
        statement = (
            select(
                base.c.material_code,
                base.c.unit,
                func.max(base.c.unit_price).label("max_price"),
                func.max(base.c.material_name).label("material_name"),
            )
            .where(base.c.group_latest_year - base.c.data_year <= 2)
            .group_by(base.c.material_code, base.c.unit)
        )
        result = await self.session.execute(statement)
        by_code: dict[str, dict[str, HistoricalUnitPrice]] = defaultdict(dict)
        for row in result.all():
            by_code[row.material_code][row.unit] = HistoricalUnitPrice(
                material_name=row.material_name, unit_price=row.max_price
            )
        return dict(by_code)

    async def find_price_codes_by_name(
        self, keyword: str, *, limit: int = 8
    ) -> list[tuple[str, str]]:
        """按名称片段查找有历史价的物料，仅用于确认身份。"""
        cleaned = keyword.strip()
        if not cleaned:
            return []
        model = MaterialPriceRecord
        pattern = f"%{_escape_like(cleaned)}%"
        yearly = (
            select(
                model.material_code.label("material_code"),
                model.data_year.label("data_year"),
                func.max(model.material_name).label("material_name"),
            )
            .where(
                model.material_name.ilike(pattern, escape="\\"),
                model.is_deleted.is_(False),
                model.unit_price > 0,
            )
            .group_by(model.material_code, model.data_year)
            .subquery()
        )
        statement = (
            select(
                yearly.c.material_code,
                yearly.c.material_name,
            )
            .distinct(yearly.c.material_code)
            .order_by(yearly.c.material_code, yearly.c.data_year.desc())
            .limit(limit)
        )
        result = await self.session.execute(statement)
        return [(row.material_code, row.material_name) for row in result.all()]
