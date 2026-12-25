"""Personal dialogue snapshots. Each read requires all contributing source grants."""

from datetime import datetime
from io import BytesIO
from uuid import UUID

from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import (
    inquiry_data,
    inquiry_facts,
    inquiry_model,
)
from app.modules.production import (
    insight_service as insights,
)
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual as Actual,
)
from app.modules.production.inquiry_schemas import (
    Dataset,
    InquiryAnswer,
    InquiryAsk,
    InquiryDialogue,
    InquiryEdit,
    InquiryHeader,
    InquiryHistory,
    InquiryItem,
    InquiryTable,
    InquiryTransfer,
)
from app.modules.production.insight_models import (
    FaInquiryThread as Thread,
)
from app.modules.production.insight_models import (
    FaInquiryTurn as Turn,
)
from app.modules.production.insight_models import ProductionInsight as Record
from app.modules.production.insight_question import validated_question
from app.modules.production.insight_schemas import Insight, Signal
from app.modules.production.insight_signals import BEIJING

PAGE = 30
WINDOW = 5


def _visible(auth: insights.Access, allowed: list[Dataset]) -> Select[tuple[Thread]]:
    return select(Thread).where(
        Thread.product == auth.scope.product,
        Thread.workshop == auth.scope.workshop,
        Thread.stage == auth.scope.stage,
        Thread.owner_id == auth.actor.id,
        Thread.is_deleted.is_(False),
        Thread.sources.contained_by(
            [*allowed, *("scope." + key for key in auth.sources)]
        ),
    )


def _header(row: Thread) -> InquiryHeader:
    header = InquiryHeader.model_validate(row, from_attributes=True)
    header.updated_at = header.updated_at.astimezone(BEIJING)
    return header


def _write(auth: insights.Access) -> None:
    if not auth.operate:
        raise HTTPException(403, "无权操作智能问数")


async def history(db: AsyncSession, auth: insights.Access, page: int) -> InquiryHistory:
    allowed = await inquiry_data.available(db, auth)
    records = list(
        await db.scalars(
            _visible(auth, allowed)
            .order_by(Thread.updated_at.desc(), Thread.id)
            .offset((page - 1) * PAGE)
            .limit(PAGE + 1)
        )
    )
    return InquiryHistory(
        threads=[_header(r) for r in records[:PAGE]],
        available=allowed,
        more=len(records) > PAGE,
    )


async def _thread(
    db: AsyncSession, auth: insights.Access, thread_id: UUID, write: bool = False
) -> Thread:
    if write:
        _write(auth)
        if not await db.scalar(
            select(func.pg_try_advisory_xact_lock(thread_id.int >> 68))
        ):
            raise insights._conflict()
    allowed = await inquiry_data.available(db, auth)
    row = await db.scalar(_visible(auth, allowed).where(Thread.id == thread_id))
    if not row:
        raise HTTPException(404, "对话不存在或权限已变更")
    return row


def _items(thread: Thread) -> Select[tuple[Turn]]:
    return select(Turn).where(Turn.thread_id == thread.id, Turn.is_deleted.is_(False))


async def _window(
    db: AsyncSession, thread: Thread, before: int | None = None
) -> InquiryDialogue:
    statement = _items(thread)
    if before:
        statement = statement.where(Turn.sequence < before)
    found = list(
        await db.scalars(statement.order_by(Turn.sequence.desc()).limit(WINDOW + 1))
    )
    return InquiryDialogue(
        thread=_header(thread),
        more=len(found) > WINDOW,
        turns=[
            InquiryItem.model_validate(item, from_attributes=True)
            for item in reversed(found[:WINDOW])
        ],
    )


async def dialogue(
    db: AsyncSession, auth: insights.Access, thread_id: UUID, before: int | None
) -> InquiryDialogue:
    return await _window(db, await _thread(db, auth, thread_id), before)


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise insights._conflict() from None


async def edit(
    db: AsyncSession,
    auth: insights.Access,
    thread_id: UUID,
    revision: int,
    body: InquiryEdit | None,
) -> InquiryHeader:
    if body is None and not auth.delete:
        raise HTTPException(403, "无权删除当前产品的问数对话")
    row = await _thread(db, auth, thread_id, True)
    if row.revision != revision:
        raise insights._conflict()
    if body:
        row.title = validated_question(body.title, auth.scope)
    else:
        row.is_deleted = True
    row.updated_by = auth.actor.id
    row.updated_at = datetime.now(BEIJING)
    row.revision += 1
    header = _header(row)
    await _commit(db)
    return header


def summary(tables: list[InquiryTable]) -> str:
    lines = []
    for idx, table in enumerate(tables):
        s = table.stats
        name = table.name + ("（对比期）" if table.comparison else "")
        detail = f"{name} {s.count} 条" if s.count else f"{name}未查到匹配记录"
        if s.total is not None:
            detail += f"，合计 {s.total:,.2f} kg，均值 {s.average:,.2f} kg"
        lines.append(detail)
        if table.comparison and idx and tables[idx - 1].source == table.source:
            current = tables[idx - 1].stats.total
            if current is not None and s.total is not None:
                lines.append(inquiry_facts.difference(current, s.total))
    from app.modules.production.insight_extraction import completion_lines

    lines.extend(completion_lines(tables))
    return "\n".join(lines)


async def ask(
    db: AsyncSession, auth: insights.Access, body: InquiryAsk
) -> InquiryDialogue:
    _write(auth)
    question = validated_question(body.question, auth.scope)
    prior: list[InquiryItem] = []
    row = None
    if body.thread_id:
        row = await _thread(db, auth, body.thread_id, True)
        prior = (await _window(db, row)).turns
    if body.revision != (row.revision if row else 0):
        raise insights._conflict()
    if await insights.production_model_status(db) != "bound":
        raise HTTPException(503, "请先绑定生产管理内部模型")
    allowed = await inquiry_data.available(db, auth)
    now = datetime.now(BEIJING)
    # A subtraction from an authorized snapshot needs no new model query plan.
    narrowed = (
        inquiry_data.exclude_previous(prior[-1].answer, question)
        if prior and "output" in allowed
        else None
    )
    if narrowed is not None:
        plan, tables = narrowed
    else:
        plan = await inquiry_model.plan_query(
            question, prior, allowed, now.date(), auth.scope
        )
        tables = await inquiry_data.query(db, auth, plan, now, question=question)
    result = InquiryAnswer(
        plan=plan,
        summary=summary(tables),
        tables=tables,
        interpretation=await inquiry_model.explain(question, plan, tables, auth.scope),
    )
    if row is None:
        row = Thread(
            product=auth.scope.product,
            workshop=auth.scope.workshop,
            stage=auth.scope.stage,
            owner_id=auth.actor.id,
            created_by=auth.actor.id,
            title=question[:60],
            sources=[],
        )
        db.add(row)
    sources = set(row.sources) | set(plan.datasets)
    if "experience" in sources:
        sources.update("scope." + key for key in auth.sources)
    row.sources = sorted(sources)
    row.revision = body.revision + 1
    row.updated_at = datetime.now(BEIJING)
    row.updated_by = auth.actor.id
    await db.flush()
    db.add(
        Turn(
            thread_id=row.id,
            sequence=prior[-1].sequence + 1 if prior else 1,
            question=question,
            answer=result.model_dump(mode="json"),
            created_by=auth.actor.id,
        )
    )
    await db.flush()
    out = await _window(db, row)
    await _commit(db)
    return out


async def _answer(db: AsyncSession, thread: Thread, sequence: int) -> InquiryAnswer:
    turn = await db.scalar(_items(thread).where(Turn.sequence == sequence))
    if not turn:
        raise HTTPException(404, "未找到该条问答")
    return InquiryAnswer.model_validate(turn.answer)


async def transfer(
    db: AsyncSession, auth: insights.Access, thread_id: UUID, body: InquiryTransfer
) -> Insight:
    thread = await _thread(db, auth, thread_id, True)
    answer = await _answer(db, thread, body.sequence)
    item = next(
        (
            r
            for t in answer.tables
            if t.source == "output"
            for r in t.rows
            if r.batch == body.batch
        ),
        None,
    )
    if not item or item.day is None or item.kg is None:
        raise HTTPException(422, "请选择有放罐日期的登记产量")
    actual = await db.scalar(
        select(Actual).where(
            Actual.product_code == auth.scope.product,
            Actual.batch_no == body.batch,
            Actual.is_deleted.is_(False),
        )
    )
    if not actual or inquiry_data.output_row(actual, item.tank) != item:
        raise insights._conflict()
    # Share only a current ledger fact, never the private question or the AI response.
    proposal = insights._fresh(
        Signal(
            kind="问数核查",
            target=body.batch,
            day=item.day,
            title=f"{body.batch} 放罐产量核查",
            evidence=[f"{item.day} 登记放罐产量 {item.kg} kg"],
        ),
        auth.scope,
    )
    await insights._lock(db, auth, proposal)
    existing = await db.scalar(
        insights._records(auth).where(Record.digest == proposal.digest)
    )
    if existing:
        return insights._restore(existing)
    return await insights._save(db, auth, None, proposal)


async def export(
    db: AsyncSession, auth: insights.Access, thread_id: UUID, sequence: int
) -> bytes:
    if not auth.export:
        raise HTTPException(403, "无权导出")
    answer = await _answer(db, await _thread(db, auth, thread_id), sequence)
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    site = auth.scope.site if auth.scope.stage == "extraction" else auth.scope.workshop
    sheet.title = f"{site} {auth.scope.product} 问数"

    def line(*values: object) -> None:
        sheet.append(list(values))
        for index, value in enumerate(values, 1):
            if isinstance(value, str):
                sheet.cell(sheet.max_row, index).data_type = "s"

    line("台账统计", answer.summary)
    line("AI 解读", answer.interpretation)
    for t in answer.tables:
        line(t.name, t.stats.label, t.note)
        line("分组", "条数", "合计 kg", "均值 kg")
        for g in [t.stats, *t.groups]:
            line(g.label, g.count, g.total, g.average)
        unit = {
            "receipts": "产品量 kg",
            "inbound": "入库量 kg",
            "finished": "入库量 kg",
            "confirmed": "已确认入库 kg",
            "unconfirmed": "待确认 kg",
            "extract_plan": "计划 kg",
            "reported": "填报完成 kg",
        }.get(t.source, "产量 kg")
        line("日期", "批号", "罐号", "类型", unit, "说明")
        for r in t.rows:
            line(r.day, r.batch, r.tank, r.kind, r.kg, r.detail)
        line(
            f"展示 {len(t.rows)}/{t.stats.count} 条明细，"
            f"{len(t.groups)}/{t.group_count} 个分组"
        )
    for col, width in zip("ABCDEF", [22, 42, 34, 25, 20, 34], strict=True):
        sheet.column_dimensions[col].width = width
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()
