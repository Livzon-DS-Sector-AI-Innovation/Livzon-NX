from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import delete, func, null, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.modules.registration.api.certificates import router as certificate_router
from app.modules.registration.models import (
    RegistrationCertificateEntry,
    RegistrationCertificateReminderNotification,
)
from app.modules.registration.scheduled import CertificateReminderGenerator
from app.modules.registration.service import certificate
from app.modules.registration.service.certificate import CertificateWorkbookService
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User


def _entry(**overrides: object) -> RegistrationCertificateEntry:
    values: dict[str, object] = {
        "id": uuid4(),
        "sheet_key": "international-registration",
        "sheet_name": "国外注册",
        "sheet_title": "国外注册证书",
        "source_sequence": 1,
        "certificate_name": "证书A",
        "acceptance_number": "受理号",
        "approval_number": "批件号",
        "certificate_number": "CERT-1",
        "issuing_authority": "国家药监局",
        "issue_date": "2026.01.01",
        "validity_period": "2026.01.01-2026.12.31",
        "expiry_date": "2026.12.31",
        "product_scope": "产品A\n产品B",
        "quality_standard": "标准",
        "page_count": 3,
        "remarks": "备注",
        "created_at": datetime(2026, 1, 1),
        "updated_at": datetime(2026, 1, 2),
    }
    values.update(overrides)
    return RegistrationCertificateEntry(**values)


def test_certificate_normalization_mapping_and_summary_helpers() -> None:
    assert certificate._normalize_text(" a\r\n b ") == "a\nb"
    assert certificate._normalize_text(date(2026, 1, 2)) == "2026.01.02"
    assert certificate._preserve_text(datetime(2026, 1, 2)) == "2026.01.02"
    assert certificate._normalize_optional(" - ") is None
    assert certificate._normalize_optional(" 有效 ") == "有效"
    assert certificate._preserve_optional(" ") == " "
    assert certificate._is_template_placeholder_value("——")
    assert not certificate._is_template_placeholder_value(None)
    assert certificate._extract_date("有效期：2026/8/26") == date(2026, 8, 26)
    assert certificate._extract_date("长期") is None
    assert certificate._extract_date("bad") is None
    assert certificate._format_date(date(2026, 8, 26)) == "2026.08.26"
    assert certificate._format_date(None) is None
    assert certificate._calculate_expiry_status("2000.01.01") == "已过期"
    assert (
        certificate._calculate_expiry_status(
            (date.today() + timedelta(days=30)).strftime("%Y.%m.%d")
        )
        == "90天内到期"
    )
    assert (
        certificate._calculate_expiry_status(
            (date.today() + timedelta(days=120)).strftime("%Y.%m.%d")
        )
        == "有效"
    )
    assert certificate._calculate_expiry_status("长期") == "无明确期限"
    assert certificate._parse_page_count("共 12 页") == 12
    assert certificate._parse_page_count("无") is None
    assert certificate._split_lines("产品A\n-\n产品B") == ["产品A", "产品B"]
    assert certificate._normalize_group_text(" A\n B ") == "a b"
    assert certificate._extract_sequence(" 12 ") == 12
    assert certificate._extract_sequence("bad") is None

    payload = certificate._map_values_to_entry_payload(
        "domestic-registration",
        "国内注册",
        "标题",
        {
            "证照名称": "证书",
            "编号": "NO-1",
            "发证机关": "机关",
            "有效期/复验期": "2026.01.01-2026.12.31",
            "页数": "20页",
        },
        source_sequence=2,
    )
    assert payload["certificate_number"] == "NO-1"
    assert payload["page_count"] == 20
    assert payload["expiry_date"] == "2026.12.31"

    entry = _entry()
    assert certificate._build_row_values(entry)["证书编号"] == "CERT-1"
    for sheet_key in ("domestic-registration", "domestic-gmp", "international-gmp"):
        assert certificate._build_row_values(_entry(sheet_key=sheet_key))
    assert certificate._build_sheet_row(entry).expiry_status
    assert certificate._build_record_summary(entry).certificate_name == "证书A"
    summary = certificate._build_sheet_summary("international-registration", [entry])
    assert summary.total_records == 1
    assert summary.product_count == 2
    assert certificate._build_reminder_content([entry] * 11, 90).count("证书A") == 10
    assert (
        certificate._count_due_entries_for_setting(
            [
                _entry(
                    expiry_date=(date.today() + timedelta(days=1)).strftime("%Y.%m.%d")
                )
            ],
            90,
        )
        == 1
    )


def _certificate_workbook() -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for meta in certificate.CERTIFICATE_SHEET_CONFIG:
        sheet = workbook.create_sheet(str(meta["name"]))
        headers = certificate._get_sheet_headers(meta)
        sheet.cell(1, 1).value = str(meta["name"])
        for index, header in enumerate(headers, start=1):
            sheet.cell(2, index).value = header
        for index, header in enumerate(headers, start=1):
            sheet.cell(3, index).value = (
                1 if index == 1 else "证书" if header == "证照名称" else "2026.01.01"
            )
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def test_certificate_workbook_parser_and_sheet_writer() -> None:
    entries = certificate._load_entries_from_workbook_bytes(_certificate_workbook())
    assert len(entries) == len(certificate.CERTIFICATE_SHEET_CONFIG)
    assert entries[0].source_sequence == 1
    incomplete = load_workbook(BytesIO(_certificate_workbook()))
    incomplete.remove(incomplete["国际GMP"])
    incomplete_stream = BytesIO()
    incomplete.save(incomplete_stream)
    with pytest.raises(
        AppException, match="REGISTRATION_WORKBOOK_TEMPLATE_MISMATCH"
    ) as error:
        certificate._load_entries_from_workbook_bytes(incomplete_stream.getvalue())
    assert "缺少子表" in error.value.message

    workbook = Workbook()
    sheet = workbook.active
    headers = certificate._get_sheet_headers(certificate.CERTIFICATE_SHEET_CONFIG[0])
    for index, header in enumerate(headers, start=1):
        sheet.cell(3, index).value = header
        sheet.cell(4, index).value = 1 if index == 1 else "旧模板"
    certificate._fill_certificate_sheet(
        sheet,
        [{"序号": 1, "证照名称": "新证书"}, {"序号": 2, "证照名称": "第二证书"}],
        headers=headers,
        start_row=3,
        template_row=4,
    )
    assert sheet.cell(4, 2).value == "新证书"
    assert sheet.cell(5, 2).value == "第二证书"


@pytest.mark.asyncio
async def test_certificate_reminder_content_templates() -> None:
    entry = _entry()
    # 默认文案：开头语与溢出提示与历史行为一致
    default_content = certificate._build_reminder_content([entry] * 12, 90)
    assert default_content.startswith("以下证书已进入**到期前 90 天**提醒窗口")
    assert "其余还有 **2** 份" in default_content

    # 自定义模板：占位符渲染，未知占位符原样保留
    custom = certificate._build_reminder_content(
        [entry],
        30,
        header_template=(
            "{date} 共 {count} 份证书，提前 {reminder_days} 天，未知 {nope}"
        ),
        footer_template="溢出 {overflow_count} 条，请处理",
    )
    first_line = custom.split("\n", 1)[0]
    expected_first = (
        f"{date.today().isoformat()} 共 1 份证书，提前 30 天，未知 {{nope}}"
    )
    assert first_line == expected_first
    assert "其余还有" not in custom
    assert "溢出 0 条，请处理" in custom

    # 空白模板回退默认文案
    blank = certificate._build_reminder_content([entry], 90, header_template="   ")
    assert blank.startswith("以下证书已进入**到期前 90 天**提醒窗口")


def _patch_certificate_send_chain(
    monkeypatch: pytest.MonkeyPatch,
    *,
    credentials: tuple[str, str],
    resolved: tuple[str, str] | None,
) -> AsyncMock:
    from app.modules.quality import public_api

    monkeypatch.setattr(
        public_api,
        "get_module_feishu_app_credentials",
        AsyncMock(return_value=credentials),
    )
    monkeypatch.setattr(
        certificate,
        "resolve_feishu_notification_recipient",
        AsyncMock(return_value=resolved),
    )
    send_mock = AsyncMock(return_value="om_mock")
    monkeypatch.setattr(
        certificate,
        "send_user_card_with_message_id",
        send_mock,
    )
    monkeypatch.setattr(certificate, "send_user_card", AsyncMock(return_value=True))
    return send_mock


def _reminder_service(*, setting: SimpleNamespace | None, entries: list) -> tuple:
    session = SimpleNamespace(commit=AsyncMock(), flush=AsyncMock())
    repo = SimpleNamespace(
        serialize_write=AsyncMock(),
        get_reminder_setting=AsyncMock(return_value=setting),
        list_entries=AsyncMock(return_value=entries),
        list_active_reminder_expiries=AsyncMock(return_value=[]),
        create_reminder_notifications=AsyncMock(),
    )
    def recorded_claims(_dispatch):
        return repo.create_reminder_notifications.await_args.args[0]

    repo.list_unconfirmed_reminders = AsyncMock(side_effect=recorded_claims)
    service = CertificateWorkbookService(session)
    service.repository = repo
    service.ensure_seeded = AsyncMock()
    service._get_qa_reminder_recipient_by_open_id = AsyncMock(
        return_value=SimpleNamespace(
            open_id="qa", name="QA", department="QA部", enterprise_email=None
        )
    )
    return service, repo


def _reminder_setting() -> SimpleNamespace:
    return SimpleNamespace(
        is_enabled=True,
        reminder_days=90,
        recipient_open_id="qa",
        recipient_name="QA",
        recipient_department="QA部",
        header_template=None,
        footer_template=None,
    )


@pytest.mark.asyncio
async def test_certificate_reminder_find_due_and_send_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    due_entry = _entry(
        expiry_date=(date.today() + timedelta(days=10)).strftime("%Y.%m.%d")
    )
    service, repo = _reminder_service(
        setting=_reminder_setting(), entries=[due_entry]
    )
    send_mock = _patch_certificate_send_chain(
        monkeypatch,
        credentials=("cli_app", "secret"),
        resolved=("zhangqizhi01", "user_id"),
    )

    batches = await service.find_due_reminder_batch()
    assert len(batches) == 1
    batch = batches[0]
    assert batch.recipient_open_id == "qa"
    assert batch.entry_ids == (due_entry.id,)

    await service.send_due_reminder_batch(batch)
    send_mock.assert_awaited_once()
    kwargs = send_mock.await_args.kwargs
    assert kwargs["open_id"] == "zhangqizhi01"
    assert kwargs["receive_id_type"] == "user_id"
    assert kwargs["app_id"] == "cli_app"
    repo.create_reminder_notifications.assert_awaited_once()
    claim, = repo.create_reminder_notifications.await_args.args[0]
    assert kwargs["request_uuid"] == str(claim.dispatch_id)
    assert claim.message_id == "om_mock"
    assert claim.notified_at is not None
    assert service.session.commit.await_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", ("archive", "disabled", "delivered", "recipient", "expiry", "period")
)
async def test_certificate_reminder_revalidates_queued_batch(
    change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    setting = _reminder_setting()
    entry = _entry(expiry_date=(date.today() + timedelta(days=10)).isoformat())
    service, repo = _reminder_service(setting=setting, entries=[entry])
    send = _patch_certificate_send_chain(
        monkeypatch, credentials=("mock-app", "mock-secret"), resolved=("qa", "user_id")
    )
    batch = (await service.find_due_reminder_batch())[0]
    if change == "archive":
        repo.list_entries.return_value = []
    elif change == "disabled":
        setting.is_enabled = False
    elif change == "recipient":
        setting.recipient_open_id = "qa-new"
    elif change == "expiry":
        entry.expiry_date = (date.today() + timedelta(days=120)).isoformat()
    elif change == "period":
        setting.reminder_days = 5
    else:
        repo.list_active_reminder_expiries.return_value = [
            (entry.id, entry.expiry_date)
        ]

    await service.send_due_reminder_batch(batch)
    send.assert_not_awaited()
    repo.create_reminder_notifications.assert_not_awaited()


@pytest.mark.asyncio
async def test_certificate_reminder_concurrent_replay_observes_committed_receipt(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _entry(expiry_date=(date.today() + timedelta(days=10)).isoformat())
    setting = _reminder_setting()
    setting.recipient_open_id = f"synthetic-{uuid4()}"
    monkeypatch.setattr(
        certificate.RegistrationCertificateRepository,
        "get_reminder_setting",
        AsyncMock(return_value=setting),
    )
    send = _patch_certificate_send_chain(
        monkeypatch, credentials=("mock-app", "mock-secret"), resolved=("qa", "user_id")
    )
    send_started = asyncio.Event()
    continue_send = asyncio.Event()
    sender_pid = None

    async def send_when_released(**_kwargs):
        nonlocal sender_pid
        sender_pid = await first.scalar(select(func.pg_backend_pid()))
        send_started.set()
        await continue_send.wait()
        return "om_parallel"

    send.side_effect = send_when_released
    async with mirror_session_factory() as session:
        session.add(entry)
        await session.commit()

    batch = certificate.CertificateReminderBatch(
        setting.recipient_open_id, setting.reminder_days, (entry.id,)
    )
    generator = CertificateReminderGenerator()
    notification = RegistrationCertificateReminderNotification
    try:
        async with (
            mirror_session_factory() as first,
            mirror_session_factory() as second,
            mirror_session_factory() as observer,
        ):
            second_pid = await second.scalar(select(func.pg_backend_pid()))
            async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
                requests.create_task(generator.execute_one(first, batch))
                try:
                    await send_started.wait()
                    replay = requests.create_task(generator.execute_one(second, batch))
                    blockers = []
                    while sender_pid not in blockers and not replay.done():
                        blockers = await observer.scalar(
                            select(func.pg_blocking_pids(second_pid))
                        )
                        await asyncio.sleep(0.01)
                    assert sender_pid in blockers
                finally:
                    continue_send.set()
            send.assert_awaited_once()
            receipts = await observer.scalars(
                select(notification).where(notification.entry_id == entry.id)
            )
            receipt = receipts.one()
            assert receipt.message_id == "om_parallel"
            assert receipt.notified_at is not None
    finally:
        async with mirror_session_factory() as session:
            await session.execute(
                delete(notification).where(notification.entry_id == entry.id)
            )
            await session.execute(
                delete(RegistrationCertificateEntry).where(
                    RegistrationCertificateEntry.id == entry.id
                )
            )
            await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("snapshot", "confirmed", "expected_sends"),
    [
        ("previous", True, 1),
        ("previous", False, 1),
        ("current", True, 0),
        ("current", False, 0),
        ("unknown", True, 0),
    ],
)
async def test_certificate_reminder_claim_belongs_to_the_expiry_date(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    snapshot: str,
    confirmed: bool,
    expected_sends: int,
) -> None:
    today = date.today()
    expires_on = today + timedelta(days=10)
    entry = _entry(expiry_date=expires_on.isoformat())
    setting = _reminder_setting()
    setting.recipient_open_id = f"synthetic-{uuid4()}"
    monkeypatch.setattr(
        certificate.RegistrationCertificateRepository,
        "get_reminder_setting",
        AsyncMock(return_value=setting),
    )
    send = _patch_certificate_send_chain(
        monkeypatch, credentials=("mock-app", "mock-secret"), resolved=("qa", "user_id")
    )
    batch = certificate.CertificateReminderBatch(
        setting.recipient_open_id, setting.reminder_days, (entry.id,)
    )
    notice = RegistrationCertificateReminderNotification
    previous = notice(
        entry_id=entry.id,
        recipient_open_id=setting.recipient_open_id,
        reminder_days=setting.reminder_days,
        expiry_date={
            "previous": (today - timedelta(days=10)).isoformat(),
            "current": f"{expires_on.year}/{expires_on.month}/{expires_on.day}",
            "unknown": None,
        }[snapshot],
        dispatch_id=uuid4(),
        notified_at=func.now() if confirmed else null(),
    )

    async with AsyncSession(
        bind=await db_session.connection(),
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as session:
        session.add_all([entry, previous])
        await session.flush()
        generator = CertificateReminderGenerator()
        monkeypatch.setattr(CertificateWorkbookService, "ensure_seeded", AsyncMock())
        due = await generator.find_due(session)
        assert any(entry.id in item.entry_ids for item in due) == bool(expected_sends)
        initial_count = sum(len(item.entry_ids) for item in due)

        app = FastAPI()
        app.include_router(certificate_router)
        app.dependency_overrides[get_db] = lambda: session
        app.dependency_overrides[get_current_user] = lambda: User(id=uuid4())
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            before = await client.get("/reminder-settings")
            assert before.status_code == 200
            assert before.json()["data"]["pending_count"] == initial_count
            await generator.execute_one(session, batch)
            await generator.execute_one(session, batch)
            after = await client.get("/reminder-settings")
            assert after.status_code == 200
            assert after.json()["data"]["pending_count"] == (
                initial_count - expected_sends
            )
        assert send.await_count == expected_sends
        receipts = (
            await session.scalars(select(notice).where(notice.entry_id == entry.id))
        ).all()
        assert len(receipts) == 1 + expected_sends
        await session.refresh(previous)
        assert previous.cancelled_at is None
        assert (previous.notified_at is not None) is confirmed
        if expected_sends:
            current = next(receipt for receipt in receipts if receipt.id != previous.id)
            assert current.expiry_date == expires_on.strftime("%Y.%m.%d")
            assert current.notified_at is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("change_day", [False, True])
async def test_certificate_reminder_revalidates_expiry_after_claim(
    change_day: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    expires_on = date.today() + timedelta(days=10)
    original = _entry(expiry_date=expires_on.isoformat())
    current_expiry = expires_on + timedelta(days=int(change_day))
    current = _entry(id=original.id, expiry_date=current_expiry.strftime("%Y/%m/%d"))
    service, repo = _reminder_service(setting=_reminder_setting(), entries=[original])
    send = _patch_certificate_send_chain(
        monkeypatch, credentials=("mock-app", "mock-secret"), resolved=("qa", "user_id")
    )
    batch = (await service.find_due_reminder_batch())[0]
    repo.list_entries.side_effect = [[original], [current]]

    await service.send_due_reminder_batch(batch)

    claim, = repo.create_reminder_notifications.await_args.args[0]
    assert claim.expiry_date == expires_on.strftime("%Y.%m.%d")
    assert (claim.cancelled_at is not None) is change_day
    assert send.await_count == int(not change_day)


@pytest.mark.asyncio
async def test_certificate_reminder_never_replays_after_receipt_commit_fails(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _entry(expiry_date=(date.today() + timedelta(days=10)).isoformat())
    setting = _reminder_setting()
    setting.recipient_open_id = f"synthetic-{uuid4()}"
    monkeypatch.setattr(
        certificate.RegistrationCertificateRepository,
        "get_reminder_setting",
        AsyncMock(return_value=setting),
    )
    sent = _patch_certificate_send_chain(
        monkeypatch, credentials=("mock-app", "mock-secret"), resolved=("qa", "user_id")
    )
    async with mirror_session_factory() as session:
        session.add(entry)
        await session.commit()

    batch = certificate.CertificateReminderBatch(
        setting.recipient_open_id, setting.reminder_days, (entry.id,)
    )
    generator = CertificateReminderGenerator()
    notice = RegistrationCertificateReminderNotification
    try:
        async with mirror_session_factory() as session:
            commit = session.commit

            async def fail_receipt_commit() -> None:
                if sent.await_count:
                    raise RuntimeError("receipt commit interrupted")
                await commit()

            monkeypatch.setattr(session, "commit", fail_receipt_commit)
            with pytest.raises(RuntimeError, match="receipt commit interrupted"):
                await generator.execute_one(session, batch)

        async with mirror_session_factory() as session:
            await generator.execute_one(session, batch)
            sent.assert_awaited_once()
            records = await session.scalars(
                select(notice).where(notice.entry_id == entry.id)
            )
            attempt = records.one()
            assert attempt.notified_at is None
            assert attempt.message_id is None
            assert str(attempt.dispatch_id) == sent.await_args.kwargs["request_uuid"]
    finally:
        async with mirror_session_factory() as session:
            await session.execute(delete(notice).where(notice.entry_id == entry.id))
            await session.execute(
                delete(RegistrationCertificateEntry).where(
                    RegistrationCertificateEntry.id == entry.id
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_certificate_archive_between_claim_and_send_cancels_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _entry(expiry_date=date.today().isoformat())
    service, repo = _reminder_service(setting=_reminder_setting(), entries=[entry])
    sent = _patch_certificate_send_chain(
        monkeypatch, credentials=("mock-app", "mock-secret"), resolved=("qa", "user_id")
    )
    batch = (await service.find_due_reminder_batch())[0]
    repo.list_entries.side_effect = [[entry], []]

    await service.send_due_reminder_batch(batch)

    sent.assert_not_awaited()
    claim, = repo.create_reminder_notifications.await_args.args[0]
    assert claim.cancelled_at is not None
    assert service.session.commit.await_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_certificate_reminder_send_skips_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _entry(expiry_date=date.today().isoformat())
    service, repo = _reminder_service(setting=_reminder_setting(), entries=[entry])
    sent = _patch_certificate_send_chain(
        monkeypatch, credentials=("", ""), resolved=None
    )
    batch = (await service.find_due_reminder_batch())[0]
    await service.send_due_reminder_batch(batch)
    sent.assert_not_awaited()
    claim, = repo.create_reminder_notifications.await_args.args[0]
    assert claim.cancelled_at is not None


@pytest.mark.asyncio
async def test_certificate_reminder_send_failure_does_not_mark_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = _entry(expiry_date=date.today().isoformat())
    service, repo = _reminder_service(setting=_reminder_setting(), entries=[entry])
    sent = _patch_certificate_send_chain(
        monkeypatch,
        credentials=("cli_app", "secret"),
        resolved=("zhangqizhi01", "user_id"),
    )
    sent.return_value = None
    batch = (await service.find_due_reminder_batch())[0]
    await service.send_due_reminder_batch(batch)
    claim, = repo.create_reminder_notifications.await_args.args[0]
    assert claim.message_id is None
    assert claim.cancelled_at is None


@pytest.mark.asyncio
async def test_certificate_reminder_test_notification_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, repo = _reminder_service(setting=None, entries=[_entry()])

    # 接收人不在 QA 名单 → 业务报错
    service._get_qa_reminder_recipient_by_open_id = AsyncMock(return_value=None)
    with pytest.raises(AppException, match="QA 联系人范围"):
        await service.send_test_notification(recipient_open_id="unknown")

    # 已保存的通知人调离 QA 名单后，仍允许测试验证（与真实发送行为一致）
    repo.get_reminder_setting.return_value = SimpleNamespace(
        is_enabled=True,
        reminder_days=60,
        recipient_open_id="ou_saved",
        recipient_name="张起智",
        recipient_department="AI创新部",
        header_template=None,
        footer_template=None,
    )
    service._get_qa_reminder_recipient_by_open_id = AsyncMock(return_value=None)
    _patch_certificate_send_chain(
        monkeypatch,
        credentials=("cli_app", "secret"),
        resolved=("zhangqizhi01", "user_id"),
    )
    result = await service.send_test_notification(recipient_open_id="ou_saved")
    assert result["sent"] is True
    assert result["recipient_name"] == "张起智"

    service._get_qa_reminder_recipient_by_open_id = AsyncMock(
        return_value=SimpleNamespace(
            open_id="qa", name="张起智", department="QA部", enterprise_email=None
        )
    )
    # 凭证缺失 → 发送失败并带原因，不写发送记录
    _patch_certificate_send_chain(monkeypatch, credentials=("", ""), resolved=None)
    result = await service.send_test_notification(recipient_open_id="qa")
    assert result["sent"] is False
    assert "未配置" in str(result["detail"])
    repo.create_reminder_notifications.assert_not_awaited()

    # 成功 → 不写发送记录（测试不影响幂等）
    _patch_certificate_send_chain(
        monkeypatch,
        credentials=("cli_app", "secret"),
        resolved=("zhangqizhi01", "user_id"),
    )
    send_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(certificate, "send_user_card", send_mock)
    result = await service.send_test_notification(
        recipient_open_id="qa",
        header_template="测试开头 {count}",
        footer_template="测试结尾",
    )
    assert result == {
        "sent": True,
        "recipient_name": "张起智",
        "detail": "测试消息已发送至 张起智",
    }
    content = send_mock.await_args.kwargs["content"]
    assert content.startswith("测试开头 1")
    assert "测试结尾" in content
    repo.create_reminder_notifications.assert_not_awaited()


@pytest.mark.asyncio
async def test_certificate_service_dashboard_crud_import_and_export_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    workbook_path = tmp_path / "certificates.xlsx"  # type: ignore[union-attr]
    workbook_path.write_bytes(_certificate_workbook())
    monkeypatch.setattr(
        certificate, "_get_certificate_workbook_path", lambda: workbook_path
    )

    entry = _entry()
    session = SimpleNamespace(
        commit=AsyncMock(), rollback=AsyncMock(), flush=AsyncMock()
    )
    repo = SimpleNamespace(
        serialize_write=AsyncMock(),
        has_stored_records=AsyncMock(return_value=True),
        list_entries=AsyncMock(return_value=[entry]),
        get_next_source_sequence=AsyncMock(return_value=8),
        create_entry=AsyncMock(return_value=entry),
        get_by_id=AsyncMock(return_value=entry),
        update_entry=AsyncMock(return_value=entry),
        soft_delete=AsyncMock(),
        replace_all_entries=AsyncMock(return_value=1),
    )
    service = CertificateWorkbookService(session)
    service.repository = repo

    overview = await service.get_overview()
    detail = await service.get_workbook_detail()
    sheet = await service.get_sheet_detail("international-registration")
    assert overview.total_records == 1
    assert len(detail.sheets) == len(certificate.CERTIFICATE_SHEET_CONFIG)
    assert sheet.rows[0].values["证照名称"] == "证书A"

    created = await service.create_entry(
        certificate.CertificateEntryCreate(
            sheet_key="international-registration",
            certificate_name="新增证书",
            validity_period="2026.01.01-2027.01.01",
        )
    )
    assert created.certificate_name == "证书A"
    updated = await service.update_entry(
        entry.id,
        certificate.CertificateEntryUpdate(
            certificate_name="更新证书", validity_period="2027.12.31"
        ),
    )
    assert updated.certificate_name == "证书A"
    await service.delete_entry(entry.id)
    repo.get_by_id.side_effect = [None, None]
    with pytest.raises(Exception, match="证书台账记录"):
        await service.update_entry(entry.id, certificate.CertificateEntryUpdate())
    with pytest.raises(Exception, match="证书台账记录"):
        await service.delete_entry(entry.id)

    upload = SimpleNamespace(filename="import.xlsx")
    monkeypatch.setattr(
        certificate,
        "read_upload_secure",
        AsyncMock(return_value=("import.xlsx", _certificate_workbook())),
    )
    imported = await service.import_workbook(upload)
    assert imported.replaced_record_count == 1
    repo.list_entries.return_value = [entry]
    exported_path, exported_name = await service.export_workbook()
    assert exported_path.exists()
    assert exported_name.endswith(".xlsx")

    monkeypatch.setattr(
        certificate, "_get_certificate_workbook_path", lambda: tmp_path / "missing.xlsx"
    )  # type: ignore[union-attr]
    with pytest.raises(Exception, match="药政证书台账文件"):
        await service.export_workbook()


@pytest.mark.asyncio
async def test_certificate_reminder_settings_and_recipient_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = SimpleNamespace(
        commit=AsyncMock(), rollback=AsyncMock(), flush=AsyncMock()
    )
    repo = SimpleNamespace(
        serialize_write=AsyncMock(),
        has_stored_records=AsyncMock(return_value=True),
        get_reminder_setting=AsyncMock(return_value=None),
        save_reminder_setting=AsyncMock(),
        list_entries=AsyncMock(return_value=[]),
        list_active_reminder_expiries=AsyncMock(return_value=[]),
    )
    service = CertificateWorkbookService(session)
    service.repository = repo

    from app.modules.quality import public_api

    contacts = AsyncMock(
        return_value=[
            {
                "open_id": "qa",
                "name": "QA",
                "department": "质量保证部",
                "enterprise_email": None,
            },
        ]
    )
    monkeypatch.setattr(public_api, "get_qa_reminder_recipients", contacts)
    options = await service.list_reminder_recipient_options()
    assert [item.open_id for item in options] == ["qa"]
    contacts.side_effect = RuntimeError("feishu down")
    assert await service.list_reminder_recipient_options() == []

    with pytest.raises(Exception, match="必须选择通知人"):
        await service.update_reminder_settings(
            certificate.CertificateReminderSettingUpdate(
                is_enabled=True, reminder_days=30
            )
        )
    with pytest.raises(Exception, match="QA 联系人范围"):
        await service.update_reminder_settings(
            certificate.CertificateReminderSettingUpdate(
                is_enabled=True, reminder_days=30, recipient_open_id="unknown"
            )
        )
    service._get_qa_reminder_recipient_by_open_id = AsyncMock(
        return_value=SimpleNamespace(
            open_id="qa", name="QA", department="QA部", enterprise_email=None
        )
    )
    saved = await service.update_reminder_settings(
        certificate.CertificateReminderSettingUpdate(
            is_enabled=False,
            reminder_days=30,
            recipient_open_id="qa",
            header_template="开头 {count}",
            footer_template="结尾",
        )
    )
    assert saved.is_enabled is False
    save_kwargs = repo.save_reminder_setting.await_args.kwargs
    assert save_kwargs["header_template"] == "开头 {count}"
    assert save_kwargs["footer_template"] == "结尾"
    repo.get_reminder_setting.return_value = SimpleNamespace(
        is_enabled=True,
        reminder_days=30,
        recipient_open_id="qa",
        recipient_name="QA",
        recipient_department="QA部",
        header_template="开头 {count}",
        footer_template="结尾",
    )
    settings = await service.get_reminder_settings()
    assert settings.pending_count == 0
    assert settings.header_template == "开头 {count}"
    assert settings.footer_template == "结尾"


@pytest.mark.asyncio
async def test_certificate_empty_db_and_missing_file_degrades_gracefully(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """空库 + 台账文件缺失：overview/reminder 正常返回空态，导入可建档并落盘。"""
    config_path = tmp_path / "2. 药政证书台账.xlsx"
    monkeypatch.setattr(
        certificate, "_get_certificate_workbook_path", lambda: config_path
    )  # type: ignore[union-attr]

    session = SimpleNamespace(
        commit=AsyncMock(), rollback=AsyncMock(), flush=AsyncMock()
    )
    repo = SimpleNamespace(
        serialize_write=AsyncMock(),
        has_stored_records=AsyncMock(return_value=False),
        list_entries=AsyncMock(return_value=[]),
        replace_all_entries=AsyncMock(return_value=0),
        get_reminder_setting=AsyncMock(return_value=None),
    )
    service = CertificateWorkbookService(session)
    service.repository = repo

    # 文件缺失 + 空库 → overview 全零、reminder 默认值，均不抛 404
    overview = await service.get_overview()
    assert overview.total_records == 0
    assert overview.updated_at is None
    assert overview.sheet_count == len(certificate.CERTIFICATE_SHEET_CONFIG)
    reminder = await service.get_reminder_settings()
    assert reminder.is_enabled is False
    assert reminder.reminder_days == 90

    # 导入建档：无源文件也可导入，且上传内容落盘到配置路径
    upload = SimpleNamespace(filename="import.xlsx")
    monkeypatch.setattr(
        certificate,
        "read_upload_secure",
        AsyncMock(return_value=("import.xlsx", _certificate_workbook())),
    )
    imported = await service.import_workbook(upload)
    assert imported.imported_record_count > 0
    assert config_path.exists()
    assert config_path.stat().st_size > 0
    assert config_path.read_bytes()[:2] == b'PK'  # 合法 xlsx（zip）文件头
