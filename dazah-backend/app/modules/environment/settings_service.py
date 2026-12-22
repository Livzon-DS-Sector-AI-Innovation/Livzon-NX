"""环保模块飞书凭证、监测平台连接和站点责任人。密钥只以密文保存。"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.llm.encryption import decrypt_api_key, encrypt_api_key, mask_api_key
from app.modules.environment.models import (
    EnvironmentFeishuSettings,
    MonitoringRecipient,
    MonitoringStation,
)
from app.platform.identity.models import User
from app.platform.integrations.feishu.auth import FeishuAuth

PUBLIC_TEST_FAILURE = "飞书应用连接失败"


def should_replace_secret(incoming: str, current_plain: str) -> bool:
    text = incoming.strip()
    if not text:
        return False
    if current_plain and text == mask_api_key(current_plain):
        return False
    return True


def public_test_failure_message(exc: Exception) -> str:
    """Never echo upstream text; it can contain the secret that was just sent."""
    del exc
    return PUBLIC_TEST_FAILURE


def require_sendable_recipient(
    *, user_id: UUID | None = None, open_id: str, name: str
) -> None:
    del user_id
    if not open_id.strip() or not name.strip():
        raise AppException(status_code=422, message="责任人必须来自飞书通讯录")


async def read_settings(session: AsyncSession) -> dict[str, object]:
    model = await _settings_row(session)
    secret = _plain_secret(model)
    recipients = (
        (
            await session.execute(
                select(MonitoringRecipient).where(
                    MonitoringRecipient.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    password = _plain_monitor_password(model)
    stations = (
        (
            await session.execute(
                select(MonitoringStation).where(MonitoringStation.is_deleted.is_(False))
            )
        )
        .scalars()
        .all()
    )
    return {
        "monitoring_base_url": model.monitoring_base_url if model else "",
        "monitoring_login": model.monitoring_login if model else "",
        "monitoring_password_masked": mask_api_key(password) if password else "",
        "app_id": model.app_id if model else "",
        "app_secret_masked": mask_api_key(secret) if secret else "",
        "last_tested_at": model.last_tested_at.isoformat()
        if model and model.last_tested_at
        else None,
        "last_test_status": model.last_test_status if model else "",
        "last_test_error": model.last_test_error if model else "",
        "anomaly_ratio": float(model.anomaly_ratio) if model else 1.5,
        "trend_points": model.trend_points if model else 3,
        "stations": [{"mn": item.mn, "name": item.name} for item in stations],
        "recipients": [
            {
                "station_mn": item.station_mn,
                "user_id": str(item.user_id),
                "feishu_open_id": item.feishu_open_id,
                "display_name": item.display_name,
            }
            for item in recipients
        ],
    }


def select_feishu_app(
    environment: tuple[str, str] | None,
    shared: tuple[str, str] | None,
) -> tuple[str, str] | None:
    """环保设置里保存了完整应用时用它，否则用安全模块的共用凭证。"""
    if environment and environment[0].strip() and environment[1].strip():
        return environment[0].strip(), environment[1]
    return shared


async def feishu_app_credentials(session: AsyncSession) -> tuple[str, str] | None:
    from app.modules.safety.public_api import shared_feishu_credentials

    model = await _settings_row(session)
    secret = _plain_secret(model)
    own = (model.app_id, secret) if model is not None else None
    selected = select_feishu_app(own, None)
    if selected is not None:
        return selected
    return await shared_feishu_credentials(session)


async def monitoring_connection(session: AsyncSession) -> tuple[str, str, str] | None:
    """平台地址、账号和 MD5 口令。未在设置页保存时返回空，由调用方使用环境变量。"""
    model = await _settings_row(session)
    password = _plain_monitor_password(model)
    if (
        model is None
        or not model.monitoring_base_url.strip()
        or not model.monitoring_login.strip()
        or not password
    ):
        return None
    return model.monitoring_base_url.strip(), model.monitoring_login.strip(), password


async def save_settings(
    session: AsyncSession,
    *,
    app_id: str,
    app_secret: str,
    monitoring_base_url: str,
    monitoring_login: str,
    monitoring_password: str,
    anomaly_ratio: float,
    trend_points: int,
    recipients: list[dict[str, str]],
) -> dict[str, object]:
    if anomaly_ratio <= 1 or trend_points < 2:
        raise AppException(
            status_code=422, message="异常倍数须大于 1，连续点数至少为 2"
        )
    model = await _settings_row(session)
    if model is None:
        model = EnvironmentFeishuSettings(app_id=app_id.strip())
        session.add(model)
    model.app_id = app_id.strip()
    model.monitoring_base_url = monitoring_base_url.strip()
    model.monitoring_login = monitoring_login.strip()
    model.anomaly_ratio = anomaly_ratio
    model.trend_points = trend_points
    current = _plain_secret(model)
    if should_replace_secret(app_secret, current):
        model.app_secret = encrypt_api_key(app_secret.strip())
    current_password = _plain_monitor_password(model)
    replacement = _replacement_password(monitoring_password, current_password)
    if replacement:
        model.monitoring_password_md5 = encrypt_api_key(replacement)
    await _replace_recipients(session, recipients)
    await session.commit()
    return await read_settings(session)


async def test_settings(session: AsyncSession) -> dict[str, object]:
    model = await _settings_row(session)
    secret = _plain_secret(model)
    if model is None or not model.app_id or not secret:
        raise AppException(status_code=422, message="请先保存飞书应用信息")
    checked = datetime.now(UTC)
    try:
        await FeishuAuth.get_tenant_access_token(model.app_id, secret)
    except Exception as exc:
        model.last_tested_at = checked
        model.last_test_status = "failed"
        model.last_test_error = public_test_failure_message(exc)
        await session.commit()
        return {"success": False, "message": model.last_test_error}
    model.last_tested_at = checked
    model.last_test_status = "success"
    model.last_test_error = ""
    await session.commit()
    return {"success": True, "message": "飞书应用连接成功"}


async def search_users(session: AsyncSession, keyword: str) -> list[dict[str, str]]:
    """和安全通知选人同一批：系统里已绑定飞书的在职员工，按姓名搜索。"""
    stmt = (
        select(User.name, User.department, User.feishu_open_id)
        .where(User.is_deleted.is_(False))
        .where(User.status == "active")
        .where(User.feishu_open_id.is_not(None))
        .where(User.feishu_open_id != "")
        .order_by(User.name.asc())
        .limit(5000)
    )
    needle = keyword.strip()
    if needle:
        stmt = stmt.where(User.name.ilike(f"%{needle}%"))
    rows = (await session.execute(stmt)).all()
    listed: list[dict[str, str]] = []
    for row in rows:
        open_id = str(row.feishu_open_id or "").strip()
        name = str(row.name or "").strip()
        if not open_id or not name:
            continue
        department = str(row.department or "").strip()
        display = f"{name}（{department}）" if department else name
        listed.append({"feishu_open_id": open_id, "display_name": display})
    return listed


async def _bound_system_users(
    session: AsyncSession, keyword: str
) -> list[dict[str, str]]:
    stmt = (
        select(User.name, User.feishu_open_id)
        .where(User.is_deleted.is_(False))
        .where(User.status == "active")
        .where(User.feishu_open_id.is_not(None))
        .where(User.feishu_open_id != "")
        .order_by(User.name.asc())
        .limit(5000)
    )
    needle = keyword.strip()
    if needle:
        stmt = stmt.where(User.name.ilike(f"%{needle}%"))
    rows = (await session.execute(stmt)).all()
    people = []
    for name, open_id in rows:
        shown = str(name or "").strip()
        identity = str(open_id or "").strip()
        if shown and identity:
            people.append({"feishu_open_id": identity, "display_name": shown})
    return people


def _filter_directory(
    people: list[dict[str, str]], keyword: str
) -> list[dict[str, str]]:
    needle = keyword.strip()
    listed = []
    for person in people:
        open_id = str(
            person.get("open_id") or person.get("feishu_open_id") or ""
        ).strip()
        name = str(person.get("name") or person.get("display_name") or "").strip()
        if not open_id or not name:
            continue
        if needle and needle not in name:
            continue
        listed.append({"feishu_open_id": open_id, "display_name": name})
    return listed


def _merge_people(*groups: list[dict[str, str]]) -> list[dict[str, str]]:
    merged: dict[str, str] = {}
    for group in groups:
        for person in group:
            merged.setdefault(person["feishu_open_id"], person["display_name"])
    return [
        {"feishu_open_id": open_id, "display_name": name}
        for open_id, name in sorted(merged.items(), key=lambda item: item[1])
    ]


async def _replace_recipients(
    session: AsyncSession, recipients: list[dict[str, str]]
) -> None:
    existing = (
        (
            await session.execute(
                select(MonitoringRecipient).where(
                    MonitoringRecipient.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    for item in existing:
        item.is_deleted = True
    for raw in recipients:
        open_id = raw.get("feishu_open_id", "").strip()
        name = raw.get("display_name", "").strip()
        require_sendable_recipient(open_id=open_id, name=name)
        user = (
            (
                await session.execute(
                    select(User).where(
                        User.feishu_open_id == open_id,
                        User.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .first()
        )
        session.add(
            MonitoringRecipient(
                station_mn=raw.get("station_mn", "").strip(),
                user_id=user.id if user else None,
                feishu_open_id=open_id,
                display_name=name,
            )
        )


async def _cache_directory(session: AsyncSession, people: list[dict[str, str]]) -> None:
    from sqlalchemy import text

    await session.execute(text("DELETE FROM environment.feishu_directory"))
    for person in people:
        open_id = str(
            person.get("open_id") or person.get("feishu_open_id") or ""
        ).strip()
        name = str(person.get("name") or person.get("display_name") or "").strip()
        if not open_id or not name:
            continue
        await session.execute(
            text(
                "INSERT INTO environment.feishu_directory "
                "(feishu_open_id, display_name) "
                "VALUES (:open_id, :name)"
            ),
            {"open_id": open_id, "name": name},
        )
    await session.commit()


async def _cached_directory(session: AsyncSession) -> list[dict[str, str]]:
    from sqlalchemy import text

    rows = (
        await session.execute(
            text(
                "SELECT feishu_open_id, display_name "
                "FROM environment.feishu_directory ORDER BY display_name"
            )
        )
    ).all()
    return [{"open_id": row[0], "name": row[1]} for row in rows]


async def _settings_row(session: AsyncSession) -> EnvironmentFeishuSettings | None:
    return (
        (
            await session.execute(
                select(EnvironmentFeishuSettings).where(
                    EnvironmentFeishuSettings.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .first()
    )


def _replacement_password(incoming: str, current_md5: str) -> str | None:
    text = incoming.strip()
    if not text or (current_md5 and text == mask_api_key(current_md5)):
        return None
    if re.fullmatch(r"[0-9a-fA-F]{32}", text):
        return text.lower()
    return hashlib.md5(text.encode()).hexdigest()


def _plain_monitor_password(model: EnvironmentFeishuSettings | None) -> str:
    if model is None or not model.monitoring_password_md5:
        return ""
    try:
        return decrypt_api_key(model.monitoring_password_md5)
    except Exception:
        return ""


def _plain_secret(model: EnvironmentFeishuSettings | None) -> str:
    if model is None or not model.app_secret:
        return ""
    try:
        return decrypt_api_key(model.app_secret)
    except Exception:
        return ""


def _uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None
