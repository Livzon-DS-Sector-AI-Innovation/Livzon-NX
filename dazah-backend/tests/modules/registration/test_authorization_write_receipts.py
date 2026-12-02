from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from fastapi import Request
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db
from app.main import app
from app.modules.registration.models import (
    AuthorizationFdaEntry,
    AuthorizationLedgerMain,
    AuthorizationLedgerUpdate,
)
from app.modules.registration.repository.authorization import (
    AuthorizationLedgerRepository,
)
from app.modules.registration.schemas import (
    AuthorizationFdaRecord,
    AuthorizationLedgerMainRead,
    AuthorizationLedgerUpdateRead,
)
from app.modules.registration.service.authorization import AuthorizationLetterService

AUTHORIZATION = "/api/v1/registration/authorization-letters"
LEDGER = f"{AUTHORIZATION}/ledger"
FDA = f"{AUTHORIZATION}/fda"


@pytest.fixture
async def receipt_client(
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncClient]:
    async def fresh_request_session() -> AsyncIterator[AsyncSession]:
        async with mirror_session_factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, fresh_request_session)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": "registration:authorization-letter"},
    ) as client:
        yield client


@pytest.fixture
async def receipt_product(db_session: AsyncSession) -> AsyncIterator[str]:
    product = f"test-authorization-receipt-{uuid4().hex}"
    try:
        yield product
    finally:
        main_ids = select(AuthorizationLedgerMain.id).where(
            AuthorizationLedgerMain.product_name == product
        )
        await db_session.execute(
            delete(AuthorizationLedgerUpdate).where(
                AuthorizationLedgerUpdate.ledger_main_id.in_(main_ids)
            )
        )
        await db_session.execute(
            delete(AuthorizationLedgerMain).where(
                AuthorizationLedgerMain.product_name == product
            )
        )
        await db_session.execute(
            delete(AuthorizationFdaEntry).where(
                AuthorizationFdaEntry.product_name == product
            )
        )
        await db_session.commit()


def _main_payload(product: str) -> dict[str, str | dict[str, str]]:
    return {
        "product_name": product,
        "authorization_file_name": "receipt-test.docx",
        "initial_update": {"remarks": "initial"},
    }


async def _persisted_authorization_rows(session: AsyncSession, product: str):
    mains = await session.execute(
        select(AuthorizationLedgerMain.id, AuthorizationLedgerMain.status)
        .where(AuthorizationLedgerMain.product_name == product)
        .order_by(AuthorizationLedgerMain.id)
    )
    updates = await session.execute(
        select(AuthorizationLedgerUpdate.id, AuthorizationLedgerUpdate.remarks)
        .join(
            AuthorizationLedgerMain,
            AuthorizationLedgerMain.id == AuthorizationLedgerUpdate.ledger_main_id,
        )
        .where(AuthorizationLedgerMain.product_name == product)
        .order_by(AuthorizationLedgerUpdate.id)
    )
    fda = await session.execute(
        select(AuthorizationFdaEntry.id, AuthorizationFdaEntry.company_name)
        .where(AuthorizationFdaEntry.product_name == product)
        .order_by(AuthorizationFdaEntry.id)
    )
    return mains.all(), updates.all(), fda.all()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "converter", "schema"),
    [
        ("create-main", "_to_ledger_main_read", AuthorizationLedgerMainRead),
        ("edit-main", "_to_ledger_main_read", AuthorizationLedgerMainRead),
        ("create-child", "_to_ledger_update_read", AuthorizationLedgerUpdateRead),
        ("edit-child", "_to_ledger_update_read", AuthorizationLedgerUpdateRead),
        ("create-fda", "_to_fda_record", AuthorizationFdaRecord),
        ("edit-fda", "_to_fda_record", AuthorizationFdaRecord),
    ],
    ids=[
        "create-main",
        "edit-main",
        "create-child",
        "edit-child",
        "create-fda",
        "edit-fda",
    ],
)
async def test_authorization_receipt_validation_failure_rolls_back_the_write(
    receipt_client: AsyncClient,
    receipt_product: str,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
    converter: str,
    schema: type[BaseModel],
) -> None:
    first_main = await receipt_client.post(
        f"{LEDGER}/mains", json=_main_payload(receipt_product)
    )
    first_fda = await receipt_client.post(
        FDA, json={"product_name": receipt_product, "company_name": "First"}
    )
    assert first_main.status_code == first_fda.status_code == 201
    saved_main = first_main.json()["data"]
    main_id = saved_main["id"]
    child_id = saved_main["updates"][0]["id"]
    fda_id = first_fda.json()["data"]["id"]
    before = await _persisted_authorization_rows(db_session, receipt_product)

    def fail_validation(_record: object) -> BaseModel:
        return schema.model_validate({})

    monkeypatch.setattr(
        AuthorizationLetterService, converter, staticmethod(fail_validation)
    )
    method, path, body = {
        "create-main": ("POST", f"{LEDGER}/mains", _main_payload(receipt_product)),
        "edit-main": ("PATCH", f"{LEDGER}/mains/{main_id}", {"status": "已递交"}),
        "create-child": (
            "POST",
            f"{LEDGER}/mains/{main_id}/updates",
            {"remarks": "second"},
        ),
        "edit-child": ("PATCH", f"{LEDGER}/updates/{child_id}", {"remarks": "changed"}),
        "create-fda": (
            "POST",
            FDA,
            {"product_name": receipt_product, "company_name": "Other"},
        ),
        "edit-fda": ("PUT", f"{FDA}/{fda_id}", {"company_name": "Changed"}),
    }[operation]

    response = await receipt_client.request(method, path, json=body)

    assert response.status_code == 500
    assert await _persisted_authorization_rows(db_session, receipt_product) == before


@pytest.mark.asyncio
async def test_market_create_receipt_survives_delete_immediately_after_commit(
    receipt_client: AsyncClient,
    receipt_product: str,
    db_session: AsyncSession,
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    committed = asyncio.Event()
    release_response = asyncio.Event()

    async def session_with_commit_boundary(
        request: Request,
    ) -> AsyncIterator[AsyncSession]:
        async with mirror_session_factory() as session:
            if request.headers.get("X-Test-Pause-Commit"):
                commit = session.commit

                async def pause_after_commit() -> None:
                    await commit()
                    committed.set()
                    await release_response.wait()

                monkeypatch.setattr(session, "commit", pause_after_commit)
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, session_with_commit_boundary)
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        creating = tasks.create_task(
            receipt_client.post(
                f"{LEDGER}/mains",
                json=_main_payload(receipt_product),
                headers={"X-Test-Pause-Commit": "1"},
            )
        )
        try:
            await committed.wait()
            main_id = await db_session.scalar(
                select(AuthorizationLedgerMain.id).where(
                    AuthorizationLedgerMain.product_name == receipt_product
                )
            )
            assert main_id is not None
            deleted = await receipt_client.delete(f"{LEDGER}/mains/{main_id}")
            assert deleted.status_code == 200
        finally:
            release_response.set()

    response = creating.result()
    assert response.status_code == 201, response.text
    receipt = AuthorizationLedgerMainRead.model_validate(response.json()["data"])
    assert receipt.id == main_id
    assert len(receipt.updates) == 1
    assert receipt.updates[0].remarks == "initial"
    active = await receipt_client.get(LEDGER, params={"product_name": receipt_product})
    assert active.status_code == 200
    assert active.json()["data"] == []


@pytest.mark.asyncio
async def test_market_create_commit_failure_cannot_return_a_success_receipt(
    receipt_client: AsyncClient,
    receipt_product: str,
    db_session: AsyncSession,
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def session_with_failing_commit() -> AsyncIterator[AsyncSession]:
        async with mirror_session_factory() as session:

            async def fail_commit() -> None:
                raise RuntimeError("synthetic failure before commit")

            monkeypatch.setattr(session, "commit", fail_commit)
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, session_with_failing_commit)

    response = await receipt_client.post(
        f"{LEDGER}/mains", json=_main_payload(receipt_product)
    )

    assert response.status_code == 500
    assert await _persisted_authorization_rows(db_session, receipt_product) == (
        [],
        [],
        [],
    )


@pytest.mark.asyncio
async def test_market_create_missing_readback_rolls_back_both_initial_rows(
    receipt_client: AsyncClient,
    receipt_product: str,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def missing_main(
        _repository: AuthorizationLedgerRepository, _main_id: UUID
    ) -> None:
        return None

    monkeypatch.setattr(AuthorizationLedgerRepository, "get_main_by_id", missing_main)

    response = await receipt_client.post(
        f"{LEDGER}/mains", json=_main_payload(receipt_product)
    )

    assert response.status_code == 500
    mains, updates, _ = await _persisted_authorization_rows(db_session, receipt_product)
    assert mains == updates == []
