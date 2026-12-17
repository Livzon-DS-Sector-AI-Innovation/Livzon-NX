import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import JsonValue
from sqlalchemy import String, func, literal, or_, select, type_coerce, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement

from app.core.correlation import normalize_correlation_id

from .models import (
    AgentAttachment,
    AgentAutomation,
    AgentAutomationRun,
    AgentAutomationTrigger,
    AgentAutomationVersion,
    AgentConfirmation,
    AgentMessage,
    AgentRunEvent,
    AgentSession,
    AgentSkill,
    AgentStepRun,
    AgentToolCall,
    AgentWorkflow,
    AgentWorkflowRun,
)
from .runtime_models import BUSY, RuntimeInteraction, RuntimeRun
from .schemas import HistoryChannel, HistoryOrder, HistoryView

HistoryRow = tuple[AgentSession, int, str | None, int, str | None, datetime]


class AgentRepository:
    async def create_attachment(
        self,
        db: AsyncSession,
        *,
        attachment_id: uuid.UUID,
        session_id: uuid.UUID,
        message_id: uuid.UUID | None,
        user_id: uuid.UUID,
        filename: str,
        content_type: str,
        size: int,
        kind: str,
        object_key: str,
        sha256: str,
        extracted_text: str | None,
    ) -> AgentAttachment:
        attachment = AgentAttachment(
            id=attachment_id,
            session_id=session_id,
            message_id=message_id,
            user_id=user_id,
            filename=filename,
            content_type=content_type,
            size=size,
            kind=kind,
            object_key=object_key,
            sha256=sha256,
            extracted_text=extracted_text,
            created_by=user_id,
            updated_by=user_id,
        )
        db.add(attachment)
        await db.flush()
        return attachment

    async def list_session_attachments(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        limit: int = 50,
    ) -> list[AgentAttachment]:
        result = await db.execute(
            select(AgentAttachment)
            .where(
                AgentAttachment.session_id == session_id,
                AgentAttachment.user_id == user_id,
                AgentAttachment.is_deleted.is_(False),
            )
            .order_by(AgentAttachment.updated_at.desc(), AgentAttachment.id.desc())
            .limit(limit)
        )
        return list(result.scalars())

    async def get_session_attachment(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        attachment_ref: str,
    ) -> AgentAttachment | None:
        attachment_id: uuid.UUID | None
        try:
            attachment_id = uuid.UUID(attachment_ref)
        except ValueError:
            attachment_id = None
        filters = [
            AgentAttachment.session_id == session_id,
            AgentAttachment.user_id == user_id,
            AgentAttachment.is_deleted.is_(False),
        ]
        if attachment_id is not None:
            filters.append(AgentAttachment.id == attachment_id)
        else:
            filters.append(AgentAttachment.filename == attachment_ref)
        result = await db.execute(
            select(AgentAttachment)
            .where(*filters)
            .order_by(AgentAttachment.updated_at.desc(), AgentAttachment.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def create_automation(
        self,
        db: AsyncSession,
        *,
        owner_user_id: uuid.UUID,
        source_session_id: uuid.UUID | None,
        name: str,
        description: str | None,
        scope_type: str,
        scope_ref: dict[str, Any],
    ) -> AgentAutomation:
        automation = AgentAutomation(
            owner_user_id=owner_user_id,
            source_session_id=source_session_id,
            name=name,
            description=description,
            scope_type=scope_type,
            scope_ref=scope_ref,
        )
        automation.created_by = owner_user_id
        automation.updated_by = owner_user_id
        db.add(automation)
        await db.flush()
        return automation

    async def create_automation_version(
        self,
        db: AsyncSession,
        *,
        automation_id: uuid.UUID,
        version: int,
        definition: dict[str, Any],
        policy_snapshot: dict[str, Any],
        capability_versions: dict[str, str],
        created_by: uuid.UUID,
        change_summary: str | None,
    ) -> AgentAutomationVersion:
        item = AgentAutomationVersion(
            automation_id=automation_id,
            version=version,
            definition=definition,
            policy_snapshot=policy_snapshot,
            capability_versions=capability_versions,
            created_by=created_by,
            updated_by=created_by,
            change_summary=change_summary,
        )
        db.add(item)
        await db.flush()
        return item

    async def replace_automation_triggers(
        self,
        db: AsyncSession,
        *,
        automation: AgentAutomation,
        triggers: list[dict[str, Any]],
        actor_id: uuid.UUID,
    ) -> list[AgentAutomationTrigger]:
        existing = await db.execute(
            select(AgentAutomationTrigger).where(
                AgentAutomationTrigger.automation_id == automation.id,
                AgentAutomationTrigger.is_deleted.is_(False),
            )
        )
        for item in existing.scalars():
            item.is_deleted = True
            item.updated_by = actor_id
        result: list[AgentAutomationTrigger] = []
        for raw in triggers:
            item = AgentAutomationTrigger(automation_id=automation.id, **raw)
            item.created_by = actor_id
            item.updated_by = actor_id
            db.add(item)
            result.append(item)
        await db.flush()
        return result

    async def get_automation(
        self, db: AsyncSession, automation_id: uuid.UUID, *, for_update: bool = False,
    ) -> AgentAutomation | None:
        statement = select(AgentAutomation).where(
            AgentAutomation.id == automation_id,
            AgentAutomation.is_deleted.is_(False),
        )
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True,
            )
        result = await db.execute(statement)
        return result.scalar_one_or_none()

    async def get_automation_version(
        self, db: AsyncSession, version_id: uuid.UUID
    ) -> AgentAutomationVersion | None:
        result = await db.execute(
            select(AgentAutomationVersion).where(
                AgentAutomationVersion.id == version_id,
                AgentAutomationVersion.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def find_owned_automation_ids(
        self, db: AsyncSession, *, owner_id: uuid.UUID, name: str,
    ) -> list[uuid.UUID]:
        result = await db.scalars(
            select(AgentAutomation.id).where(
                AgentAutomation.owner_user_id == owner_id,
                AgentAutomation.name == name,
                AgentAutomation.scope_type == "mine",
                AgentAutomation.status.in_(("enabled", "paused")),
                AgentAutomation.is_deleted.is_(False),
            ).limit(2)
        )
        return list(result)

    async def list_automation_versions(
        self, db: AsyncSession, *, automation_id: uuid.UUID
    ) -> list[AgentAutomationVersion]:
        result = await db.execute(
            select(AgentAutomationVersion)
            .where(
                AgentAutomationVersion.automation_id == automation_id,
                AgentAutomationVersion.is_deleted.is_(False),
            )
            .order_by(AgentAutomationVersion.version.desc())
        )
        return list(result.scalars())

    async def list_automation_triggers(
        self, db: AsyncSession, *, automation_ids: list[uuid.UUID]
    ) -> list[AgentAutomationTrigger]:
        if not automation_ids:
            return []
        result = await db.execute(
            select(AgentAutomationTrigger)
            .where(
                AgentAutomationTrigger.automation_id.in_(automation_ids),
                AgentAutomationTrigger.is_deleted.is_(False),
            )
            .order_by(AgentAutomationTrigger.next_fire_at.asc().nullslast())
        )
        return list(result.scalars())

    async def list_automations(
        self,
        db: AsyncSession,
        *,
        owner_user_id: uuid.UUID | None,
        scope: str,
        status_value: str | None,
        page: int,
        page_size: int,
    ) -> tuple[list[AgentAutomation], int]:
        query = select(AgentAutomation).where(AgentAutomation.is_deleted.is_(False))
        if scope == "mine":
            query = query.where(AgentAutomation.owner_user_id == owner_user_id)
        elif scope == "shared":
            query = query.where(AgentAutomation.scope_type == "shared")
        if status_value:
            query = query.where(AgentAutomation.status == status_value)
        count_query = select(func.count()).select_from(query.subquery())
        total = int((await db.execute(count_query)).scalar_one())
        result = await db.execute(
            query.order_by(AgentAutomation.updated_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars()), total

    async def list_automation_runs(
        self,
        db: AsyncSession,
        *,
        automation_ids: list[uuid.UUID],
        status_value: str | None,
        page: int,
        page_size: int,
    ) -> tuple[list[AgentAutomationRun], int]:
        if not automation_ids:
            return [], 0
        query = select(AgentAutomationRun).where(
            AgentAutomationRun.is_deleted.is_(False),
            AgentAutomationRun.automation_id.in_(automation_ids),
        )
        if status_value:
            query = query.where(AgentAutomationRun.status == status_value)
        count_query = select(func.count()).select_from(query.subquery())
        total = int((await db.execute(count_query)).scalar_one())
        result = await db.execute(
            query.order_by(AgentAutomationRun.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars()), total

    async def get_automation_run(
        self, db: AsyncSession, run_id: uuid.UUID
    ) -> AgentAutomationRun | None:
        result = await db.execute(
            select(AgentAutomationRun).where(
                AgentAutomationRun.id == run_id,
                AgentAutomationRun.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def list_step_runs(
        self, db: AsyncSession, *, run_id: uuid.UUID
    ) -> list[AgentStepRun]:
        result = await db.execute(
            select(AgentStepRun)
            .where(AgentStepRun.run_id == run_id, AgentStepRun.is_deleted.is_(False))
            .order_by(AgentStepRun.created_at.asc())
        )
        return list(result.scalars())

    async def list_run_events(
        self, db: AsyncSession, *, run_id: uuid.UUID
    ) -> list[AgentRunEvent]:
        result = await db.execute(
            select(AgentRunEvent)
            .where(AgentRunEvent.run_id == run_id, AgentRunEvent.is_deleted.is_(False))
            .order_by(AgentRunEvent.occurred_at.asc())
        )
        return list(result.scalars())

    async def get_session(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
    ) -> AgentSession | None:
        result = await db.execute(
            select(AgentSession).where(
                AgentSession.id == session_id,
                AgentSession.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def lock_title_session(
        self, db: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID,
    ) -> AgentSession | None:
        # Serialize duplicate summary requests, including requests from another tab.
        result = await db.execute(
            select(AgentSession).where(
                AgentSession.id == session_id, AgentSession.user_id == user_id,
                AgentSession.is_deleted.is_(False),
            ).with_for_update().execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def title_messages(
        self, db: AsyncSession, session_id: uuid.UUID,
    ) -> list[AgentMessage]:
        return list(await db.scalars(
            select(AgentMessage).where(
                AgentMessage.session_id == session_id,
                AgentMessage.is_deleted.is_(False),
                AgentMessage.role.in_(("user", "assistant")),
            ).order_by(AgentMessage.created_at, AgentMessage.id).limit(4)
        ))

    async def save_session_title(
        self, db: AsyncSession, session: AgentSession, title: str,
    ) -> None:
        # Summarizing an older thread must not move it to the top of history.
        await db.execute(update(AgentSession).where(
            AgentSession.id == session.id, AgentSession.user_id == session.user_id,
        ).values(
            title=title, context={**session.context, "_ai_title": True},
            updated_at=AgentSession.updated_at, updated_by=session.user_id,
        ))

    async def lock_history_sessions(
        self, db: AsyncSession, user_id: uuid.UUID, ids: list[uuid.UUID],
    ) -> list[uuid.UUID]:
        # Stable lock order also covers overlapping selections from different tabs.
        return list(await db.scalars(
            select(AgentSession.id).where(
                AgentSession.user_id == user_id,
                AgentSession.id.in_(ids),
                AgentSession.is_deleted.is_(False),
            ).order_by(AgentSession.id).with_for_update()
        ))

    async def delete_archived_sessions(
        self, db: AsyncSession, user_id: uuid.UUID, ids: list[uuid.UUID],
    ) -> bool:
        # The caller holds the session locks. Validate the whole selection before
        # writing so a restored session or live task blocks the entire batch.
        live_run = select(RuntimeRun.id).where(
            RuntimeRun.session_id == AgentSession.id,
            RuntimeRun.is_deleted.is_(False),
            RuntimeRun.status.in_(BUSY | {"waiting_approval"}),
        ).exists()
        pending = select(AgentConfirmation.id).where(
            AgentConfirmation.session_id == AgentSession.id,
            AgentConfirmation.is_deleted.is_(False),
            AgentConfirmation.status == "pending",
            AgentConfirmation.expires_at > datetime.now(UTC),
        ).exists()
        targets = (
            AgentSession.id.in_(ids),
            AgentSession.user_id == user_id,
            AgentSession.is_deleted.is_(False),
        )
        blocked = await db.scalar(select(AgentSession.id).where(
            *targets,
            or_(
                ~AgentSession.context.contains({"_history_archived": True}),
                live_run,
                pending,
            ),
        ).limit(1))
        if blocked is not None:
            return False
        await db.execute(update(AgentSession).where(*targets).values(
            is_deleted=True, updated_by=user_id,
            context=AgentSession.context.op("||")({"_history_deleted": True}),
        ))
        return True

    async def update_history_context(
        self, db: AsyncSession, user_id: uuid.UUID, ids: list[uuid.UUID],
        patch: dict[str, Any],
    ) -> None:
        # Only reset_title removes a key. Merge all other preferences in one write.
        context = (
            AgentSession.context.op("||")(patch) if patch
            else AgentSession.context.op("-")(literal("_history_name", type_=String()))
        )
        await db.execute(update(AgentSession).where(
            AgentSession.id.in_(ids), AgentSession.user_id == user_id,
            AgentSession.is_deleted.is_(False),
        ).values(
            context=context, updated_at=AgentSession.updated_at,
            updated_by=user_id,
        ))

    @staticmethod
    def _pending_purchases(
        session_id: uuid.UUID | InstrumentedAttribute[uuid.UUID],
        user_id: uuid.UUID, tenant: str, grant_version: int,
    ) -> ColumnElement[int]:
        # Replenishment uses a runtime interaction instead of an AgentConfirmation.
        return select(func.count()).select_from(RuntimeRun).join(
            RuntimeInteraction, RuntimeInteraction.run_id == RuntimeRun.id,
        ).join(AgentMessage, AgentMessage.id == RuntimeRun.message_id).where(
            RuntimeRun.session_id == session_id, RuntimeRun.user_id == user_id,
            RuntimeRun.tenant_id == tenant, RuntimeRun.is_deleted.is_(False),
            RuntimeRun.status == "waiting_confirmation",
            AgentMessage.session_id == session_id, AgentMessage.is_deleted.is_(False),
            AgentMessage.message_metadata.contains({"grant_version": grant_version}),
            RuntimeInteraction.kind == "purchase",
            RuntimeInteraction.decision.is_(None),
            RuntimeInteraction.expires_at > datetime.now(UTC),
            RuntimeInteraction.is_deleted.is_(False),
        ).scalar_subquery()

    async def count_pending_purchases(
        self, db: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID,
        tenant: str, grant_version: int,
    ) -> int:
        return await db.scalar(select(self._pending_purchases(
            session_id, user_id, tenant, grant_version,
        ))) or 0

    async def list_user_sessions(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        tenant: str,
        grant_version: int,
        page: int,
        page_size: int,
        query: str,
        view: HistoryView,
        channel: HistoryChannel,
        order: HistoryOrder,
    ) -> tuple[list[HistoryRow], int]:
        pinned = AgentSession.context.contains({"_history_pin": True})
        archived = AgentSession.context.contains({"_history_archived": True})
        messages = (
            AgentMessage.session_id == AgentSession.id,
            AgentMessage.is_deleted.is_(False),
            AgentMessage.role.in_(("user", "assistant")),
        )
        newest = (AgentMessage.created_at.desc(), AgentMessage.id.desc())
        last_time = select(AgentMessage.created_at).where(
            *messages,
        ).order_by(*newest).limit(1).scalar_subquery()
        activity = func.coalesce(last_time, AgentSession.updated_at)
        pending = select(func.count()).select_from(AgentConfirmation).where(
            AgentConfirmation.session_id == AgentSession.id,
            AgentConfirmation.user_id == user_id,
            AgentConfirmation.status == "pending",
            AgentConfirmation.expires_at > datetime.now(UTC),
            AgentConfirmation.is_deleted.is_(False),
        ).scalar_subquery()
        pending_count = pending + self._pending_purchases(
            AgentSession.id, user_id, tenant, grant_version,
        )
        filters = [
            AgentSession.user_id == user_id,
            AgentSession.is_deleted.is_(False),
        ]
        if view == "pending":
            filters.append(pending_count > 0)
        else:
            filters.append(archived if view == "archived" else ~archived)
        if view == "pinned":
            filters.append(pinned)
        if channel != "all":
            filters.append(func.coalesce(
                AgentSession.context["channel"].astext, "web",
            ) == channel)

        authorized = AgentMessage.message_metadata.contains(
            {"grant_version": grant_version}
        )
        excerpt: ColumnElement[str] = literal(None, type_=String())
        if query:
            title = func.coalesce(
                AgentSession.context["_history_name"].astext,
                AgentSession.title, "未命名对话",
            )
            matched = (*messages, authorized,
                       AgentMessage.content.icontains(query, autoescape=True))
            filters.append(or_(
                title.icontains(query, autoescape=True),
                select(AgentMessage.id).where(*matched).exists(),
            ))
            offset = func.strpos(func.lower(AgentMessage.content), func.lower(query))
            snippet = select(func.substr(
                AgentMessage.content, func.greatest(offset - 24, 1), 156,
            )).where(*matched).order_by(*newest).limit(1).scalar_subquery()
            excerpt = type_coerce(snippet, String())

        count = select(func.count()).select_from(AgentMessage).where(
            *messages,
        ).scalar_subquery()
        # Keep the existing preview for legacy sessions without grant metadata.
        # Full-text search only inspects messages with the current grant.
        last_message = select(func.left(AgentMessage.content, 256)).where(
            *messages,
            or_(authorized, AgentMessage.message_metadata["grant_version"].is_(None)),
        ).order_by(*newest).limit(1).scalar_subquery()
        total = await db.scalar(select(func.count(AgentSession.id)).where(*filters))
        result = await db.execute(
            select(AgentSession, count, last_message, pending_count, excerpt, activity)
            .where(*filters)
            .order_by(
                pinned.desc(), activity.desc() if order == "newest" else activity.asc(),
                AgentSession.id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return [tuple(row) for row in result], total or 0

    async def archive_session(
        self,
        db: AsyncSession,
        *,
        session: AgentSession,
        user_id: uuid.UUID,
    ) -> AgentSession:
        session.status = "archived"
        session.updated_by = user_id
        await db.flush()
        return session

    async def create_session(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID | None,
        context: dict[str, Any],
        title: str | None,
    ) -> AgentSession:
        clean = {
            key: value for key, value in context.items()
            if not key.startswith("_history_") and key != "_ai_title"
        }
        session = AgentSession(user_id=user_id, title=title, context=clean)
        session.created_by = user_id
        session.updated_by = user_id
        db.add(session)
        await db.flush()
        return session

    async def get_active_channel_session(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        channel: str,
        peer_id: str,
    ) -> AgentSession | None:
        result = await db.execute(
            select(AgentSession)
            .where(
                AgentSession.user_id == user_id,
                AgentSession.status == "active",
                AgentSession.is_deleted.is_(False),
                AgentSession.context["channel"].astext == channel,
                AgentSession.context["peer_id"].astext == peer_id,
            )
            .order_by(AgentSession.updated_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_channel_message_by_external_id(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        channel: str,
        external_message_id: str,
        metadata_key: str = "external_message_id",
    ) -> tuple[AgentSession, AgentMessage] | None:
        result = await db.execute(
            select(AgentSession, AgentMessage)
            .join(AgentMessage, AgentMessage.session_id == AgentSession.id)
            .where(
                AgentSession.user_id == user_id,
                AgentSession.context["channel"].astext == channel,
                AgentSession.is_deleted.is_(False),
                AgentMessage.message_metadata[metadata_key].astext
                == external_message_id,
                AgentMessage.is_deleted.is_(False),
            )
            .order_by(AgentMessage.created_at.desc())
            .limit(1)
        )
        row = result.first()
        return (row[0], row[1]) if row else None

    async def archive_active_channel_sessions(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        channel: str,
        peer_id: str,
    ) -> None:
        result = await db.execute(
            select(AgentSession).where(
                AgentSession.user_id == user_id,
                AgentSession.status == "active",
                AgentSession.is_deleted.is_(False),
                AgentSession.context["channel"].astext == channel,
                AgentSession.context["peer_id"].astext == peer_id,
            )
        )
        for session in result.scalars():
            session.status = "archived"
            session.updated_by = user_id
        await db.flush()

    async def add_message(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        user_id: uuid.UUID | None = None,
    ) -> AgentMessage:
        message = AgentMessage(
            session_id=session_id,
            role=role,
            content=content,
            message_metadata=metadata or {},
            created_at=datetime.now(UTC),
        )
        message.created_by = user_id
        message.updated_by = user_id
        db.add(message)
        await db.flush()
        return message

    async def list_messages(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
        limit: int = 20,
    ) -> list[AgentMessage]:
        result = await db.execute(
            select(AgentMessage)
            .where(
                AgentMessage.session_id == session_id,
                AgentMessage.is_deleted.is_(False),
            )
            .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
            .limit(limit)
        )
        return list(reversed(result.scalars().all()))

    async def list_all_messages(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
    ) -> list[AgentMessage]:
        result = await db.execute(
            select(AgentMessage)
            .where(
                AgentMessage.session_id == session_id,
                AgentMessage.is_deleted.is_(False),
            )
            .order_by(AgentMessage.created_at.asc(), AgentMessage.id.asc())
        )
        return list(result.scalars().all())

    async def list_runtime_history(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        grant_version: int,
        exclude_id: uuid.UUID,
        limit: int,
        entry_chars: int,
        tenant_id: str = "default",
    ) -> list[tuple[uuid.UUID, str, str, JsonValue]]:
        rows = (await db.execute(
            select(
                AgentMessage.id, AgentMessage.role,
                func.left(AgentMessage.content, entry_chars),
                AgentMessage.message_metadata["query_sources"],
            )
            .join(AgentSession, AgentMessage.session_id == AgentSession.id)
            .where(
                AgentSession.id == session_id,
                AgentSession.user_id == user_id,
                AgentSession.is_deleted.is_(False),
                or_(
                    AgentMessage.message_metadata["metric_tenant"].astext.is_(None),
                    AgentMessage.message_metadata["metric_tenant"].astext == tenant_id,
                ),
                AgentMessage.id != exclude_id,
                AgentMessage.is_deleted.is_(False),
                AgentMessage.role.in_(("user", "assistant")),
                AgentMessage.message_metadata.contains(
                    {"grant_version": grant_version}
                ),
            )
            .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
            .limit(limit)
        )).tuples().all()
        return [
            (message_id, role, content, sources)
            for message_id, role, content, sources in reversed(rows)
        ]

    async def list_session_confirmations(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
    ) -> list[AgentConfirmation]:
        result = await db.execute(
            select(AgentConfirmation)
            .where(
                AgentConfirmation.session_id == session_id,
                AgentConfirmation.is_deleted.is_(False),
            )
            .order_by(AgentConfirmation.created_at.asc())
        )
        return list(result.scalars().all())

    async def expire_due_confirmations(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID | None = None,
        user_id: uuid.UUID | None = None,
    ) -> int:
        stmt = select(AgentConfirmation).where(
            AgentConfirmation.status == "pending",
            AgentConfirmation.expires_at <= datetime.now(UTC),
            AgentConfirmation.is_deleted.is_(False),
        )
        if session_id is not None:
            stmt = stmt.where(AgentConfirmation.session_id == session_id)
        if user_id is not None:
            stmt = stmt.where(AgentConfirmation.user_id == user_id)
        result = await db.execute(stmt.with_for_update(skip_locked=True))
        confirmations = list(result.scalars().all())
        for confirmation in confirmations:
            confirmation.status = "expired"
        if confirmations:
            await db.flush()
        return len(confirmations)

    async def create_tool_call(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID | None,
        operation: str,
        request_payload: dict[str, Any],
    ) -> AgentToolCall:
        context = request_payload.get("context") or {}
        call = AgentToolCall(
            session_id=session_id,
            correlation_id=normalize_correlation_id(
                request_payload.get("trace_id") or context.get("correlation_id")
            ),
            operation=operation,
            request_payload=request_payload,
        )
        db.add(call)
        await db.flush()
        return call

    async def finish_tool_call(
        self,
        db: AsyncSession,
        call: AgentToolCall,
        *,
        status: str,
        response_payload: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> AgentToolCall:
        call.status = status
        call.response_payload = response_payload
        call.error_message = error_message
        await db.flush()
        return call

    async def create_confirmation(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID | None,
        user_id: uuid.UUID | None,
        operation: str,
        summary: str,
        risk_level: str,
        request_payload: dict[str, Any],
        expires_at: datetime,
    ) -> AgentConfirmation:
        confirmation = AgentConfirmation(
            session_id=session_id,
            user_id=user_id,
            operation=operation,
            summary=summary,
            risk_level=risk_level,
            request_payload=request_payload,
            expires_at=expires_at,
        )
        confirmation.created_by = user_id
        confirmation.updated_by = user_id
        db.add(confirmation)
        await db.flush()
        return confirmation

    async def mirror_external_confirmation(
        self,
        db: AsyncSession,
        *,
        confirmation_id: uuid.UUID,
        session_id: uuid.UUID | None,
        user_id: uuid.UUID,
        operation: str,
        summary: str,
        risk_level: str,
        request_payload: dict[str, Any],
        expires_at: datetime,
    ) -> AgentConfirmation:
        existing = await self.get_confirmation(db, confirmation_id)
        if existing is not None:
            return existing
        confirmation = AgentConfirmation(
            id=confirmation_id,
            session_id=session_id,
            user_id=user_id,
            operation=operation,
            summary=summary,
            risk_level=risk_level,
            request_payload=request_payload,
            expires_at=expires_at,
            created_by=user_id,
            updated_by=user_id,
        )
        db.add(confirmation)
        await db.flush()
        return confirmation

    async def finish_external_confirmation(
        self,
        db: AsyncSession,
        confirmation: AgentConfirmation,
        *,
        status: str,
        result_payload: dict[str, Any],
        user_id: uuid.UUID,
    ) -> AgentConfirmation:
        confirmation.status = status
        confirmation.result_payload = result_payload
        confirmation.executed_at = (
            datetime.now(UTC) if status in {"executed", "failed"} else None
        )
        confirmation.updated_by = user_id
        await db.flush()
        return confirmation

    async def get_confirmation(
        self,
        db: AsyncSession,
        confirmation_id: uuid.UUID,
    ) -> AgentConfirmation | None:
        result = await db.execute(
            select(AgentConfirmation).where(
                AgentConfirmation.id == confirmation_id,
                AgentConfirmation.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def get_confirmation_for_update(
        self,
        db: AsyncSession,
        confirmation_id: uuid.UUID,
    ) -> AgentConfirmation | None:
        """Lock one confirmation until the caller commits or rolls back.

        Feishu may redeliver the same card click concurrently.  The lock makes
        the pending-state check and the downstream write one atomic decision.
        """
        result = await db.execute(
            select(AgentConfirmation)
            .where(
                AgentConfirmation.id == confirmation_id,
                AgentConfirmation.is_deleted.is_(False),
            )
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def list_pending_confirmations(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID | None = None,
        user_id: uuid.UUID | None = None,
    ) -> list[AgentConfirmation]:
        if session_id is None and user_id is None:
            return []
        stmt = select(AgentConfirmation).where(
            AgentConfirmation.status == "pending",
            AgentConfirmation.expires_at > datetime.now(UTC),
            AgentConfirmation.is_deleted.is_(False),
        )
        if session_id is not None:
            stmt = stmt.where(AgentConfirmation.session_id == session_id)
        if user_id is not None:
            stmt = stmt.where(AgentConfirmation.user_id == user_id)
        result = await db.execute(stmt.order_by(AgentConfirmation.created_at.asc()))
        return list(result.scalars().all())

    async def execute_confirmation(
        self,
        db: AsyncSession,
        confirmation: AgentConfirmation,
        *,
        result_payload: dict[str, Any],
        user_id: uuid.UUID | None,
    ) -> AgentConfirmation:
        confirmation.status = "executed"
        confirmation.executed_at = datetime.now(UTC)
        confirmation.result_payload = result_payload
        confirmation.updated_by = user_id
        await db.flush()
        refreshed = await db.execute(
            select(AgentConfirmation)
            .where(
                AgentConfirmation.id == confirmation.id,
                AgentConfirmation.is_deleted.is_(False),
            )
            .execution_options(populate_existing=True)
        )
        return refreshed.scalar_one()

    async def cancel_confirmation(
        self,
        db: AsyncSession,
        confirmation: AgentConfirmation,
        *,
        user_id: uuid.UUID | None,
    ) -> AgentConfirmation:
        confirmation.status = "cancelled"
        confirmation.updated_by = user_id
        await db.flush()
        refreshed = await db.execute(
            select(AgentConfirmation)
            .where(
                AgentConfirmation.id == confirmation.id,
                AgentConfirmation.is_deleted.is_(False),
            )
            .execution_options(populate_existing=True)
        )
        return refreshed.scalar_one()

    async def list_skills(self, db: AsyncSession) -> list[AgentSkill]:
        result = await db.execute(
            select(AgentSkill)
            .where(AgentSkill.is_deleted.is_(False))
            .order_by(AgentSkill.created_at.desc())
        )
        return list(result.scalars().all())

    async def list_active_skills(self, db: AsyncSession) -> list[AgentSkill]:
        result = await db.execute(
            select(AgentSkill)
            .where(
                AgentSkill.is_deleted.is_(False),
                AgentSkill.status == "active",
            )
            .order_by(AgentSkill.name.asc())
        )
        return list(result.scalars().all())

    async def get_skill(
        self, db: AsyncSession, skill_id: uuid.UUID
    ) -> AgentSkill | None:
        result = await db.execute(
            select(AgentSkill).where(
                AgentSkill.id == skill_id,
                AgentSkill.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def get_skill_by_name(self, db: AsyncSession, name: str) -> AgentSkill | None:
        result = await db.execute(
            select(AgentSkill).where(
                AgentSkill.name == name,
                AgentSkill.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def create_workflow(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID | None,
        session_id: uuid.UUID | None,
        name: str,
        description: str | None,
        trigger_phrases: list[str],
        steps: list[dict[str, Any]],
        source_skill: str | None,
        source_request: str | None,
    ) -> AgentWorkflow:
        workflow = AgentWorkflow(
            user_id=user_id,
            session_id=session_id,
            name=name,
            description=description,
            trigger_phrases=trigger_phrases,
            steps=steps,
            source_skill=source_skill,
            source_request=source_request,
        )
        workflow.created_by = user_id
        workflow.updated_by = user_id
        db.add(workflow)
        await db.flush()
        return workflow

    async def list_workflows(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID | None,
    ) -> list[AgentWorkflow]:
        query = select(AgentWorkflow).where(AgentWorkflow.is_deleted.is_(False))
        if user_id is not None:
            query = query.where(AgentWorkflow.user_id == user_id)
        else:
            query = query.where(AgentWorkflow.user_id.is_(None))
        result = await db.execute(query.order_by(AgentWorkflow.created_at.desc()))
        return list(result.scalars().all())

    async def list_legacy_workflows(
        self,
        db: AsyncSession,
        *,
        owner_user_id: uuid.UUID | None,
        platform: bool = False,
    ) -> list[AgentWorkflow]:
        query = select(AgentWorkflow).where(AgentWorkflow.is_deleted.is_(False))
        if platform:
            query = query.where(AgentWorkflow.user_id.is_not(None))
        else:
            query = query.where(AgentWorkflow.user_id == owner_user_id)
        result = await db.execute(query.order_by(AgentWorkflow.updated_at.desc()))
        return list(result.scalars().all())

    async def get_legacy_workflow_any(
        self,
        db: AsyncSession,
        workflow_id: uuid.UUID,
    ) -> AgentWorkflow | None:
        result = await db.execute(
            select(AgentWorkflow).where(
                AgentWorkflow.id == workflow_id,
                AgentWorkflow.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def get_workflow(
        self,
        db: AsyncSession,
        workflow_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None,
    ) -> AgentWorkflow | None:
        query = select(AgentWorkflow).where(
            AgentWorkflow.id == workflow_id,
            AgentWorkflow.is_deleted.is_(False),
        )
        if user_id is not None:
            query = query.where(AgentWorkflow.user_id == user_id)
        else:
            query = query.where(AgentWorkflow.user_id.is_(None))
        result = await db.execute(query)
        return result.scalar_one_or_none()

    async def get_workflow_run(
        self,
        db: AsyncSession,
        run_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None,
    ) -> AgentWorkflowRun | None:
        query = select(AgentWorkflowRun).where(
            AgentWorkflowRun.id == run_id,
            AgentWorkflowRun.is_deleted.is_(False),
        )
        if user_id is not None:
            query = query.where(AgentWorkflowRun.user_id == user_id)
        else:
            query = query.where(AgentWorkflowRun.user_id.is_(None))
        result = await db.execute(query)
        return result.scalar_one_or_none()
