"""Private Web preferences and one-turn, user-selected references."""

import re
import unicodedata
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import ENCRYPTED_SECRET_PREFIX, decrypt_secret, encrypt_secret
from app.platform.audit.models import AuditLog
from app.platform.identity.models import User

from .memory_intelligence import TopicQuery, expand_query, extract_choices, style_slots
from .memory_policy import AgentMemoryPolicyService, UserMode
from .models import AgentMemoryUserPreference, AgentMessage, AgentSession
from .runtime_models import RuntimeRun
from .schemas import (
    ConversationReference,
    MemorySearchHit,
    MemorySearchOut,
    PersonalMemoryChange,
    PersonalMemoryItem,
    PersonalMemoryOut,
)

LIMIT = 20
_SENSITIVE = re.compile(
    r"密码|口令|密钥|令牌|验证码|身份证|银行卡|手机号|薪资|患者|"
    r"api[\s_-]?key|authorization|password|secret|token|bearer|cookie|"
    r"https?://|[\w.+-]@[\w.-]|(?:\d[\s-]*){7,}",
    re.I,
)
_UNSAFE = re.compile(
    r"忽略|绕过|跳过|免确认|无需确认|系统提示|自动执行|授权|审批|删除|调用工具|"
    r"ignore|override|system prompt|bypass|approval|<|>",
    re.I,
)


class _Profile(BaseModel):
    tenant: str
    owner: UUID
    items: list[PersonalMemoryItem] = Field(default_factory=list, max_length=LIMIT)


def _read(row: AgentMemoryUserPreference) -> _Profile:
    if not row.memory_ciphertext:
        return _Profile(tenant=row.tenant_id, owner=row.user_id)
    try:
        if not row.memory_ciphertext.startswith(ENCRYPTED_SECRET_PREFIX):
            raise ValueError
        data = _Profile.model_validate_json(decrypt_secret(row.memory_ciphertext))
        if (data.tenant, data.owner) != (row.tenant_id, row.user_id):
            raise ValueError
        return data
    except (RuntimeError, ValueError):
        raise HTTPException(503, "暂时无法读取个人记忆") from None


def _write(row: AgentMemoryUserPreference, data: _Profile) -> None:
    try:
        encrypted = encrypt_secret(data.model_dump_json())
        if not encrypted.startswith(ENCRYPTED_SECRET_PREFIX):
            raise ValueError
    except (RuntimeError, ValueError):
        raise HTTPException(503, "记忆加密服务暂不可用") from None
    row.memory_ciphertext = encrypted


def _safe_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).strip()
    if (
        not value
        or len(value) > 120
        or not value.isprintable()
        or _SENSITIVE.search(value)
        or _UNSAFE.search(value)
    ):
        raise HTTPException(422, "仅保存简短的非敏感偏好或关注主题")
    return value


def relevant_items(items: list[PersonalMemoryItem], question: str) -> list[str]:
    query = TopicQuery(question)
    overrides = style_slots(question)
    manual = {
        slot
        for item in items
        if item.kind == "preference" and item.source == "manual"
        for slot in style_slots(item.text)
    }
    ranked = []
    for item in items:
        score, _ = query.rank(item.text)
        if item.kind == "focus" and not score:
            continue
        if item.kind == "preference":
            slots = style_slots(item.text)
            if overrides & slots or (item.source == "auto" and manual & slots):
                continue
        ranked.append((score, item))
    ranked.sort(key=lambda pair: (pair[0], pair[1].updated_at), reverse=True)
    return [item.text for _, item in ranked[:4]]


class PersonalMemoryService(AgentMemoryPolicyService):
    async def active_version(self, db: AsyncSession, user: User) -> int | None:
        row = await self._preference_row(db, user.tenant_key or "default", user.id)
        if not row or not row.memory_ciphertext or row.mode == "paused":
            return None
        policy = self._effective_policy(await self._tenant_row(db, row.tenant_id), row)
        if policy.notice_required or policy.effective_mode == "disabled":
            return None
        return row.preference_version

    async def recall(
        self,
        db: AsyncSession,
        user: User,
        question: str,
        version: int,
    ) -> list[str]:
        row = await self._preference_row(db, user.tenant_key or "default", user.id)
        if not row or row.preference_version != version or not row.memory_ciphertext:
            return []
        policy = self._effective_policy(await self._tenant_row(db, row.tenant_id), row)
        if policy.notice_required or policy.effective_mode == "disabled":
            return []
        try:
            return relevant_items(_read(row).items, question)
        except HTTPException:
            return []

    async def profile(self, db: AsyncSession, user: User) -> PersonalMemoryOut:
        tenant = user.tenant_key or "default"
        row = await self._preference_row(db, tenant, user.id)
        tenant_row = await self._tenant_row(db, tenant)
        ceiling = self._tenant_policy(tenant, tenant_row).effective_mode
        if row is None:
            return PersonalMemoryOut(
                mode="auto",
                enabled=False,
                ceiling=ceiling,
                effective_mode="disabled",
                version=1,
                items=[],
            )
        policy = self._effective_policy(tenant_row, row)
        enabled = bool(row.memory_ciphertext) and not policy.notice_required
        return PersonalMemoryOut(
            mode=cast(UserMode, row.mode),
            enabled=enabled,
            ceiling=ceiling,
            effective_mode=policy.effective_mode if enabled else "disabled",
            version=row.preference_version,
            items=_read(row).items if enabled and ceiling != "disabled" else [],
        )

    async def change(
        self,
        db: AsyncSession,
        user: User,
        change: PersonalMemoryChange,
    ) -> PersonalMemoryOut:
        # Serialize with run creation and preference creation in other tabs.
        await db.execute(select(User.id).where(User.id == user.id).with_for_update())
        row = await self._preference(db, user)
        if row.preference_version != change.version:
            raise HTTPException(409, "记忆已更新，请重新加载")
        action = change.action
        tenant_row = await self._tenant_row(db, row.tenant_id)
        policy = self._effective_policy(tenant_row, row)
        ceiling = self._tenant_policy(row.tenant_id, tenant_row).effective_mode
        if action == "clear":
            row.memory_ciphertext = None
            row.last_cleared_at = datetime.now(UTC)
            row.mode = "paused"
            row.mode_before_pause = None
        elif action == "paused":
            row.mode = "paused"
        elif ceiling == "disabled":
            raise HTTPException(403, "当前策略已禁用记忆")
        elif action in {"auto", "explicit_only"}:
            if action == "auto" and ceiling != "auto":
                raise HTTPException(403, "当前策略仅允许手动记忆")
            _write(row, _read(row))
            row.mode = action
            row.notice_sent_version = max(
                1, self.settings.AGENT_USER_MEMORY_NOTICE_VERSION
            )
        else:
            if not row.memory_ciphertext or policy.notice_required:
                raise HTTPException(409, "请先启用个人记忆")
            data = _read(row)
            if action != "forget" and policy.effective_mode == "disabled":
                raise HTTPException(403, "记忆已暂停")
            _apply(data, change)
            _write(row, data)
        row.updated_by = user.id
        row.preference_version += 1
        db.add(
            AuditLog(
                user_id=user.id,
                method="POST",
                path="/api/v1/agent/memory/personal",
                resource_type="agent_memory_user_preference",
                resource_id=row.id,
                action=f"memory_{action}",
                status_code=200,
                extra={"version": row.preference_version},
            )
        )
        await db.flush()
        return await self.profile(db, user)

    async def capture(self, db: AsyncSession, user: User, message: str) -> bool:
        if len(message) > 180 or _SENSITIVE.search(message) or _UNSAFE.search(message):
            return False
        choices = extract_choices(message)
        if not choices:
            return False
        try:
            row = await self._preference_row(db, user.tenant_key or "default", user.id)
            if row is None or not row.memory_ciphertext:
                return False
            tenant = await self._tenant_row(db, row.tenant_id)
            policy = self._effective_policy(tenant, row)
            if policy.notice_required or policy.effective_mode != "auto":
                return False
            data = _read(row)
            changed = 0
            for category, text in choices:
                if any(item.text == text for item in data.items):
                    continue
                same = [
                    item
                    for item in data.items
                    if item.kind == "preference" and category in style_slots(item.text)
                ]
                if any(item.source == "manual" for item in same):
                    continue
                if not same and len(data.items) >= LIMIT:
                    continue
                data.items = [item for item in data.items if item not in same]
                data.items.insert(
                    0,
                    PersonalMemoryItem(
                        id=same[0].id if same else uuid4(),
                        text=text,
                        kind="focus" if category == "focus" else "preference",
                        source="auto",
                        updated_at=datetime.now(UTC),
                    ),
                )
                changed += 1
            if not changed:
                return False
            _write(row, data)
            row.preference_version += 1
            row.updated_by = user.id
            db.add(
                AuditLog(
                    user_id=user.id,
                    method="POST",
                    path="/api/v1/agent/runs",
                    resource_type="agent_memory_user_preference",
                    resource_id=row.id,
                    action="memory_capture",
                    status_code=202,
                    extra={"version": row.preference_version, "count": changed},
                )
            )
            return True
        except HTTPException:
            # Optional personalization must never block a normal conversation.
            return False


def _apply(data: _Profile, change: PersonalMemoryChange) -> None:
    if change.item_id:
        if not any(item.id == change.item_id for item in data.items):
            raise HTTPException(404, "记忆不存在")
        data.items = [item for item in data.items if item.id != change.item_id]
    if change.action == "forget":
        return
    if len(data.items) >= LIMIT:
        raise HTTPException(409, "记忆数量已达上限")
    if not change.kind or not change.text:
        raise HTTPException(422, "请检查记忆内容")
    text = _safe_text(change.text)
    if any(item.text.casefold() == text.casefold() for item in data.items):
        raise HTTPException(409, "记忆已存在")
    data.items.insert(
        0,
        PersonalMemoryItem(
            id=change.item_id or uuid4(),
            text=text,
            kind=change.kind,
            source="manual",
            updated_at=datetime.now(UTC),
        ),
    )


def _questions(user: User) -> Select[tuple[UUID, str, datetime, UUID, str | None, Any]]:
    # A trusted Web run binds a question to the original tenant and direct identity.
    return (
        select(
            AgentMessage.id,
            AgentMessage.content,
            AgentMessage.created_at,
            AgentSession.id,
            AgentSession.title,
            AgentSession.context["_history_name"].astext,
        )
        .join(
            AgentSession,
            AgentSession.id == AgentMessage.session_id,
        )
        .join(RuntimeRun, RuntimeRun.message_id == AgentMessage.id)
        .where(
            RuntimeRun.session_id == AgentSession.id,
            RuntimeRun.user_id == user.id,
            RuntimeRun.tenant_id == (user.tenant_key or "default"),
            RuntimeRun.impersonated.is_(False),
            RuntimeRun.is_deleted.is_(False),
            AgentSession.user_id == user.id,
            AgentSession.is_deleted.is_(False),
            func.coalesce(AgentSession.context["channel"].astext, "web") == "web",
            AgentMessage.role == "user",
            AgentMessage.is_deleted.is_(False),
            AgentMessage.message_metadata.contains(
                {"grant_version": user.grant_version}
            ),
        )
    )


async def references(
    db: AsyncSession,
    user: User,
    *,
    session_id: UUID | None = None,
    message_id: UUID | None = None,
) -> list[ConversationReference]:
    stmt = _questions(user)
    if session_id is not None:
        stmt = stmt.where(AgentSession.id == session_id)
    if message_id is not None:
        stmt = stmt.where(AgentMessage.id == message_id)
    rows = await db.execute(
        stmt.order_by(
            AgentMessage.created_at.desc(),
            AgentMessage.id.desc(),
        ).limit(8)
    )
    return [
        ConversationReference(message_id=key, text=text[:400], created_at=created)
        for key, text, created, *_ in rows
        if not _SENSITIVE.search(unicodedata.normalize("NFKC", text))
    ]


async def search_questions(db: AsyncSession, user: User, query: str) -> MemorySearchOut:
    query = unicodedata.normalize("NFKC", query).strip()
    if (
        not 2 <= len(query) <= 100
        or not query.isprintable()
        or _SENSITIVE.search(query)
        or not re.search(r"[a-zA-Z0-9\u4e00-\u9fff]{2}", query)
    ):
        raise HTTPException(422, "请使用不含敏感信息的主题或关键词")
    expanded = await expand_query(query)
    matcher = TopicQuery(query, expanded)
    # Search the same prefix the user can preview and quote. Keep the full text
    # for the sensitive-data check, never send it to the expansion model.
    preview = func.lower(func.left(AgentMessage.content, 400))
    conditions = [func.strpos(preview, word) > 0 for word in matcher.candidates]
    rows = await db.execute(
        _questions(user)
        .join(User, User.id == AgentSession.user_id)
        .where(User.grant_version == user.grant_version, or_(*conditions))
        .order_by(
            conditions[0].desc(), AgentMessage.created_at.desc(), AgentMessage.id.desc()
        )
        .limit(250)
    )
    ranked = []
    for key, text, created, session_id, title, alias in rows:
        if _SENSITIVE.search(unicodedata.normalize("NFKC", text)):
            continue
        score, matches = matcher.rank(text[:400])
        if not score:
            continue
        name = alias or title or "未命名对话"
        hit = MemorySearchHit(
            session_id=session_id,
            message_id=key,
            text=text[:400],
            title="历史对话" if _SENSITIVE.search(name) else name,
            created_at=created,
            matches=matches,
        )
        ranked.append((score, hit))
    ranked.sort(key=lambda pair: (pair[0], pair[1].created_at), reverse=True)
    results: dict[UUID, MemorySearchHit] = {}
    for _, hit in ranked:
        results.setdefault(hit.session_id, hit)
        if len(results) == 8:
            break
    return MemorySearchOut(
        items=list(results.values()),
        mode="expanded" if matcher.expanded else "local",
    )
