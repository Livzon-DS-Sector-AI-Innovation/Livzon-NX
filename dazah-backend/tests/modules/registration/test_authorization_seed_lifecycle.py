from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from docx import Document
from httpx import AsyncClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from app.core.database import get_db
from app.main import app
from app.modules.registration import schemas
from app.modules.registration.models import AuthorizationFdaEntry
from app.modules.registration.repository import AuthorizationFdaRepository
from app.modules.registration.service import (
    authorization,
    authorization_export,
    authorization_sources,
)

FDA = "/api/v1/registration/authorization-letters/fda"
OVERVIEW = "/api/v1/registration/authorization-letters/overview"


@pytest.fixture
async def temporary_fda_table(db_session: AsyncSession) -> AsyncConnection:
    connection = await db_session.connection()
    # The real table may already contain rows from other registration tests.
    # A disposable copy keeps table-wide initialization checks meaningful.
    await connection.execute(
        text(
            "CREATE TEMP TABLE authorization_fda_entries "
            "(LIKE registration.authorization_fda_entries INCLUDING ALL) ON COMMIT DROP"
        )
    )
    return await connection.execution_options(
        schema_translate_map={"registration": "pg_temp"}
    )


@pytest.fixture
def fda_client(
    client: AsyncClient,
    temporary_fda_table: AsyncConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncClient:
    async def temporary_session() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(
            bind=temporary_fda_table,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        ) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, temporary_session)
    return client


@pytest.fixture
def fda_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    product = f"授权历史测试-{uuid4().hex}"
    source = tmp_path / "sources"
    source.mkdir()
    exports = tmp_path / "exports"
    exports.mkdir()
    document = Document()
    table = document.add_table(rows=2, cols=7)
    for index, (header, value) in enumerate(
        zip(
            ("序号", "公司", "地址", "编号", "LOA日期", "递交日期", "章节"),
            ("1", "来源客户", "来源地址", "REF-1", "2026.01.01", "2026.01.15", "3.2.S"),
            strict=True,
        )
    ):
        table.cell(0, index).text = header
        table.cell(1, index).text = value
    document.save(source / f"{product}{authorization_sources.FDA_SUFFIX}.docx")
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source
    )
    monkeypatch.setattr(authorization_export, "_get_upload_dir", lambda: exports)
    return product


@pytest.mark.asyncio
@pytest.mark.parametrize("export", [False, True], ids=["list", "word"])
async def test_deleted_fda_seed_does_not_return_from_the_source_document(
    fda_client: AsyncClient,
    temporary_fda_table: AsyncConnection,
    fda_source: str,
    export: bool,
) -> None:
    params = {"product_name": fda_source}
    seeded = await fda_client.get(FDA, params=params)
    assert seeded.status_code == 200
    records = seeded.json()["data"]
    assert [record["company_name"] for record in records] == ["来源客户"]
    seeded_id = records[0]["id"]
    removed = await fda_client.delete(f"{FDA}/{seeded_id}")
    assert removed.status_code == 200

    after = await fda_client.get(f"{FDA}/export" if export else FDA, params=params)

    if export:
        assert after.status_code == 400
        assert after.json()["message"] == "当前筛选结果为空，无法导出"
    else:
        assert after.status_code == 200
        assert after.json()["data"] == []
    persisted = await temporary_fda_table.execute(
        select(AuthorizationFdaEntry.id, AuthorizationFdaEntry.is_deleted)
    )
    assert [(str(row.id), row.is_deleted) for row in persisted] == [(seeded_id, True)]


@pytest.mark.asyncio
@pytest.mark.parametrize("export", [False, True], ids=["list", "word"])
async def test_fda_cold_read_reports_partial_source_failure_and_recovers(
    fda_client: AsyncClient,
    temporary_fda_table: AsyncConnection,
    fda_source: str,
    tmp_path: Path,
    export: bool,
) -> None:
    source = tmp_path / "sources"
    broken_product = "另一来源产品"
    unreadable = source / f"{broken_product}{authorization_sources.FDA_SUFFIX}.docx"
    unreadable.write_bytes(b"fixture document is not a ZIP file")
    path = f"{FDA}/export" if export else FDA
    params = {"product_name": fda_source}

    failed = await fda_client.get(path, params=params)

    assert failed.status_code == 503
    assert failed.json() == {
        "code": 503,
        "message": "FDA 授权来源暂不可用，请稍后重试",
    }
    assert (
        await temporary_fda_table.scalar(
            select(func.count()).select_from(AuthorizationFdaEntry)
        )
        == 0
    )

    working = source / f"{fda_source}{authorization_sources.FDA_SUFFIX}.docx"
    unreadable.write_bytes(working.read_bytes())
    recovered = await fda_client.get(path, params=params)

    assert recovered.status_code == 200
    if export:
        result = Document(BytesIO(recovered.content))
        assert result.tables[0].cell(1, 1).text == "来源客户"
    else:
        assert [row["company_name"] for row in recovered.json()["data"]] == ["来源客户"]
    imported = await temporary_fda_table.scalars(
        select(AuthorizationFdaEntry.product_name)
    )
    assert sorted(imported) == sorted([fda_source, broken_product])


@pytest.mark.asyncio
@pytest.mark.parametrize("export", [False, True], ids=["list", "word"])
async def test_fda_initialization_waits_for_replaced_source_to_be_rescanned(
    fda_client: AsyncClient,
    temporary_fda_table: AsyncConnection,
    fda_source: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    export: bool,
) -> None:
    source_root = tmp_path / "sources"
    suffix = f"{authorization_sources.FDA_SUFFIX}.docx"
    stable = source_root / f"{fda_source}{suffix}"
    changing_product = "更新中产品"
    changing = source_root / f"{changing_product}{suffix}"
    changing.write_bytes(stable.read_bytes())
    replacement = tmp_path / "replacement.docx"
    document = Document(str(stable))
    document.tables[0].cell(1, 1).text = "更新客户"
    document.save(replacement)
    scanned = authorization_sources.scan_authorization_source_files(source_root)
    replacement.replace(changing)
    parsed_companies: list[str] = []
    read_docx = authorization.read_authorization_docx

    def observe_parse(path: Path) -> authorization.AuthorizationWordTable:
        table = read_docx(path)
        parsed_companies.append(table.rows[1][1])
        return table

    monkeypatch.setattr(authorization, "read_authorization_docx", observe_parse)
    params = {"product_name": changing_product}
    endpoint = f"{FDA}/export" if export else FDA

    with monkeypatch.context() as pinned_scan:
        pinned_scan.setattr(
            authorization, "scan_authorization_source_files", lambda _: scanned,
        )
        failed = await fda_client.get(endpoint, params=params)
        count = await temporary_fda_table.scalar(
            select(func.count()).select_from(AuthorizationFdaEntry)
        )
        assert (failed.status_code, count) == (503, 0)
        assert failed.json() == {
            "code": 503, "message": "FDA 授权来源暂不可用，请稍后重试",
        }

        overview = await fda_client.get(OVERVIEW)
        assert overview.status_code == 200
        assert overview.json()["data"]["total_files"] == 2
        assert overview.json()["data"]["fda_records"] == 1

    recovered = await fda_client.get(endpoint, params=params)
    assert recovered.status_code == 200
    if export:
        result = Document(BytesIO(recovered.content))
        assert result.tables[0].cell(1, 1).text == "更新客户"
    else:
        assert [row["company_name"] for row in recovered.json()["data"]] == ["更新客户"]
    persisted = await temporary_fda_table.execute(
        select(AuthorizationFdaEntry.product_name, AuthorizationFdaEntry.company_name)
    )
    assert dict(persisted.tuples().all()) == {
        fda_source: "来源客户", changing_product: "更新客户",
    }
    assert parsed_companies == ["来源客户", "更新客户"]


@pytest.mark.asyncio
async def test_fda_empty_source_still_uses_the_empty_result_contract(
    fda_client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: tmp_path
    )

    listing = await fda_client.get(FDA)
    export = await fda_client.get(
        f"{FDA}/export", params={"product_name": "没有资料的产品"}
    )

    assert listing.status_code == 200
    assert listing.json()["data"] == []
    assert export.status_code == 400
    assert export.json()["message"] == "当前筛选结果为空，无法导出"


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", ["fda-file", "directory", "market-file"])
async def test_fda_initialization_distinguishes_incomplete_discovery(
    fda_client: AsyncClient,
    temporary_fda_table: AsyncConnection,
    fda_source: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    blocked: str,
) -> None:
    root = tmp_path / "sources"
    original_file = root / f"{fda_source}{authorization_sources.FDA_SUFFIX}.docx"
    if blocked == "directory":
        target = root / "尚无文件的子目录"
        target.mkdir()
    elif blocked == "fda-file":
        target = root / f"另一来源产品{authorization_sources.FDA_SUFFIX}.docx"
        target.write_bytes(original_file.read_bytes())
    else:
        target = root / "授权书台帐-另一市场产品-欧盟.docx"
        target.write_bytes(original_file.read_bytes())

    if blocked == "directory":
        # Prewarm a healthy index with the same visible files and fingerprints.
        healthy = await asyncio.to_thread(
            authorization._get_authorization_content_index
        )
        assert not healthy.failed_categories

    scan = os.scandir
    read_stat = Path.stat

    def unavailable_directory(path):
        if isinstance(path, (str, Path)) and Path(path) == target:
            raise PermissionError("synthetic directory discovery failure")
        return scan(path)

    def unavailable_metadata(path: Path, *, follow_symlinks: bool = True):
        if path == target:
            raise PermissionError("synthetic document metadata failure")
        return read_stat(path, follow_symlinks=follow_symlinks)

    params = {"product_name": fda_source}
    with monkeypatch.context() as failing:
        if blocked == "directory":
            failing.setattr(os, "scandir", unavailable_directory)
        else:
            failing.setattr(Path, "stat", unavailable_metadata)
        incomplete = await fda_client.get(FDA, params=params)

    count = await temporary_fda_table.scalar(
        select(func.count()).select_from(AuthorizationFdaEntry)
    )
    if blocked == "market-file":
        assert incomplete.status_code == 200
        assert count == 1
    else:
        assert incomplete.status_code == 503
        assert incomplete.json()["code"] == 503
        assert count == 0

    recovered = await fda_client.get(FDA, params=params)

    assert recovered.status_code == 200
    assert [item["company_name"] for item in recovered.json()["data"]] == ["来源客户"]
    total = await temporary_fda_table.scalar(
        select(func.count()).select_from(AuthorizationFdaEntry)
    )
    assert total == (2 if blocked == "fda-file" else 1)


@pytest.mark.asyncio
async def test_first_manual_fda_entry_and_initial_import_share_the_same_lock(
    mirror_session_factory: async_sessionmaker[AsyncSession],
    fda_source: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def has_test_product_history(repository: AuthorizationFdaRepository) -> bool:
        entry_exists = (
            select(AuthorizationFdaEntry.id)
            .where(AuthorizationFdaEntry.product_name == fda_source)
            .exists()
        )
        return bool(await repository.session.scalar(select(entry_exists)))

    monkeypatch.setattr(
        AuthorizationFdaRepository, "has_entry_history", has_test_product_history
    )
    preparing_manual_insert = asyncio.Event()
    release_manual_insert = asyncio.Event()
    create_entry = AuthorizationFdaRepository.create_entry

    async def pause_manual_insert(
        repository: AuthorizationFdaRepository, row: AuthorizationFdaEntry
    ) -> AuthorizationFdaEntry:
        preparing_manual_insert.set()
        await release_manual_insert.wait()
        return await create_entry(repository, row)

    monkeypatch.setattr(AuthorizationFdaRepository, "create_entry", pause_manual_insert)
    async with (
        mirror_session_factory() as manual,
        mirror_session_factory() as importer,
        mirror_session_factory() as observer,
    ):
        manual_pid = await manual.scalar(select(func.pg_backend_pid()))
        importer_pid = await importer.scalar(select(func.pg_backend_pid()))
        assert isinstance(manual_pid, int) and isinstance(importer_pid, int)
        importer_waited = False
        try:
            async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
                creating = requests.create_task(
                    authorization.AuthorizationLetterService(manual).create_fda_entry(
                        schemas.AuthorizationFdaEntryCreate(
                            product_name=fda_source, company_name="人工首条"
                        ),
                    )
                )
                try:
                    await preparing_manual_insert.wait()
                    importing = requests.create_task(
                        authorization.AuthorizationLetterService(
                            importer
                        ).ensure_fda_seeded()
                    )
                    while not importing.done():
                        blockers = await observer.scalar(
                            select(func.pg_blocking_pids(importer_pid))
                        )
                        if manual_pid in blockers:
                            importer_waited = True
                            break
                        await asyncio.sleep(0.01)
                finally:
                    release_manual_insert.set()

            assert importer_waited
            active = await AuthorizationFdaRepository(observer).list_entries(
                product_name=fda_source
            )
            assert [row.id for row in active] == [creating.result().id]
            assert [row.company_name for row in active] == ["人工首条"]
        finally:
            await observer.execute(
                delete(AuthorizationFdaEntry).where(
                    AuthorizationFdaEntry.product_name == fda_source
                )
            )
            await observer.commit()
