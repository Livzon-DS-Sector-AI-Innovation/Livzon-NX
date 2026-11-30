"""Stable cross-module entry points for Agent capabilities."""

from sqlalchemy.ext.asyncio import AsyncSession

from .event_service import AgentDomainEventService, DomainEventEnvelope
from .models import AgentDomainEvent


async def publish_domain_event(
    db: AsyncSession, *, envelope: DomainEventEnvelope
) -> AgentDomainEvent:
    return await AgentDomainEventService().publish(db, envelope=envelope)
