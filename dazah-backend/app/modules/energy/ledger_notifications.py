"""Energy-owned bot configuration and durable, bounded message delivery."""

import hashlib
import logging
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

logger = logging.getLogger(__name__)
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
    from app.modules.energy.entry_card_schedule import ENTRY_CARD_KIND, SHANGHAI
    from app.modules.energy.entry_cards import prepare_entry_card

    config = await bot_config(db)
    if config is None:
        return False
    definition = BotDefinition.model_validate(config.definition)
    if not definition.enabled:
        return False
    get_token = _token_loader(config, definition)
    batch_size = 30
    candidates = (
        await db.scalars(
            select(EnergyNotificationRun.id)
            .where(
                EnergyNotificationRun.is_deleted.is_(False),
                EnergyNotificationRun.status.in_(["pending", "retry", "sending"]),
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
        )
    ).all()
    for record_id in candidates:
        run = await db.scalar(
            select(EnergyNotificationRun)
            .where(
                EnergyNotificationRun.id == record_id,
                EnergyNotificationRun.is_deleted.is_(False),
            )
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if (
            not run
            or run.status not in {"pending", "retry", "sending"}
            or (run.next_attempt_at and run.next_attempt_at > now)
        ):
            await db.commit()
            continue
        if run.status == "sending" or run.message_id:
            logger.warning("能源消息发送中断 run_id=%s", run.id)
            run.status, run.error, run.next_attempt_at = (
                "unknown",
                "发送中断，请先与收件人核实",
                None,
            )
            await db.commit()
            continue
        if run.attempts >= 3:
            run.status = "failed"
            await db.commit()
            continue
        if (
            run.definition.get("dispatch") == "daily"
            and not run.definition.get("reviewed")
            and str(run.definition.get("scheduled_day") or "9999")
            < now.astimezone(SHANGHAI).date().isoformat()
        ):
            run.status, run.error, run.next_attempt_at = (
                "missed",
                "计划已跨天，请核实是否补发",
                None,
            )
            await db.commit()
            continue
        if not run.definition.get("dataset") or not run.definition.get("reading_date"):
            run.status, run.error = "skipped", "旧责任分组消息已停用"
            await db.commit()
            continue
        is_entry_card = run.definition.get("kind") == ENTRY_CARD_KIND
        recipient: tuple[str, str] | None
        if is_entry_card:
            try:
                prepared = await prepare_entry_card(db, run, definition)
                if prepared is None:
                    await db.commit()
                    continue
                receive_id, content = prepared
                recipient = (receive_id, "user_id")
            except AppException as exc:
                run.status, run.error, run.next_attempt_at = "failed", exc.message, None
                await db.commit()
                continue
        else:
            target = str(run.definition["target"])
            recipient = await notification_recipient_for_user(db, UUID(target))
            if recipient is None:
                run.status, run.error = (
                    "failed",
                    "提交人缺少可用于当前应用的企业身份，请联系管理员完善人员映射",
                )
                await db.commit()
                continue
            content = _submission_notice(run, definition)
        run.attempts += 1
        run.status = "sending"
        run.next_attempt_at = max(now, datetime.now(UTC)) + timedelta(minutes=5)
        lease = run.next_attempt_at
        await db.commit()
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
            error: str | None
            message_id = result.message_id
            status, error = "unknown", "飞书未返回有效消息标识，请核实是否送达"
            if result.ok and message_id:
                status, error = "sent", None
            elif not result.ok and type(result.code) is int and result.code:
                status = "retry" if result.code in RETRYABLE_FEISHU_CODES else "failed"
                error = _send_rejection(result.code)
        except httpx.HTTPStatusError as exc:
            http_status = exc.response.status_code
            code = _feishu_error_code(exc.response)
            if not authenticating and (http_status >= 500 or http_status == 408):
                status, error = (
                    "unknown",
                    f"飞书响应异常（HTTP {http_status}），请核实是否送达",
                )
            else:
                status = (
                    "retry"
                    if http_status == 429
                    or http_status >= 500
                    or code in RETRYABLE_FEISHU_CODES
                    else "failed"
                )
                error = (
                    "飞书应用鉴权失败"
                    if authenticating
                    else _send_rejection(code, http_status)
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            status, error = "retry", "飞书连接未建立"
        except (
            httpx.HTTPError,
            RuntimeError,
            ValueError,
            AppException,
            AttributeError,
        ):
            if authenticating:
                status, error = "retry", "飞书应用鉴权失败，请检查应用配置"
            else:
                status, error = "unknown", "发送响应异常，请与收件人核实"
        # A callback or operator may have resolved the attempt during the HTTP call.
        await db.refresh(run, with_for_update=True)
        if run.status != "sending" or run.next_attempt_at != lease or run.is_deleted:
            await db.commit()
            continue
        run.status = "failed" if status == "retry" and run.attempts >= 3 else status
        run.error = error
        if run.status in {"failed", "unknown"}:
            logger.warning(
                "能源消息需处理 run_id=%s status=%s attempts=%d",
                run.id,
                run.status,
                run.attempts,
            )
        if status == "sent":
            run.message_id = message_id
            run.definition = {
                **run.definition,
                "sent_at": datetime.now(UTC).isoformat(),
            }
        run.next_attempt_at = (
            max(now, datetime.now(UTC)) + timedelta(minutes=2**run.attempts)
            if run.status == "retry"
            else None
        )
        await db.commit()

    return len(candidates) == batch_size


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
