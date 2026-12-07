"""Energy-owned bot configuration and durable, bounded message delivery."""

import hashlib
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.secrets import decrypt_secret, encrypt_secret
from app.modules.energy.ledger_models import (
    EnergyBotConfig,
    EnergyLedgerRevision,
    EnergyNotificationRun,
)
from app.modules.energy.ledger_schemas import BotDefinition, BotResponse, BotWrite
from app.platform.identity.public_api import notification_recipient_for_user
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.im import send_feishu_message

RETRYABLE_FEISHU_CODES = {99991400, 99991401, 99991663}
FEISHU_SEND_ERRORS = {
    230006: "飞书应用尚未启用机器人能力",
    230013: "收件人不在飞书机器人的可用范围内",
    230027: "飞书应用缺少发送消息所需权限",
    230034: "飞书收件人标识无效，请检查人员绑定",
    230035: "飞书应用缺少发送消息所需权限",
    230099: "飞书拒绝卡片内容，请核对卡片格式",
    99991672: "飞书应用缺少发送消息所需权限",
}


def _feishu_error_code(response: httpx.Response) -> int | None:
    try:
        body = response.json()
    except ValueError:
        return None
    code = body.get("code") if isinstance(body, dict) else None
    return code if type(code) is int else None


def _send_rejection(code: int | None, status: int | None = None) -> str:
    if code:
        return f"{FEISHU_SEND_ERRORS.get(code, '飞书拒绝发送请求')}（错误码：{code}）"
    return f"飞书拒绝发送请求（HTTP {status}）" if status else "飞书未接受消息"


async def bot_config(db: AsyncSession) -> EnergyBotConfig | None:
    result = await db.scalars(
        select(EnergyBotConfig).where(EnergyBotConfig.name == "default")
    )
    return result.one_or_none()


async def read_bot(db: AsyncSession) -> BotResponse:
    config = await bot_config(db)
    version = (
        await db.scalar(
            select(EnergyLedgerRevision.version)
            .where(
                EnergyLedgerRevision.entity_kind == "bot",
                EnergyLedgerRevision.entity_id == config.id,
            )
            .order_by(EnergyLedgerRevision.version.desc())
            .limit(1)
        )
        if config
        else None
    )
    return BotResponse(
        definition=BotDefinition.model_validate(config.definition)
        if config
        else BotDefinition(),
        secret_configured=bool(config and config.encrypted_secret),
        version=version or 0,
    )


async def save_bot(
    db: AsyncSession, payload: BotWrite, actor_id: UUID | None
) -> BotResponse:
    config = await bot_config(db) or EnergyBotConfig(
        id=uuid4(), name="default", created_by=actor_id
    )
    current = await read_bot(db)
    if current.version != payload.version:
        raise AppException(409, "机器人配置已被修改，请刷新页面后重新编辑并保存")
    if (
        current.definition.app_id
        and current.definition.app_id != payload.definition.app_id
        and not payload.app_secret
    ):
        raise AppException(422, "变更应用时必须填写新应用的密钥")
    if payload.app_secret:
        config.encrypted_secret = encrypt_secret(payload.app_secret)
    if payload.definition.enabled and not config.encrypted_secret:
        raise AppException(422, "请先配置机器人应用密钥")
    config.definition = payload.definition.model_dump(mode="json")
    config.updated_by = actor_id
    db.add(config)
    db.add(
        EnergyLedgerRevision(
            id=uuid4(),
            entity_kind="bot",
            entity_id=config.id,
            version=current.version + 1,
            payload={
                "definition": payload.definition.model_dump(mode="json"),
                "secret_configured": bool(config.encrypted_secret),
            },
            reason="更新机器人配置",
            created_by=actor_id,
            updated_by=actor_id,
        )
    )
    await db.flush()
    return await read_bot(db)


async def enqueue_reading_notification(
    db: AsyncSession,
    actor_id: UUID | None,
    dataset: str,
    reading_date: str,
    versions: str,
    count: int,
) -> None:
    config = await bot_config(db)
    if (
        actor_id is None
        or config is None
        or not BotDefinition.model_validate(config.definition).enabled
    ):
        return
    key = (
        "direct:"
        + hashlib.sha256(
            f"{dataset}:{reading_date}:{actor_id}:{versions}".encode()
        ).hexdigest()
    )
    if await db.scalar(
        select(EnergyNotificationRun.id).where(
            EnergyNotificationRun.delivery_key == key
        )
    ):
        return
    db.add(
        EnergyNotificationRun(
            id=uuid4(),
            task_id=uuid5(NAMESPACE_URL, key),
            delivery_key=key,
            definition={
                "target": str(actor_id),
                "dataset": dataset,
                "reading_date": reading_date,
                "count": count,
            },
            attempts=0,
            status="pending",
        )
    )
    await db.flush()


def _token_loader(
    config: EnergyBotConfig, bot: BotDefinition
) -> Callable[[], Awaitable[str]]:
    token: str | None = None

    async def get_token() -> str:
        nonlocal token
        if token is None:
            token = await FeishuAuth.get_tenant_access_token(
                bot.app_id, decrypt_secret(config.encrypted_secret or "")
            )
        return token

    return get_token


async def deliver_notification_receipts(db: AsyncSession, now: datetime) -> bool:
    from app.modules.energy.entry_cards import deliver_entry_card_receipts

    config = await bot_config(db)
    if config is None:
        return False
    bot = BotDefinition.model_validate(config.definition)
    if not bot.enabled:
        return False
    return await deliver_entry_card_receipts(db, bot, _token_loader(config, bot), now)


async def deliver_notifications(db: AsyncSession, now: datetime) -> bool:
    from app.modules.energy.entry_card_schedule import ENTRY_CARD_KIND
    from app.modules.energy.entry_cards import prepare_entry_card

    config = await bot_config(db)
    if config is None:
        return False
    definition = BotDefinition.model_validate(config.definition)
    if not definition.enabled:
        return False
    get_token = _token_loader(config, definition)
    batch_size = 30
    rows = (
        await db.scalars(
            select(EnergyNotificationRun)
            .where(
                EnergyNotificationRun.is_deleted.is_(False),
                EnergyNotificationRun.status.in_(["pending", "retry", "sending"]),
                EnergyNotificationRun.attempts < 3,
                (
                    EnergyNotificationRun.next_attempt_at.is_(None)
                    | (EnergyNotificationRun.next_attempt_at <= now)
                ),
            )
            .order_by(
                EnergyNotificationRun.created_at,
                EnergyNotificationRun.task_id,
                EnergyNotificationRun.definition["part_number"].as_integer(),
            )
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for run in rows:
        if not run.definition.get("dataset") or not run.definition.get("reading_date"):
            run.status, run.error = "skipped", "旧责任分组消息已停用"
            continue
        is_entry_card = run.definition.get("kind") == ENTRY_CARD_KIND
        recipient: tuple[str, str] | None
        if is_entry_card:
            try:
                prepared = await prepare_entry_card(db, run, definition)
                if prepared is None:
                    continue
                receive_id, content = prepared
                recipient = (receive_id, "user_id")
            except AppException as exc:
                run.status, run.error, run.next_attempt_at = "failed", exc.message, None
                continue
        else:
            target = str(run.definition["target"])
            recipient = await notification_recipient_for_user(db, UUID(target))
            if recipient is None:
                run.status, run.error = (
                    "failed",
                    "提交人缺少可用于当前应用的企业身份，请联系管理员完善人员映射",
                )
                continue
            content = _submission_notice(run, definition)
        run.attempts += 1
        run.status = "sending"
        run.next_attempt_at = now + timedelta(minutes=5)
        await db.flush()
        authenticating = True
        try:
            auth_token = await get_token()
            authenticating = False
            result = await send_feishu_message(
                receive_id=recipient[0],
                receive_id_type=recipient[1],
                tenant_access_token=auth_token,
                msg_type="interactive",
                content=content,
                uuid=str(uuid5(NAMESPACE_URL, run.delivery_key)),
            )
            message_id = result.message_id
            if result.ok and (message_id or not is_entry_card):
                run.status, run.message_id, run.error = "sent", message_id, None
                run.definition = {
                    **run.definition,
                    "sent_at": datetime.now(UTC).isoformat(),
                }
            elif result.ok:
                run.status, run.error = "failed", "飞书未返回填报卡片的消息标识"
            else:
                code = result.code if type(result.code) is int else None
                run.error = _send_rejection(code)
                run.status = (
                    "retry"
                    if run.attempts < 3 and code in RETRYABLE_FEISHU_CODES
                    else "failed"
                )
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            code = _feishu_error_code(exc.response)
            run.error = (
                f"飞书应用鉴权失败（HTTP {status}），请检查应用配置"
                if authenticating
                else _send_rejection(code, status)
            )
            transient = status == 429 or status >= 500 or code in RETRYABLE_FEISHU_CODES
            run.status = "retry" if run.attempts < 3 and transient else "failed"
        except httpx.TransportError:
            run.error = "无法连接飞书，请检查网络连接后重试"
            run.status = "retry" if run.attempts < 3 else "failed"
        except (httpx.HTTPError, RuntimeError, ValueError, AppException):
            run.error = (
                "飞书应用鉴权失败，请检查应用配置"
                if authenticating
                else "飞书消息发送结果异常，请核对发送状态"
            )
            run.status = "failed"
        run.next_attempt_at = (
            now + timedelta(minutes=2**run.attempts) if run.status == "retry" else None
        )
        await db.flush()

    return len(rows) == batch_size


def _submission_notice(run: EnergyNotificationRun, definition: BotDefinition) -> str:
    from app.modules.energy.entry_cards import energy_report_link, render_energy_card

    dataset = str(run.definition["dataset"])
    reading_date = str(run.definition["reading_date"])
    return render_energy_card(
        title="能源原始数据已更新",
        description=(
            f"{dataset}\n"
            f"数据日期：{reading_date}\n"
            f"本次提交：{run.definition['count']} 项"
        ),
        link=energy_report_link(
            definition, dataset, date.fromisoformat(reading_date), open_entry=True
        ),
    )
