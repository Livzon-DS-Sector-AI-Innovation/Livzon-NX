"""Scoped insight authorization, evidence and human decisions."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO

from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import production_model_status as production_model_status
from app.modules.equipment.public_api import downtime_workshops
from app.modules.production.insight_models import ProductionInsight as Record
from app.modules.production.insight_schemas import (
    AnalysisResult,
    AnalyzeRequest,
    Insight,
    Reference,
    ReviewLog,
    ReviewRequest,
    Signal,
    Source,
    Workbench,
)
from app.modules.production.insight_scope import FA, Scope, resolve
from app.modules.production.insight_signals import BEIJING, collect
from app.modules.production.production_stage_access import overview_product_stages
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService

PAGE = "production:insights"
SCOPE = FA.key
PAGE_SIZE = 40


@dataclass(frozen=True)
class Access:
    actor: User
    sources: list[Source]
    operate: bool
    approve: bool
    export: bool
    scope: Scope = FA
    delete: bool = False


async def access(db: AsyncSession, user: User, scope: Scope = FA) -> Access:
    fermentation = scope.stage == "fermentation"
    equipment = fermentation and scope.workshop != "unassigned"
    if user.role == "admin":
        full: list[Source] = ["production"]
        if equipment:
            full.append("equipment")
        if fermentation:
            full.append("anomaly")
        return Access(user, full, True, True, True, scope, delete=True)
    grants = await PagePermissionService().effective_grants(db, user=user)
    readable = [g for g in grants if {"access", "query"}.issubset(g.permissions)]
    page = next((g for g in readable if g.page_key == PAGE), None)
    overview = next((g for g in readable if g.page_key == "production:overview"), None)
    if (
        page is None
        or overview is None
        or (
            overview.visible_sections is not None
            and scope.product not in overview.visible_sections
        )
        or (
            page.visible_sections is not None
            and scope.product not in page.visible_sections
        )
        or not overview_product_stages(readable, scope.product)[
            0 if fermentation else 1
        ]
        or (scope.page and not any(g.page_key == scope.page for g in readable))
    ):
        raise HTTPException(403, "需要智能分析及对应产品、车间和工段的查询权限")
    # A permission from another role must not expand the current product.
    candidates = page.role_sources if page.source == "role" else [page]
    matching = [
        item
        for item in candidates
        if "query" in item.permissions
        and (item.visible_sections is None or scope.product in item.visible_sections)
    ]
    if not matching:
        raise HTTPException(403, "无权查询当前产品的智能分析")
    sources: list[Source] = ["production"]
    if equipment and any(g.page_key == "equipment:summary" for g in readable):
        workshops = await downtime_workshops(db, user)
        if workshops is None or scope.workshop in workshops:
            sources.append("equipment")
    for grant in readable:
        if (
            fermentation
            and grant.page_key == "production:anomalies"
            and (
                grant.visible_sections is None
                or scope.product in grant.visible_sections
            )
        ):
            candidates = grant.role_sources if grant.source == "role" else [grant]
            if any(
                "query" in g.permissions
                and (g.visible_sections is None or scope.product in g.visible_sections)
                for g in candidates
            ):
                sources.append("anomaly")
    writers = [g for g in matching if "operate" in g.permissions]
    operate = "operate" in page.permissions and bool(writers)

    def permitted(action: str) -> bool:
        return (
            operate
            and action in page.sensitive_actions
            and any(action in g.sensitive_actions for g in writers)
        )

    return Access(
        user,
        sources,
        operate,
        permitted("approve"),
        permitted("sensitive_export"),
        scope,
        delete=permitted("delete"),
    )


def fingerprint(signal: Signal, scope: Scope = FA) -> str:
    data = json.dumps([scope.key, signal.model_dump(mode="json")], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def _records(auth: Access) -> Select[tuple[Record]]:
    return select(Record).where(
        Record.workshop == auth.scope.workshop,
        Record.product == auth.scope.product,
        Record.stage == auth.scope.stage,
        Record.source.in_(auth.sources),
        Record.is_deleted.is_(False),
    )


def _restore(row: Record) -> Insight:
    obj = Insight.model_validate(
        {
            **row.snapshot,
            "revision": row.revision,
            "digest": row.digest,
            "state": row.state,
        }
    )
    scope = resolve(row.workshop, row.product)
    if (
        scope.stage != row.stage
        or obj.signal.source != row.source
        or fingerprint(obj.signal, scope) != row.digest
    ):
        raise HTTPException(409, "分析依据不一致，请重新核查")
    return obj


def _fresh(signal: Signal, scope: Scope = FA) -> Insight:
    return Insight(
        signal=signal, digest=fingerprint(signal, scope), revision=0, state="open"
    )


def _conflict() -> HTTPException:
    return HTTPException(409, "数据已发生变化，请刷新后核对")


async def workbench(
    db: AsyncSession, auth: Access, page: int, library_page: int, current_page: int = 1
) -> Workbench:
    today = datetime.now(BEIJING).date()
    extraction = None
    if auth.scope.stage == "extraction":
        from app.modules.production.insight_extraction import overview

        signals, extraction, count = await overview(db, auth.scope, today)
        plan = extraction.planned is not None
    else:
        signals, plan, count = await collect(
            db, auth.actor, auth.sources, today, auth.scope
        )
    live = {fingerprint(s, auth.scope): _fresh(s, auth.scope) for s in signals}
    query = _records(auth)
    if live:
        for row in await db.scalars(query.where(Record.digest.in_(live.keys()))):
            live[row.digest] = _restore(row)
    manual = query.where(
        Record.source == "production",
        Record.state.in_(["open", "pending"]),
        Record.snapshot["signal"]["kind"].as_string() == "问数核查",
    )
    for saved in await db.scalars(manual):
        live[saved.digest] = _restore(saved)
    ordered = query.order_by(Record.updated_at.desc(), Record.id)
    archive = ordered.where(Record.state == "accepted")
    history = [
        _restore(row)
        for row in await db.scalars(
            ordered.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
        )
    ]
    library = [
        _restore(row)
        for row in await db.scalars(
            archive.offset((library_page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
        )
    ]
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    library_total = await db.scalar(
        select(func.count()).select_from(archive.order_by(None).subquery())
    )
    active = sorted(
        (x for x in live.values() if x.state in {"open", "pending"}),
        key=lambda x: (x.signal.day, x.digest),
        reverse=True,
    )
    return Workbench(
        product=auth.scope.product,
        workshop=auth.scope.workshop,
        stage=auth.scope.stage,
        as_of=today,
        current=active[(current_page - 1) * PAGE_SIZE : current_page * PAGE_SIZE],
        current_total=len(active),
        history=history,
        library=library,
        total=total or 0,
        library_total=library_total or 0,
        model_status=await production_model_status(db),
        source_access=auth.sources,
        can_operate=auth.operate,
        can_approve=auth.approve,
        can_export=auth.export,
        can_delete=auth.delete,
        plan_available=plan,
        extraction=extraction,
        output_count=count,
    )


async def _load(
    db: AsyncSession, auth: Access, ref: Reference, *, live: bool
) -> tuple[Record | None, Insight]:
    row = await db.scalar(_records(auth).where(Record.digest == ref.digest))
    matched = None
    if live and row and _restore(row).signal.kind == "问数核查":
        # Manual review is against the explicitly transferred, dated snapshot.
        live = False
    if live:
        signals, _, _ = await collect(
            db, auth.actor, auth.sources, datetime.now(BEIJING).date(), auth.scope
        )
        matched = next(
            (s for s in signals if fingerprint(s, auth.scope) == ref.digest), None
        )
        if not matched:
            if row:
                raise _conflict()
            raise HTTPException(404, "未找到该范围的分析事项")
    if row:
        obj = _restore(row)
        if row.revision != ref.revision:
            raise _conflict()
        return row, obj
    if not matched or ref.revision:
        raise HTTPException(404, "未找到该范围的分析记录")
    return None, _fresh(matched, auth.scope)


async def _save(
    db: AsyncSession, auth: Access, row: Record | None, item: Insight
) -> Insight:
    if row is None:
        row = Record(
            workshop=auth.scope.workshop,
            product=auth.scope.product,
            stage=auth.scope.stage,
            source=item.signal.source,
            digest=item.digest,
            created_by=auth.actor.id,
        )
        db.add(row)
    item.revision += 1
    row.updated_by = auth.actor.id
    row.revision = item.revision
    row.state = item.state
    row.snapshot = item.model_dump(mode="json", exclude={"state", "revision", "digest"})
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _conflict() from exc
    return item


async def _lock(db: AsyncSession, auth: Access, ref: Reference) -> None:
    if not auth.operate:
        raise HTTPException(403, "无权操作智能分析")
    acquired = await db.scalar(
        select(func.pg_try_advisory_xact_lock(int(ref.digest[:15], 16)))
    )
    if not acquired:
        raise _conflict()


async def review(db: AsyncSession, auth: Access, body: ReviewRequest) -> Insight:
    await _lock(db, auth, body)
    row, item = await _load(db, auth, body, live=True)
    if item.state not in {"open", "pending"}:
        raise _conflict()
    item.reviews.append(
        ReviewLog(
            **body.review.model_dump(), author=auth.actor.name, at=datetime.now(BEIJING)
        )
    )
    if body.review.outcome == "暂时无法确认":
        item.state = "pending"
    elif body.review.outcome in {"误报", "正常生产波动"}:
        item.state = "closed"
    else:
        item.state = "review"
    return await _save(db, auth, row, item)


async def approve(db: AsyncSession, auth: Access, body: Reference) -> Insight:
    if not auth.approve:
        raise HTTPException(403, "无权复核入库")
    await _lock(db, auth, body)
    row, item = await _load(db, auth, body, live=False)
    if item.state != "review" or not item.reviews:
        raise _conflict()
    item.state = "accepted"
    item.approver = auth.actor.name
    item.approved_at = datetime.now(BEIJING)
    return await _save(db, auth, row, item)


async def analyze(
    db: AsyncSession, auth: Access, body: AnalyzeRequest
) -> AnalysisResult:
    from app.modules.production.insight_llm import generate

    await _lock(db, auth, body)
    row, item = await _load(db, auth, body, live=not body.question)
    if not body.question and item.analysis:
        return AnalysisResult(finding=item.analysis, revision=item.revision)
    if item.state not in {"open", "pending"} and not body.question:
        raise _conflict()
    if body.question and not item.analysis:
        raise HTTPException(409, "请先完成本次分析")
    if await production_model_status(db) != "bound":
        raise HTTPException(503, "生产智能分析未绑定可用的内部模型，请联系系统管理员")
    # Never reuse broader equipment or anomaly material in production-only answers.
    peers = await db.scalars(
        _records(auth)
        .where(
            Record.source == item.signal.source,
            Record.state == "accepted",
            Record.digest != item.digest,
            Record.snapshot["signal"]["kind"].as_string() == item.signal.kind,
        )
        .order_by(Record.updated_at.desc())
        .limit(3)
    )
    cases = [reviews[-1] for r in peers if (reviews := _restore(r).reviews)]
    finding = await generate(item.signal, body.question, cases, auth.scope)
    if not body.question:
        item.analysis = finding
        item.analyzed_at = datetime.now(BEIJING)
        await _save(db, auth, row, item)
    return AnalysisResult(finding=finding, revision=item.revision)


async def export(db: AsyncSession, auth: Access, ref: Reference) -> bytes:
    if not auth.export:
        raise HTTPException(403, "无权导出智能分析")
    _, item = await _load(db, auth, ref, live=False)
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = auth.scope.name + "分析"
    sheet.column_dimensions["A"].width = 22
    sheet.column_dimensions["B"].width = 85

    def line(key: str, value: str) -> None:
        sheet.append([key, value])
        sheet.cell(sheet.max_row, 2).data_type = "s"

    line("车间及工段", auth.scope.label)
    line("分析对象", item.signal.target)
    line("事项", item.signal.title)
    for fact in item.signal.evidence:
        line("核查依据", fact)
    if item.analysis:
        line("AI 分析（辅助）", item.analysis.assessment)
        line("建议核查", item.analysis.check)
    for entry in item.reviews:
        line(entry.outcome, entry.reason)
        line("处理结果", entry.action)
        line("核查人", f"{entry.author} {entry.at.isoformat()}")
    if item.approver:
        line("入库复核", f"{item.approver} {item.approved_at}")
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()
