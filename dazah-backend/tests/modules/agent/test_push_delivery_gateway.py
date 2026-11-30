"""Archived push delivery cannot invoke the retired channel."""

import pytest

from app.modules.agent.push_delivery_service import PushDeliveryService


@pytest.mark.asyncio
async def test_archived_channel_does_not_reconcile_remote_receipts(db_session):
    assert await PushDeliveryService().reconcile_gateway_receipts(db_session) == 0
