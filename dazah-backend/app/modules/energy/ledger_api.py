"""Native ledger API for entry, reporting, imports and notifications."""

from contextlib import suppress
from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.request_timing import current_timing, report_stage
from app.core.response import success_response
from app.modules.energy.entry_card_schedule import (
    ENTRY_CARD_KIND,
    EntryCardRun,
    entry_card_progress,
    queue_manual_entry_cards,
    read_entry_card_settings,
    save_entry_card_settings,
)
from app.modules.energy.entry_card_signals import EntryCardStage, wake_entry_card_stage
from app.modules.energy.entry_cards import retry_entry_card_receipt, submission_lines
from app.modules.energy.ledger_imports import confirm_import, preview_import
from app.modules.energy.ledger_models import EnergyNotificationRun
from app.modules.energy.ledger_notification_history import restore_notification_history
from app.modules.energy.ledger_notifications import read_bot, save_bot
from app.modules.energy.ledger_numbers import (
    number_snapshot,
    read_number_month,
    write_number,
)
from app.modules.energy.ledger_schemas import (
    BotResponse,
    BotWrite,
    DirectReadingResponse,
    DirectReadingWrite,
    EnergyApiResponse,
    EntryCardDayProgress,
    EntryCardSend,
    EntryCardSendResponse,
    EntryCardSettings,
    EntryCardSettingsWrite,
    EntryDataset,
    ImportResponse,
    LedgerOptions,
    MeterResponse,
    NotificationResponse,
    NotificationReview,
    NumberImportConfirm,
    RevisionResponse,
    WorkbookCell,
    WorkbookCreate,
    WorkbookDataset,
    WorkbookEdit,
    WorkbookHistory,
    WorkbookNumberWrite,
    WorkbookReport,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.modules.energy.ledger_workbook_edits import WorkbookEdits
from app.platform.identity.deps import RequiredUser

router = APIRouter()


async def ledger_service(
    user: RequiredUser, db: AsyncSession = Depends(get_db)
) -> EnergyLedgerService:
    return EnergyLedgerService(db, user)


@router.get("/ledger-options", response_model=EnergyApiResponse[LedgerOptions])
async def options(
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    return success_response(
        LedgerOptions(is_manager=await service.is_manager(), people=[]).model_dump(
            mode="json"
        )
    )


@router.get("/input-fields", response_model=EnergyApiResponse[list[MeterResponse]])
async def meters(
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    return success_response(
        [item.model_dump(mode="json") for item in await service.meters()]
    )


@router.get(
    "/reporting/datasets", response_model=EnergyApiResponse[list[WorkbookDataset]]
)
async def workbook_datasets(
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    datasets = await EnergyWorkbookService(service).datasets(year, month)
    return success_response(
        [item.model_dump(mode="json", exclude_none=True) for item in datasets]
    )


@router.post(
    "/reporting/datasets",
    response_model=EnergyApiResponse[WorkbookDataset],
    responses={
        409: {"description": "ENERGY_WORKBOOK_NAME_EXISTS 或 ENERGY_WORKBOOK_LIMIT"},
        422: {"description": "ENERGY_WORKBOOK_NAME 或请求校验失败"},
    },
)
async def create_workbook_dataset(
    payload: WorkbookCreate,
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    edits = WorkbookEdits(EnergyWorkbookService(service), payload.year, payload.month)
    return success_response((await edits.create(payload)).model_dump(mode="json"))


def _workbook_response(report: WorkbookReport) -> Response:
    body = EnergyApiResponse[WorkbookReport](data=report)
    return Response(content=body.model_dump_json(), media_type="application/json")


@router.get("/reporting/workbook", response_model=EnergyApiResponse[WorkbookReport])
async def workbook_report(
    request: Request,
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    dataset: str = Query(..., max_length=100),
    service: EnergyLedgerService = Depends(ledger_service),
) -> Response:
    workbook = EnergyWorkbookService(service)
    runtime = getattr(request.app.state, "energy_reports", None)
    with report_stage("edits"):
        edits = await workbook.edits(year, month) if runtime is not None else None
    if runtime is not None and edits is not None and not edits.records:
        with report_stage("snapshot"):
            snapshot = await number_snapshot(service.db, year, month)
        with report_stage("render"):
            body = await runtime.render(year, month, dataset, snapshot)
            if body is not None:
                return Response(content=body, media_type="application/json")
            # Keep the original snapshot even if a concurrent import commits.
            workbook.number_months[year, month] = await read_number_month(
                service.db, year, month, snapshot=snapshot
            )
    timing = current_timing()
    if timing is not None:
        timing.report_mode = "fallback"
    with report_stage("render"):
        return _workbook_response(await workbook.report(year, month, dataset))


@router.get(
    "/reporting/workbook/history",
    response_model=EnergyApiResponse[WorkbookHistory],
    responses={404: {"description": "报表或字段不存在"}},
)
async def workbook_history(
    day: date,
    dataset: str = Query(..., min_length=1, max_length=100),
    column: int = Query(..., ge=2, le=200),
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    if not 2000 <= day.year <= 2100:
        raise AppException(422, "查询日期超出报表范围")
    edits = await EnergyWorkbookService(service).edits(day.year, day.month)
    history = await edits.history(dataset, day, column)
    return success_response(history.model_dump(mode="json"))


@router.put(
    "/reporting/workbook",
    response_model=EnergyApiResponse[WorkbookReport],
    responses={
        409: {
            "description": "ENERGY_WORKBOOK_STALE、ENERGY_WORKBOOK_FIELD "
            "或 ENERGY_WORKBOOK_LIMIT"
        },
        422: {
            "description": "ENERGY_WORKBOOK_CELL、ENERGY_WORKBOOK_REASON 或请求校验失败"
        },
    },
)
async def save_workbook_report(
    payload: WorkbookEdit,
    service: EnergyLedgerService = Depends(ledger_service),
) -> Response:
    edits = WorkbookEdits(EnergyWorkbookService(service), payload.year, payload.month)
    return _workbook_response(await edits.save(payload))


@router.get("/input-number", response_model=EnergyApiResponse[WorkbookReport | None])
async def workbook_entry_numbers(
    reading_date: date,
    dataset: str = Query(..., max_length=100),
    service: EnergyLedgerService = Depends(ledger_service),
) -> Response:
    month = await EnergyWorkbookService(service).number_month(
        reading_date.year, reading_date.month
    )
    report = month.report(dataset)
    if report is None:
        return success_response(None)
    row = report.rows[reading_date.day - 1]
    result = report.model_copy(
        update={
            "rows": [row],
            "expected_count": len(report.columns),
            "available_count": sum(
                cell.value is not None for cell in row.cells.values()
            ),
        }
    )
    return _workbook_response(result)


@router.put("/input-number", response_model=EnergyApiResponse[WorkbookCell])
async def update_workbook_number(
    payload: WorkbookNumberWrite, service: EnergyLedgerService = Depends(ledger_service)
) -> JSONResponse:
    return success_response(
        (await write_number(service, payload)).model_dump(mode="json")
    )


@router.get("/reporting/workbook/export")
async def export_workbook(
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    dataset: str | None = Query(None, max_length=100),
    service: EnergyLedgerService = Depends(ledger_service),
) -> Response:
    from asyncio import to_thread

    from app.modules.energy.ledger_exports import build_workbook_export

    workbook = EnergyWorkbookService(service)
    names = (
        [dataset]
        if dataset
        else [item.name for item in await workbook.datasets(year, month)]
    )
    sheets = [await workbook.report(year, month, name) for name in names]
    return Response(
        await to_thread(build_workbook_export, sheets),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="energy-workbook-{year}-{month:02d}.xlsx"'
            )
        },
    )


@router.get(
    "/ledger-history/reading/{entity_id}",
    response_model=EnergyApiResponse[list[RevisionResponse]],
)
async def reading_history(
    entity_id: UUID, service: EnergyLedgerService = Depends(ledger_service)
) -> JSONResponse:
    return success_response(
        [
            item.model_dump(mode="json")
            for item in await service.reading_history(entity_id)
        ]
    )


@router.get("/bot-config", response_model=EnergyApiResponse[BotResponse])
async def get_bot(
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    return success_response((await read_bot(service.db)).model_dump(mode="json"))


@router.put("/bot-config", response_model=EnergyApiResponse[BotResponse])
async def put_bot(
    payload: BotWrite, service: EnergyLedgerService = Depends(ledger_service)
) -> JSONResponse:
    await service.require_manager()
    await service.repo.serialize_write()
    return success_response(
        (await save_bot(service.db, payload, service.actor_id)).model_dump(mode="json")
    )


@router.get(
    "/entry-card-calendar",
    response_model=EnergyApiResponse[list[EntryCardDayProgress]],
)
async def get_entry_card_calendar(
    dataset: EntryDataset,
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    progress = await entry_card_progress(service, dataset, year, month)
    return success_response([item.model_dump(mode="json") for item in progress])


@router.get("/entry-card-settings", response_model=EnergyApiResponse[EntryCardSettings])
async def get_entry_cards(
    reading_date: date | None = None,
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    return success_response(
        (
            await read_entry_card_settings(service, datetime.now(UTC), reading_date)
        ).model_dump(mode="json")
    )


@router.put(
    "/entry-card-settings",
    response_model=EnergyApiResponse[EntryCardSettings],
    responses={
        409: {
            "description": (
                "ENERGY_ENTRY_CARD_SETTINGS_CHANGED – 计划版本已变更、"
                "ENERGY_ENTRY_CARD_ALREADY_QUEUED – 今日卡片已入队"
            )
        },
        422: {
            "description": (
                "输入不合法、ENERGY_ENTRY_CARD_RECIPIENT_INVALID "
                "或 ENERGY_ENTRY_CARD_FIELDS_INVALID、ENERGY_ENTRY_CARD_TIME_PAST"
                "、ENERGY_ENTRY_CARD_TEMPLATE_DAYS_INVALID – 模板天数不匹配"
            )
        },
    },
)
async def put_entry_cards(
    payload: EntryCardSettingsWrite,
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    await service.require_manager()
    result = await save_entry_card_settings(service, payload, datetime.now(UTC))
    return success_response(result.model_dump(mode="json"))


@router.post(
    "/entry-card-sends",
    response_model=EnergyApiResponse[EntryCardSendResponse],
    responses={
        409: {"description": "ENERGY_ENTRY_CARD_BOT_DISABLED – 机器人未启用"},
        422: {
            "description": (
                "输入不合法、ENERGY_ENTRY_CARD_RECIPIENT_INVALID、"
                "ENERGY_ENTRY_CARD_FIELDS_INVALID、"
                "ENERGY_ENTRY_CARD_WORKBOOK_FIELDS_MISSING "
                "或 ENERGY_ENTRY_CARD_DATE_IN_FUTURE"
            )
        },
    },
)
async def send_entry_card(
    payload: EntryCardSend, service: EnergyLedgerService = Depends(ledger_service)
) -> JSONResponse:
    await service.require_manager()
    runs = await queue_manual_entry_cards(service, payload, datetime.now(UTC))
    result = EntryCardSendResponse(
        **_notification_response(runs[0]).model_dump(), queued_count=len(runs)
    )
    return success_response(result.model_dump(mode="json"))


def _notification_response(run: EnergyNotificationRun) -> NotificationResponse:
    result = NotificationResponse.model_validate(run, from_attributes=True)
    if run.definition.get("kind") == ENTRY_CARD_KIND:
        data = EntryCardRun.model_validate(run.definition)
        result.is_entry_card = True
        result.dataset = data.dataset
        result.reading_date = data.reading_date
        result.recipient_name = data.recipient_name
        result.part_number = data.part_number
        result.part_count = data.part_count
        if run.status == "completed":
            if data.receipt_pending:
                result.receipt_status = "pending"
            elif data.receipt_failed:
                result.receipt_status = "failed"
    else:
        if isinstance(reading_date := run.definition.get("reading_date"), str):
            with suppress(ValueError):
                result.reading_date = date.fromisoformat(reading_date)
        if isinstance(recipient_name := run.definition.get("recipient_name"), str):
            result.recipient_name = recipient_name
    return result


@router.get(
    "/entry-card-receipts", response_model=EnergyApiResponse[list[NotificationResponse]]
)
async def own_entry_card_receipts(
    reading_date: date,
    dataset: str = Query(..., min_length=1, max_length=100),
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    run = EnergyNotificationRun
    rows = await service.db.scalars(
        select(run)
        .where(
            run.is_deleted.is_(False),
            run.status == "completed",
            run.definition["kind"].astext == ENTRY_CARD_KIND,
            run.definition["target"].astext == str(service.actor_id),
            run.definition["dataset"].astext == dataset,
            run.definition["reading_date"].astext == reading_date.isoformat(),
            or_(
                run.definition["receipt_pending"].as_boolean().is_(True),
                run.definition["receipt_failed"].as_boolean().is_(True),
            ),
        )
        .order_by(run.created_at.desc(), run.id)
        .limit(50)
    )
    return success_response(
        [_notification_response(row).model_dump(mode="json") for row in rows]
    )


@router.post(
    "/entry-card-receipts/{record_id}/retry",
    response_model=EnergyApiResponse[NotificationResponse],
    responses={
        409: {
            "description": (
                "ENERGY_ENTRY_CARD_RECEIPT_NOT_RETRYABLE 或 "
                "ENERGY_ENTRY_CARD_RECEIPT_BOT_UNAVAILABLE"
            )
        },
    },
)
async def retry_card_receipt(
    record_id: UUID, service: EnergyLedgerService = Depends(ledger_service)
) -> JSONResponse:
    run = await retry_entry_card_receipt(service, record_id)
    return success_response(_notification_response(run).model_dump(mode="json"))


@router.get(
    "/notification-runs", response_model=EnergyApiResponse[list[NotificationResponse]]
)
async def notifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    message_type: Literal["entry_card", "submission_receipt"] | None = None,
    recipient: str | None = Query(None, max_length=160),
    reading_date_from: date | None = None,
    reading_date_to: date | None = None,
    send_status: Literal[
        "pending",
        "sending",
        "retry",
        "failed",
        "sent",
        "skipped",
        "unknown",
        "missed",
        "closed",
    ]
    | None = None,
    save_status: Literal["unsaved", "received", "completed", "submission_failed"]
    | None = None,
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    if reading_date_from and reading_date_to and reading_date_from > reading_date_to:
        raise AppException(422, "填报开始日期不能晚于结束日期")
    run = EnergyNotificationRun
    kind = run.definition["kind"].astext
    reading_date = run.definition["reading_date"].astext
    query = select(run)
    if message_type == "entry_card" or save_status:
        query = query.where(kind == ENTRY_CARD_KIND)
    if message_type == "submission_receipt":
        query = query.where(kind.is_distinct_from(ENTRY_CARD_KIND))
    if recipient and (name := recipient.strip()):
        query = query.where(
            run.definition["recipient_name"].astext.icontains(name, autoescape=True)
        )
    if reading_date_from:
        query = query.where(reading_date >= reading_date_from.isoformat())
    if reading_date_to:
        query = query.where(reading_date <= reading_date_to.isoformat())
    if send_status == "sent":
        query = query.where(
            run.status.in_(("sent", "received", "completed", "submission_failed"))
        )
    elif send_status:
        query = query.where(run.status == send_status)
    if save_status:
        query = query.where(
            run.status == ("sent" if save_status == "unsaved" else save_status)
        )
    rows = (
        await service.db.scalars(
            query.order_by(
                run.created_at.desc(),
                run.task_id,
                run.definition["part_number"].as_integer(),
                run.id,
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    records = [(item, _notification_response(item)) for item in rows]
    if (
        any(item.status == "submission_failed" for item in rows)
        and await service.is_manager()
    ):
        for item, result in records:
            if item.status == "submission_failed" and result.is_entry_card:
                data = EntryCardRun.model_validate(item.definition)
                names = {field.point_id: name for name, field in data.fields.items()}
                result.failed_values = submission_lines(data) or [
                    f"{names.get(value.point_id, str(value.point_id))} · {value.value}"
                    for value in data.values
                ]
    await restore_notification_history(service.db, records)
    return success_response([result.model_dump(mode="json") for _, result in records])


@router.post(
    "/notification-runs/{record_id}/retry",
    response_model=EnergyApiResponse[NotificationResponse],
)
async def retry_notification(
    record_id: UUID,
    service: EnergyLedgerService = Depends(ledger_service),
    review: NotificationReview | None = None,
) -> JSONResponse:
    await service.require_manager()
    run = await service.db.scalar(
        select(EnergyNotificationRun)
        .where(
            EnergyNotificationRun.id == record_id,
            EnergyNotificationRun.is_deleted.is_(False),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not run:
        raise AppException(
            404, "消息不存在", detail={"error_code": "ENERGY_RUN_NOT_FOUND"}
        )
    action = review.action if review else "retry"
    previous = run.status
    stage = None
    if (
        action == "save"
        and previous == "submission_failed"
        and run.definition.get("kind") == ENTRY_CARD_KIND
        and run.definition.get("values")
        and run.message_id
    ):
        run.definition = {
            **run.definition,
            "receipt_pending": False,
            "receipt_failed": False,
            "receipt_attempts": 0,
            "save_attempts": 0,
        }
        run.status = "received"
        stage = EntryCardStage.SAVE
    elif action == "dismiss" and previous in {"unknown", "missed"}:
        run.status = "closed"
    elif not run.message_id and (
        (action == "retry" and previous in {"failed", "retry"})
        or (action == "resend" and previous in {"unknown", "missed"})
    ):
        if action == "resend":
            run.definition = {**run.definition, "reviewed": True}
        run.status = "pending"
        stage = EntryCardStage.SEND
    else:
        raise AppException(
            409,
            "消息状态已变化，请刷新后再操作",
            detail={"error_code": "ENERGY_RUN_CONFLICT"},
        )
    service.revision(
        "notification",
        run,
        run.attempts + 1,
        {
            "previous_status": previous,
            "previous_attempts": run.attempts,
            "action": action,
            "previous_error": run.error,
        },
        review.reason if review else "人工重试消息",
    )
    run.updated_by = service.actor_id
    run.error, run.next_attempt_at = None, None
    if stage == EntryCardStage.SEND:
        run.attempts = 0
    await service.db.flush()
    if stage:
        await wake_entry_card_stage(service.db, stage)
    return success_response(_notification_response(run).model_dump(mode="json"))


@router.post("/imports/preview", response_model=EnergyApiResponse[ImportResponse])
async def import_preview(
    year: int = Query(..., ge=2000, le=2100),
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    file: UploadFile = File(...),
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    if (
        not file.filename
        or not file.filename.lower().endswith(".xlsx")
        or file.content_type
        not in {
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/octet-stream",
            "application/zip",
        }
    ):
        raise AppException(422, "请上传 XLSX 格式文件")
    content = await file.read(10 * 1024 * 1024 + 1)
    return success_response(
        (
            await preview_import(
                service, content, year, start_date, end_date, numbers_only=True
            )
        ).model_dump(mode="json")
    )


@router.post(
    "/imports/{batch_id}/confirm", response_model=EnergyApiResponse[ImportResponse]
)
async def import_confirm(
    batch_id: UUID,
    payload: NumberImportConfirm,
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    return success_response(
        (await confirm_import(service, batch_id, payload)).model_dump(mode="json")
    )


@router.get("/input-readings", response_model=EnergyApiResponse[DirectReadingResponse])
async def input_readings(
    reading_date: date,
    dataset: str = Query(..., max_length=100),
    service: EnergyLedgerService = Depends(ledger_service),
) -> JSONResponse:
    from app.modules.energy.ledger_entry import read_entries

    return success_response(
        (await read_entries(service, reading_date, dataset)).model_dump(mode="json")
    )


@router.put("/input-readings", response_model=EnergyApiResponse[DirectReadingResponse])
async def save_input_readings(
    payload: DirectReadingWrite, service: EnergyLedgerService = Depends(ledger_service)
) -> JSONResponse:
    from app.modules.energy.ledger_entry import write_entries

    return success_response(
        (await write_entries(service, payload)).model_dump(mode="json")
    )
