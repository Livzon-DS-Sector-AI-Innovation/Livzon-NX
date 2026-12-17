"""Immutable, scope-bound business observations. No prompts or conversation data."""

from __future__ import annotations

import hashlib
import json
from calendar import monthrange
from datetime import date, datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    JsonValue,
    model_validator,
)
from sqlalchemy import Date, Index, String, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.identity.data_scope import (
    current_page_actor,
    current_page_data_scope,
    current_page_key,
    current_page_visible_sections,
)
from app.platform.identity.models import User
from app.shared.base_model import BaseModel as OrmBase

Quality = Literal["complete", "partial", "invalid", "no_data", "unavailable"]
Kind = Literal["plan", "electricity", "forecast", "error"]


def today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def shift(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, 1)


def last(day: date) -> date:
    return day.replace(day=monthrange(day.year, day.month)[1])


def fingerprint(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str, allow_nan=False).encode()
    ).hexdigest()


class MetricScope(BaseModel):
    tenant: str
    page: str
    scope: str

    @classmethod
    def granted(cls, user: User | None, page: str, scope_type: str) -> MetricScope:
        if user is None or user.status != "active" or user.is_deleted:
            raise HTTPException(403, "无法核实指标授权")
        if user.role != "admin":
            scope = current_page_data_scope.get()
            if (
                current_page_actor.get() is not user
                or current_page_key.get() != page
                or scope is None
                or scope.get("scope_type") != scope_type
                or scope.get("department_ids")
                or current_page_visible_sections.get()
            ):
                raise HTTPException(403, "当前数据范围不支持此指标")
        return cls(tenant=user.tenant_key or "default", page=page, scope=scope_type)


class PeriodQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    end_month: date | None = Field(
        None, description="截止自然月，填写月初日期，默认本月"
    )
    months: int = Field(6, ge=1, le=24, description="连续月份数，包含截止月")
    history: bool = Field(False, description="仅查已保存的历史版本，不重算")
    page: int = Field(1, ge=1)
    page_size: int = Field(12, ge=1, le=24)

    @model_validator(mode="after")
    def check_month(self) -> PeriodQuery:
        if self.end_month and (
            self.end_month.day != 1
            or self.end_month > today()
            or self.end_month.year < 2000
        ):
            raise ValueError("请使用不晚于本月的月初日期")
        return self

    @property
    def end(self) -> date:
        return self.end_month or shift(today(), 0)

    @property
    def start(self) -> date:
        return shift(self.end, 1 - self.months)


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    month: date
    through: date
    source: str
    version: str = "1"
    unit: str | None = None
    workshop: str | None = None
    product: str | None = None
    status: Quality
    expected: int = Field(ge=0)
    valid: int = Field(ge=0)
    issues: list[str] = Field(default_factory=list)
    missing_dates: list[date] = Field(default_factory=list)
    values: dict[str, FiniteFloat | None]
    basis: list[UUID] = Field(default_factory=list)


class MetricRow(Observation):
    revision: UUID
    generated_at: datetime
    source_digest: str


class MetricReport(BaseModel):
    definitions: dict[str, str]
    rows: list[MetricRow]
    page: int
    page_size: int
    total: int
    has_more: bool
    historical: bool


class QualitySummary(BaseModel):
    kind: Kind
    status: Quality
    assessed_at: datetime
    month: date
    expected: int
    valid: int
    issues: list[str]


class MetricRecord(OrmBase):
    __abstract__ = True
    __tablename__ = "metric_history"
    tenant: Mapped[str] = mapped_column(String(128))
    scope: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(20))
    month: Mapped[date] = mapped_column(Date)
    digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


def metric_table(schema: str) -> tuple[UniqueConstraint, Index, dict[str, str]]:
    return (
        UniqueConstraint("tenant", "scope", "digest", name="uq_metric_observation"),
        Index("ix_metric_period", "tenant", "scope", "kind", "month", "created_at"),
        {"schema": schema},
    )


def _row(record: MetricRecord) -> MetricRow:
    return MetricRow(
        **Observation.model_validate(record.payload).model_dump(),
        revision=record.id,
        generated_at=record.created_at,
        source_digest=record.digest,
    )


class MetricHistory:
    def __init__(self, db: AsyncSession, model: type[MetricRecord], grant: MetricScope):
        self.db = db
        self.model = model
        self.tenant = grant.tenant
        self.scope = fingerprint(grant.model_dump())

    async def save(self, item: Observation, source_revision: object) -> MetricRow:
        payload = item.model_dump(mode="json")
        digest = fingerprint([payload, source_revision])
        table = self.model
        stmt = insert(table).values(
            tenant=self.tenant,
            scope=self.scope,
            month=item.month,
            kind=item.kind,
            digest=digest,
            updated_at=func.clock_timestamp(),
            payload=payload,
        )
        # Keep the original values and timestamp on reassessment.
        result = await self.db.scalar(
            stmt.on_conflict_do_update(
                constraint="uq_metric_observation",
                set_={"updated_at": func.clock_timestamp()},
            ).returning(table),
            execution_options={"populate_existing": True},
        )
        if result is None:
            raise RuntimeError("未取得指标版本")
        return _row(result)

    async def read(
        self,
        kind: Kind,
        query: PeriodQuery,
        *,
        workshop: str | None = None,
        product: str | None = None,
        split_product: bool | None = None,
        include_next: bool = False,
    ) -> tuple[list[MetricRow], int]:
        t = self.model
        stmt = select(t).where(
            t.tenant == self.tenant,
            t.scope == self.scope,
            t.kind == kind,
            t.is_deleted.is_(False),
            t.month.between(
                query.start, shift(query.end, 1) if include_next else query.end
            ),
        )
        if kind == "forecast":
            # A refusal is an assessment, never an issued prediction.
            stmt = stmt.where(t.payload["status"].astext == "complete")
        if workshop:
            stmt = stmt.where(t.payload["workshop"].astext == workshop)
        if split_product is not None:
            column = t.payload["product"].astext
            stmt = stmt.where(
                column.is_not(None) if split_product else column.is_(None)
            )
        if product:
            stmt = stmt.where(t.payload["product"].astext == product)
        total = await self.db.scalar(select(func.count()).select_from(stmt.subquery()))
        records = await self.db.scalars(
            stmt.order_by(t.month.desc(), t.created_at.desc(), t.id)
            .offset((query.page - 1) * query.page_size)
            .limit(query.page_size)
        )
        return [_row(row) for row in records], total or 0

    async def latest(self, kind: Kind) -> QualitySummary | None:
        t = self.model
        record = await self.db.scalar(
            select(t)
            .where(
                t.tenant == self.tenant,
                t.scope == self.scope,
                t.kind == kind,
                t.is_deleted.is_(False),
            )
            .order_by(t.updated_at.desc(), t.month.desc(), t.id)
            .limit(1)
        )
        if not record:
            return None
        item = _row(record)
        return QualitySummary(
            kind=item.kind,
            status=item.status,
            assessed_at=record.updated_at,
            month=item.month,
            expected=item.expected,
            valid=item.valid,
            issues=item.issues,
        )


def report(
    query: PeriodQuery, definitions: dict[str, str], rows: list[MetricRow], total: int
) -> MetricReport:
    return MetricReport(
        definitions=definitions,
        rows=rows,
        total=total,
        page=query.page,
        page_size=query.page_size,
        has_more=query.page * query.page_size < total,
        historical=query.history,
    )
