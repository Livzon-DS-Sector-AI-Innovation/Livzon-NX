"""Insert identifiable Agent demonstration records into the local development DB."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory, engine
from app.core.dev_migration import check_current
from app.modules.hr.models import AnnualTrainingPlan
from app.modules.procurement.models import PurchaseRequest, PurchaseRequestItem
from app.modules.procurement.schemas import (
    PurchaseRequestCategory,
    PurchaseRequestStatus,
)
from app.modules.production.models import ProductionPlan
from app.modules.production.schedule_draft_models import (
    DRAFT_PRODUCT,
    ScheduleDraftRecord,
)
from app.modules.quality.models.contacts import DepartmentWeeklyConfirmation
from app.modules.registration.models.knowledge import (
    KnowledgeArticle,
    KnowledgeCategory,
)
from app.modules.warehouse.models import RawMaterialInventory
from app.platform.identity.models import User
from app.shared.base_model import BaseModel

assert User.__table__ is not None

MARKER = "AGENT-DEMO"
DEPARTMENT = "Agent模拟验证部"
MATERIAL = f"{MARKER}-M01"


def demo_id(ref: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"dazah/development/agent-demo/v1/{ref}")


async def insert_once(db: AsyncSession, row: BaseModel) -> int:
    existing = await db.get(type(row), row.id)
    if existing is not None:
        if existing.is_deleted:
            raise RuntimeError("同标识模拟记录已删除，请人工核对后重新编号")
        if (
            isinstance(existing, ScheduleDraftRecord)
            and existing.note == MARKER and existing.product_code == MARKER
        ):
            existing.product_code = DRAFT_PRODUCT
        return 0
    db.add(row)
    await db.flush()
    return 1


async def seed() -> dict[str, int]:
    settings = get_settings()
    dev = urlsplit(settings.DATABASE_URL)
    test = urlsplit(settings.TEST_DATABASE_URL or "")
    if (
        settings.APP_ENV != "development"
        or dev.hostname != "db"
        or (not dev.path or dev.path == test.path or "test" in dev.path.casefold())
    ):
        raise RuntimeError("请在本地开发 Compose 的 app 内执行，目标必须为开发库")
    check_current()
    engine.echo = False
    now = datetime.now(UTC)
    today = now.astimezone(ZoneInfo("Asia/Shanghai")).date()
    year, week, _ = today.isocalendar()
    purchase_id = demo_id("purchase-request")
    category_id = demo_id("knowledge-category")
    groups: dict[str, list[BaseModel]] = {
        "production": [
            ProductionPlan(
                id=demo_id("production-plan"),
                workshop=DEPARTMENT,
                product_name=f"{MARKER} 模拟产品",
                plan_date=today,
                remarks=MARKER,
            ),
            ScheduleDraftRecord(
                id=demo_id("production-draft"),
                product_code=DRAFT_PRODUCT,
                note=MARKER,
                params={},
                params_hash="ad5ab54166c64010b65d33fe7676d120",
                days=[],
                summary={},
                validation={},
            ),
        ],
        "warehouse": [
            RawMaterialInventory(
                id=demo_id("warehouse-raw"),
                code=MATERIAL,
                name=f"{MARKER} 模拟物料",
                available=12,
                safety=3,
                unit="件",
                source=MARKER,
                remark=MARKER,
                import_key=sha256(MATERIAL.encode()).hexdigest(),
                last_synced_at=now,
            ),
        ],
        "procurement": [
            PurchaseRequest(
                id=purchase_id,
                category=PurchaseRequestCategory.office.value,
                request_department=DEPARTMENT,
                request_date=today,
                status=PurchaseRequestStatus.pending_department_head.value,
                attachment_note=MARKER,
                total_amount=Decimal("10.00"),
                status_updated_at=now,
            ),
            PurchaseRequestItem(
                id=demo_id("purchase-item"),
                purchase_request_id=str(purchase_id),
                sequence=1,
                product_name=f"{MARKER} 办公物料",
                item_category=PurchaseRequestCategory.office.value,
                quantity=Decimal(2),
                unit="件",
                unit_price=Decimal(5),
                total_amount=Decimal(10),
            ),
        ],
        "quality": [
            DepartmentWeeklyConfirmation(
                id=demo_id("quality-weekly"),
                department=DEPARTMENT,
                week_key=f"{year}-W{week:02}",
                production_status="running",
                deviation_status="unsubmitted",
            ),
        ],
        "hr": [
            AnnualTrainingPlan(
                id=demo_id("hr-training-plan"),
                year=today.year,
                department=DEPARTMENT,
                plan_level="部门级",
                version="DEMO",
                remarks=MARKER,
            ),
        ],
        "registration": [
            KnowledgeCategory(
                id=category_id,
                name=f"{MARKER} 模拟分类",
                description=MARKER,
            ),
            KnowledgeArticle(
                id=demo_id("knowledge-article"),
                category_id=category_id,
                title=f"{MARKER} 模拟文章",
                content="此文章仅用于 Agent 开发验证。",
                tags=MARKER,
                is_published=True,
                published_at=now,
            ),
        ],
    }
    async with async_session_factory() as db, db.begin():
        await db.execute(select(func.pg_advisory_xact_lock(297406027)))
        counts = {}
        for module, rows in groups.items():
            counts[module] = 0
            for row in rows:
                counts[module] += await insert_once(db, row)
    return counts


if __name__ == "__main__":
    print({"marker": MARKER, "inserted": asyncio.run(seed())})
