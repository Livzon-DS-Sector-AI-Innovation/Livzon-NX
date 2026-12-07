"""证件到期提醒测试：生成器护栏 / 到期计算 / 推送去重。

原作业票气体复检催办已随作业票引擎迁移妙搭而下线，本文件只覆盖
特种作业证件到期提醒（同一证件同一节点只推一次）。

APP_ENV 护栏按隐患到期提醒的测试模式 stub 掉 get_settings；
飞书发送 mock 掉，断言调用参数与去重记录落库。
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.models import (
    SafetyFeishuAppSettings,
    SpecialWorkCertificate,
    SpecialWorkCertificateReminderLog,
)
from app.modules.safety.scheduled import SafetyCertificateExpiryReminderGenerator
from app.modules.safety.service import work_permit_reminders as reminders

_MARK = "CEXP测试"


class NotifyRecorder:
    def __init__(self) -> None:
        self.card_calls: list[tuple] = []

    async def send_user_card(
        self, open_id, title, content, elements=None, id_type="open_id"
    ) -> bool:
        self.card_calls.append(("user", open_id, title))
        return True

    async def send_group_card(
        self, chat_id, title, content, elements=None, header_template="orange"
    ) -> str | None:
        self.card_calls.append(("group", chat_id, title))
        return "om_xxx"


async def _cleanup(db: AsyncSession) -> None:
    cert_ids = list(
        await db.scalars(
            select(SpecialWorkCertificate.id).where(
                SpecialWorkCertificate.remark.like(f"{_MARK}%")
            )
        )
    )
    if cert_ids:
        await db.execute(
            delete(SpecialWorkCertificateReminderLog).where(
                SpecialWorkCertificateReminderLog.certificate_id.in_(cert_ids)
            )
        )
        await db.execute(
            delete(SpecialWorkCertificate).where(
                SpecialWorkCertificate.id.in_(cert_ids)
            )
        )
    await db.execute(
        delete(SafetyFeishuAppSettings).where(
            SafetyFeishuAppSettings.app_id.like(f"{_MARK}%")
        )
    )
    await db.commit()


async def _enabled_settings(db: AsyncSession) -> SafetyFeishuAppSettings:
    row = SafetyFeishuAppSettings(
        app_id=f"{_MARK}app{uuid4().hex[:6]}",
        app_secret="secret",
        is_enabled=True,
        cert_expiry_notify_enabled=True,
        cert_expiry_notify_milestones=[30, 15, 7],
        cert_expiry_notify_chat_ids=["oc_test"],
        cert_expiry_notify_user_ids=[],
    )
    db.add(row)
    await db.flush()
    return row


async def test_certificate_expiry_notifications_dedupe(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _cleanup(db_session)
    await _enabled_settings(db_session)
    recorder = NotifyRecorder()
    monkeypatch.setattr(
        "app.modules.safety.feishu.notification.send_group_card",
        recorder.send_group_card,
    )
    monkeypatch.setattr(
        "app.modules.safety.feishu.notification.send_user_card",
        recorder.send_user_card,
    )

    cert = SpecialWorkCertificate(
        person_name=f"{_MARK}赵六{uuid4().hex[:4]}",
        certificate_category="electrician",
        certificate_no=f"EXP{uuid4().hex[:8]}",
        expiry_date=date.today() + timedelta(days=7),
        status="expiring",
        remark=f"{_MARK}{uuid4().hex[:8]}",
    )
    db_session.add(cert)
    await db_session.flush()

    sent, errors = await reminders.send_certificate_expiry_notifications(db_session)
    assert sent == 1, errors
    assert recorder.card_calls, "到期证件应推送飞书提醒"
    assert any(kind == "group" for kind, _, _ in recorder.card_calls)

    # 同一证件同一节点只推一次（DB 日志去重，不依赖 Redis）
    recorder.card_calls.clear()
    sent_again, _ = await reminders.send_certificate_expiry_notifications(db_session)
    assert sent_again == 0
    assert recorder.card_calls == []

    # 生成器护栏：非生产环境跳过
    class _FakeSettings:
        APP_ENV = "development"

    import app.core.config as config_module

    monkeypatch.setattr(config_module, "get_settings", lambda: _FakeSettings())
    generator = SafetyCertificateExpiryReminderGenerator()
    assert await generator.find_due(db_session) == []
    await _cleanup(db_session)


async def test_certificate_generator_production_path(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """生产环境 + 开关启用时生成器返回待办并委托推送；关闭则跳过。"""

    class _ProdSettings:
        APP_ENV = "production"

    import app.core.config as config_module

    monkeypatch.setattr(config_module, "get_settings", lambda: _ProdSettings())

    settings = await _enabled_settings(db_session)
    generator = SafetyCertificateExpiryReminderGenerator()
    try:
        assert await generator.find_due(db_session) == [True]

        settings.cert_expiry_notify_enabled = False
        await db_session.flush()
        assert await generator.find_due(db_session) == []

        settings.cert_expiry_notify_enabled = True
        await db_session.flush()

        async def _fake_send(session: AsyncSession) -> tuple[int, list[str]]:
            return (1, ["boom"])

        monkeypatch.setattr(
            reminders, "send_certificate_expiry_notifications", _fake_send
        )
        # execute_one 只记日志不抛错
        await generator.execute_one(db_session, True)
    finally:
        await _cleanup(db_session)
