from __future__ import annotations

import asyncio
import builtins
import os
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import AppException, NotFoundException
from app.main import app_exception_handler
from app.modules.registration import schemas
from app.modules.registration.api import authorization_letters
from app.modules.registration.models import (
    AuthorizationFdaEntry,
    AuthorizationLedgerMain,
)
from app.modules.registration.repository import AuthorizationFdaRepository
from app.modules.registration.service import (
    authorization,
    authorization_export,
    authorization_sources,
    document_files,
)
from app.platform.identity.deps import get_current_user


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["replaced", "removed", "unreadable"])
@pytest.mark.parametrize("suffix", [".docx", ".doc"])
async def test_material_download_recovers_when_validated_file_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, suffix: str,
) -> None:
    source = tmp_path / "materials"
    staging = tmp_path / "staging"
    source.mkdir()
    staging.mkdir()
    material = source / f"标记{suffix}"
    material.write_bytes(b"original")
    replacement = tmp_path / "replacement.docx"
    replacement.write_bytes(b"updated content")
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source,
    )
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: staging)
    inspect_file = authorization.inspect_authorization_source_file
    open_file = builtins.open

    def change_after_inspection(
        path: Path, root: Path,
    ) -> authorization_sources.AuthorizationSourceFile | None:
        selected = inspect_file(path, root)
        if failure == "replaced":
            replacement.replace(material)
        elif failure == "removed":
            material.unlink()
        return selected

    def unreadable(path, mode="r", *args, **kwargs):
        if isinstance(path, (str, Path)) and Path(path) == material and mode == "rb":
            raise PermissionError(13, "synthetic read failure", str(path))
        return open_file(path, mode, *args, **kwargs)

    app = FastAPI()
    app.include_router(authorization_letters.router, prefix="/authorization-letters")
    app.add_exception_handler(AppException, app_exception_handler)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
    app.dependency_overrides[authorization_letters.get_service] = _service
    endpoint = "/authorization-letters/materials/download"
    params = {"file_key": material.name}

    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        with monkeypatch.context() as failing:
            if failure == "unreadable":
                failing.setattr(builtins, "open", unreadable)
            else:
                failing.setattr(
                    authorization,
                    "inspect_authorization_source_file",
                    change_after_inspection,
                )
            failed = await client.get(endpoint, params=params)

        assert failed.status_code == 503
        assert failed.json() == {
            "code": 503, "message": "授权书资料暂不可用，请稍后重试",
        }
        assert list(staging.iterdir()) == []
        if failure == "removed":
            missing = await client.get(endpoint, params=params)
            assert missing.status_code == 404
            assert missing.json() == {"code": 404, "message": "授权书文件不存在"}
        if failure != "replaced":
            replacement.replace(material)

        recovered = await client.get(endpoint, params=params)
        ranged = await client.get(
            endpoint,
            params=params,
            headers={"Range": "bytes=0-6", "If-Range": recovered.headers["etag"]},
        )
        unsatisfiable = await client.get(
            endpoint, params=params, headers={"Range": "bytes=100-"},
        )
        multi_range = await client.get(
            endpoint, params=params, headers={"Range": "bytes=0-2,10-14"},
        )
        original_metadata = material.stat()
        replacement.write_bytes(b"different bytes")
        os.utime(
            replacement,
            ns=(original_metadata.st_atime_ns, original_metadata.st_mtime_ns),
        )
        replacement.replace(material)
        assert material.stat().st_size == original_metadata.st_size
        assert material.stat().st_mtime_ns == original_metadata.st_mtime_ns
        stale_retries = [
            await client.get(endpoint, params=params, headers={
                "Range": "bytes=0-6", "If-Range": recovered.headers[validator],
            })
            for validator in ("etag", "last-modified")
        ]

    assert recovered.status_code == 200
    assert recovered.content == b"updated content"
    assert recovered.headers["etag"] == f'"{sha256(recovered.content).hexdigest()}"'
    assert recovered.headers["content-disposition"].startswith("attachment; filename*=")
    assert recovered.headers["content-length"] == str(len(recovered.content))
    assert recovered.headers["accept-ranges"] == "bytes"
    expected_type = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if suffix == ".docx" else "application/msword"
    )
    assert recovered.headers["content-type"] == expected_type
    assert ranged.status_code == 206
    assert ranged.content == b"updated"
    assert ranged.headers["content-range"] == "bytes 0-6/15"
    assert ranged.headers["etag"] == recovered.headers["etag"]
    assert ranged.headers["last-modified"] == recovered.headers["last-modified"]
    assert unsatisfiable.status_code == 416
    assert unsatisfiable.headers["content-range"] == "bytes */15"
    assert multi_range.status_code == 206
    assert multi_range.headers["content-type"].startswith("multipart/byteranges;")
    assert b"Content-Range: bytes 0-2/15" in multi_range.content
    assert b"Content-Range: bytes 10-14/15" in multi_range.content
    for retry in stale_retries:
        assert retry.status_code == 200
        assert retry.content == b"different bytes"
        assert retry.headers["etag"] != recovered.headers["etag"]
    assert list(staging.iterdir()) == []


@pytest.mark.asyncio
async def test_cancelled_material_preparation_disposes_staged_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "materials"
    staging = tmp_path / "staging"
    source.mkdir()
    staging.mkdir()
    material = source / "sample.doc"
    material.write_bytes(b"material content")
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source,
    )
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: staging)
    copied = Event()
    release = Event()
    cleaned = asyncio.Event()
    copy_file = document_files.copy_document_file
    cleanup = document_files.cleanup_export_directory

    def hold_copy(entry: document_files.DocumentFileSnapshot, path: Path):
        source_copy = copy_file(entry, path)
        copied.set()
        assert release.wait(5)
        return source_copy

    def clean_copy(directory: Path) -> None:
        cleanup(directory)
        cleaned.set()

    monkeypatch.setattr(document_files, "copy_document_file", hold_copy)
    monkeypatch.setattr(document_files, "cleanup_export_directory", clean_copy)
    request = asyncio.create_task(_service().download_material(material.name))
    try:
        assert await asyncio.to_thread(copied.wait, 5)
        assert len(list(staging.iterdir())) == 1
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
    finally:
        release.set()
    await asyncio.wait_for(cleaned.wait(), timeout=5)
    assert list(staging.iterdir()) == []
    assert material.read_bytes() == b"material content"


def _entry(product_name: str = "多拉菌素") -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        product_name=product_name,
        source_sequence=1,
        company_name="客户公司",
        address="地址",
        reference_number="REF-1",
        loa_date="2026.01.01",
        submission_date="2026.01.02",
        referenced_sections="第1章",
        market_name="欧盟",
        authorization_file_name="LOA.docx",
        quality_standard="EP",
        country="爱尔兰",
        customer_code="KH-1",
        purpose="注册",
        authorization_date="2026.01.01",
        handler="张三",
        status="已递交",
        remarks="首次授权",
    )


def _service() -> authorization.AuthorizationLetterService:
    instance = authorization.AuthorizationLetterService.__new__(
        authorization.AuthorizationLetterService
    )
    instance.session = SimpleNamespace(commit=AsyncMock())
    instance.repo = SimpleNamespace()
    instance.fda_repo = SimpleNamespace()
    instance.ledger_repo = SimpleNamespace()
    return instance


@pytest.mark.asyncio
async def test_authorization_index_seed_filters_and_file_security(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fda_record = schemas.AuthorizationFdaRecord(sequence=1, company_name="FDA客户")
    ledger_record = schemas.AuthorizationLedgerRecord(
        product_name="多拉菌素",
        sequence="1",
        market_name="欧盟",
        authorization_file_name="LOA.docx",
        company_name="客户公司",
        status="已递交",
    )
    detail = schemas.AuthorizationProductDetail(
        product_name="多拉菌素",
        is_fda=True,
        material_count=2,
        market_count=1,
        record_count=1,
        fda_record_count=1,
        fda_records=[fda_record],
        ledger_records=[ledger_record],
    )
    overview = schemas.AuthorizationOverview(
        total_products=1,
        total_files=2,
        total_markets=1,
        total_records=1,
        fda_products=1,
        fda_records=1,
        ledger_records=1,
    )
    products = [schemas.ProductInfo(product_name="多拉菌素", is_fda=True)]
    monkeypatch.setattr(
        authorization,
        "_get_authorization_content_index",
        lambda: authorization._AuthorizationContentIndex(
            overview, products, {"多拉菌素": detail}, set()
        ),
    )
    assert await authorization.AuthorizationLetterService.get_overview() == overview
    assert await authorization.AuthorizationLetterService.get_product_list() == products
    assert (
        await authorization.AuthorizationLetterService.get_product_detail("多拉菌素")
    ) == detail
    with pytest.raises(NotFoundException):
        await authorization.AuthorizationLetterService.get_product_detail("不存在")

    now = datetime.now(UTC)
    materials = [
        schemas.AuthorizationMaterialListItem(
            id="fda-1",
            product_name="多拉菌素",
            category="FDA",
            market_name=None,
            is_fda=True,
            file_name="fda.docx",
            file_ext=".docx",
            relative_path="多拉菌素/fda.docx",
            size_bytes=10,
            updated_at=now,
        ),
        schemas.AuthorizationMaterialListItem(
            id="market-1",
            product_name="多拉菌素",
            category="市场授权",
            market_name="欧盟",
            is_fda=False,
            file_name="market.docx",
            file_ext=".docx",
            relative_path="多拉菌素/market.docx",
            size_bytes=20,
            updated_at=now,
        ),
    ]
    summary = schemas.AuthorizationMaterialSummary(
        total_products=1, total_files=2, fda_products=1, fda_files=1
    )
    monkeypatch.setattr(
        authorization, "_scan_authorization_materials", lambda: (materials, summary)
    )
    (
        page,
        total,
        returned_summary,
    ) = await authorization.AuthorizationLetterService.list_materials(
        product_name="多拉",
        category="FDA",
        is_fda=True,
        page=1,
        page_size=1,
    )
    assert [item.id for item in page] == ["fda-1"]
    assert total == 1
    assert returned_summary == summary
    assert (
        await authorization.AuthorizationLetterService.get_material_summary() == summary
    )

    source = tmp_path / "authorization"
    source.mkdir()
    valid = source / "valid.docx"
    valid.write_bytes(b"document")
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source
    )
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: tmp_path)
    download = await _service().download_material("valid.docx")
    assert download.filename == valid.name
    assert download.file_path.read_bytes() == b"document"
    assert download.source_copy.metadata.st_size == len(b"document")
    authorization.cleanup_export_directory(download.file_path.parent)
    with pytest.raises(NotFoundException):
        await _service().download_material("../secret")
    with pytest.raises(NotFoundException):
        await _service().download_material("missing.docx")


@pytest.mark.asyncio
async def test_authorization_readers_share_the_source_file_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "sources"
    source.mkdir()
    stored = source / "stored"
    stored.mkdir()
    approved = stored / "document.docx"
    approved.write_bytes(b"local source fixture")
    neighbor = tmp_path / "unrelated.docx"
    neighbor.write_bytes(b"unrelated fixture")
    allowed = source / "授权书台帐-产品A-美国.docx"
    excluded = source / "授权书台帐-产品B-美国.docx"
    try:
        allowed.symlink_to(approved)
        excluded.symlink_to(neighbor)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("The Windows test account cannot create file symlinks")
        raise
    owner_file = source / "~$授权书台帐-产品A-美国.docx"
    owner_file.touch()
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source
    )
    read_paths: list[Path] = []

    def read_document(
        entry: authorization_sources.AuthorizationSourceFile,
    ) -> authorization.AuthorizationWordTable:
        read_paths.append(entry.resolved_path)
        return authorization.AuthorizationWordTable([], [], grid_aligned=True)

    monkeypatch.setattr(authorization, "_read_word_content", read_document)
    materials, summary = authorization._scan_authorization_materials()
    overview = authorization._get_authorization_content_index().overview

    assert {item.file_name for item in materials} == {approved.name, allowed.name}
    assert summary.total_files == overview.total_files == len(read_paths) == 2
    assert set(read_paths) == {approved.resolve()}
    selected = authorization_export.resolve_market_template("产品A", "美国")
    assert selected.source_path == allowed
    assert selected.resolved_path == approved.resolve()
    with pytest.raises(AppException, match="未找到对应"):
        authorization_export.resolve_market_template("产品B", "美国")

    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: tmp_path)
    service = _service()
    download = await service.download_material(allowed.name)
    assert download.filename == approved.name
    assert download.file_path.read_bytes() == approved.read_bytes()
    authorization.cleanup_export_directory(download.file_path.parent)
    for rejected in (excluded, owner_file):
        with pytest.raises(NotFoundException):
            await service.download_material(rejected.name)


@pytest.mark.asyncio
async def test_authorization_fda_crud_and_seed_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance = _service()
    detail = schemas.AuthorizationProductDetail(
        product_name="多拉菌素",
        fda_records=[schemas.AuthorizationFdaRecord(sequence=2, company_name="种子")],
    )
    monkeypatch.setattr(
        authorization,
        "_get_authorization_content_index",
        lambda: SimpleNamespace(details={"多拉菌素": detail}, failed_categories=set()),
    )
    fda = _entry()
    instance.fda_repo.has_entry_history = AsyncMock(return_value=False)
    instance.fda_repo.create_entries = AsyncMock()
    instance.fda_repo.lock_seed = AsyncMock()
    await instance.ensure_fda_seeded()
    instance.fda_repo.create_entries.assert_awaited_once()
    assert instance.session.commit.await_count == 1

    instance.fda_repo.has_entry_history = AsyncMock(return_value=True)
    instance.fda_repo.list_entries = AsyncMock(return_value=[fda])
    listed = await instance.list_fda_entries(product_name="多拉菌素", keyword="客户")
    assert listed[0].company_name == "客户公司"
    instance.fda_repo.create_entry = AsyncMock(return_value=fda)
    created = await instance.create_fda_entry(
        schemas.AuthorizationFdaEntryCreate(
            product_name="多拉菌素", company_name="客户公司"
        )
    )
    assert created.sequence == 1
    instance.fda_repo.lock_seed.assert_awaited_once()
    instance.fda_repo.get_by_id = AsyncMock(return_value=fda)
    instance.fda_repo.update_entry = AsyncMock(return_value=fda)
    updated = await instance.update_fda_entry(
        fda.id, schemas.AuthorizationFdaEntryUpdate(company_name="新客户")
    )
    assert updated.id == fda.id
    instance.fda_repo.soft_delete = AsyncMock()
    await instance.delete_fda_entry(fda.id)
    instance.fda_repo.get_by_id.return_value = None
    with pytest.raises(NotFoundException):
        await instance.delete_fda_entry(fda.id)


@pytest.mark.asyncio
async def test_fda_seed_waits_until_its_source_files_can_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stable = tmp_path / f"产品A{authorization_sources.FDA_SUFFIX}.docx"
    pending = tmp_path / f"产品B{authorization_sources.FDA_SUFFIX}.docx"
    unreadable_ledger = tmp_path / "授权书台帐-产品C-欧盟.docx"
    for source in (stable, pending, unreadable_ledger):
        source.touch()
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: tmp_path
    )
    clock = [100.0]
    monkeypatch.setattr(authorization, "monotonic", lambda: clock[0])

    def read_file(
        file: authorization_sources.AuthorizationSourceFile,
    ) -> authorization.AuthorizationWordTable:
        if file.source_path == unreadable_ledger or (
            file.source_path == pending and clock[0] == 100.0
        ):
            raise RuntimeError("Word unavailable")
        return authorization._legacy_authorization_table(
            "Company\n\x07Address\n\x07Reference\n\x07LOA\n\x07"
            "Submission\n\x07Sections\n\x07\n"
            "客户\n\x07地址\n\x07REF-1\n\x072026-01-01\n\x07"
            "2026-01-02\n\x073.2.S\n\x07\n"
        )

    monkeypatch.setattr(authorization, "_read_word_content", read_file)
    instance = _service()
    instance.fda_repo.has_entry_history = AsyncMock(return_value=False)
    instance.fda_repo.create_entries = AsyncMock()
    instance.fda_repo.lock_seed = AsyncMock()

    with pytest.raises(AppException) as failure:
        await instance.ensure_fda_seeded()
    assert failure.value.status_code == 503
    instance.fda_repo.create_entries.assert_not_awaited()
    instance.session.commit.assert_not_awaited()

    clock[0] += 30
    await instance.ensure_fda_seeded()
    instance.fda_repo.create_entries.assert_awaited_once()
    entries = instance.fda_repo.create_entries.await_args.args[0]
    assert {entry.product_name for entry in entries} == {"产品A", "产品B"}
    instance.session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_fda_source_failure_yields_to_history_committed_during_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instance = _service()
    instance.fda_repo.has_entry_history = AsyncMock(side_effect=[False, True])
    instance.fda_repo.list_entries = AsyncMock(return_value=[_entry()])
    instance.fda_repo.create_entries = AsyncMock()
    monkeypatch.setattr(
        authorization,
        "_get_authorization_content_index",
        lambda: SimpleNamespace(
            failed_categories={authorization_sources.AuthorizationSourceCategory.FDA},
            details={},
        ),
    )

    records = await instance.list_fda_entries(product_name="多拉菌素")

    assert [record.company_name for record in records] == ["客户公司"]
    instance.fda_repo.create_entries.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_fda_seed_writes_complete_source_once(
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    product = f"种子回归-{uuid4().hex}"
    monkeypatch.setattr(
        authorization,
        "_get_authorization_content_index",
        lambda: SimpleNamespace(
            details={
                product: schemas.AuthorizationProductDetail(
                    product_name=product,
                    fda_records=[
                        schemas.AuthorizationFdaRecord(sequence=1, company_name="客户")
                    ],
                )
            },
            failed_categories=set(),
        ),
    )
    initial_read_ready = asyncio.Barrier(2)
    checked_sessions: set[AsyncSession] = set()

    async def has_test_product_history(repository: AuthorizationFdaRepository) -> bool:
        session = repository.session
        entry_exists = (
            select(AuthorizationFdaEntry.id)
            .where(AuthorizationFdaEntry.product_name == product)
            .exists()
        )
        has_history = await session.scalar(select(entry_exists))
        if session not in checked_sessions:
            checked_sessions.add(session)
            assert not has_history
            await initial_read_ready.wait()
        return bool(has_history)

    monkeypatch.setattr(
        AuthorizationFdaRepository, "has_entry_history", has_test_product_history
    )

    async def seed() -> None:
        async with mirror_session_factory() as session:
            await authorization.AuthorizationLetterService(session).ensure_fda_seeded()

    try:
        await asyncio.wait_for(asyncio.gather(seed(), seed()), timeout=10)
        async with mirror_session_factory() as session:
            rows = await AuthorizationFdaRepository(session).list_entries(
                product_name=product
            )
            assert [row.company_name for row in rows] == ["客户"]
    finally:
        async with mirror_session_factory() as session:
            await session.execute(
                delete(AuthorizationFdaEntry).where(
                    AuthorizationFdaEntry.product_name == product
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_authorization_list_and_word_export_use_literal_keyword_filters(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    product = f"导出筛选-{uuid4().hex}"
    db_session.add_all(
        [
            AuthorizationFdaEntry(
                product_name=product, company_name="客户A", loa_date="LOA_1"
            ),
            AuthorizationFdaEntry(
                product_name=product, company_name="客户B", loa_date="LOAX1"
            ),
            AuthorizationLedgerMain(
                product_name=product,
                market_name="欧盟",
                authorization_file_name="授权A",
                quality_standard="STD_1",
                company_name="客户10%",
                status="已递交",
            ),
            AuthorizationLedgerMain(
                product_name=product,
                market_name="欧盟",
                authorization_file_name="授权B",
                quality_standard="STDX1",
                status="已递交",
            ),
            AuthorizationLedgerMain(
                product_name=product,
                market_name="欧盟",
                authorization_file_name="授权C",
                quality_standard="STD_1",
                status="待更新",
            ),
        ]
    )
    await db_session.flush()
    fda_render = Mock()
    ledger_render = Mock()
    monkeypatch.setattr(authorization, "render_fda_export", fda_render)
    monkeypatch.setattr(authorization, "render_market_export", ledger_render)
    service = authorization.AuthorizationLetterService(db_session)

    fda_filters = {"product_name": product, "keyword": "  loa_1  "}
    fda_records = await service.list_fda_entries(**fda_filters)
    assert [row.company_name for row in fda_records] == ["客户A"]
    await service.export_fda_entries(**fda_filters)
    assert fda_render.call_args.kwargs["records"] == fda_records
    by_product = await service.list_fda_entries(product_name=product, keyword=product)
    assert len(by_product) == 2

    ledger_filters = {
        "product_name": product,
        "market_name": "欧盟",
        "status": "已递交",
        "keyword": "  std_1  ",
    }
    ledger_records, summary = await service.list_grouped_ledger_mains(**ledger_filters)
    assert [row.authorization_file_name for row in ledger_records] == ["授权A"]
    assert summary.total_main_records == 1
    await service.export_ledger_entries(**ledger_filters)
    assert ledger_render.call_args.kwargs["records"] == ledger_records
    literal_percent, _ = await service.list_grouped_ledger_mains(
        product_name=product, keyword="%"
    )
    assert [row.authorization_file_name for row in literal_percent] == ["授权A"]


@pytest.mark.asyncio
async def test_authorization_grouped_ledger_crud_and_delete_guard() -> None:
    instance = _service()
    main_id = uuid4()
    update_id = uuid4()
    main = SimpleNamespace(id=main_id)
    update = SimpleNamespace(id=update_id, ledger_main_id=main_id, sort_order=1)
    instance._to_ledger_main_read = Mock(return_value=main)
    instance._to_ledger_update_read = Mock(return_value=update)
    instance.ledger_repo.create_main_entry = AsyncMock(return_value=main)
    instance.ledger_repo.create_update_entry = AsyncMock(return_value=update)
    instance.ledger_repo.get_main_by_id = AsyncMock(side_effect=[main, main])
    created = await instance.create_ledger_main(
        schemas.AuthorizationLedgerMainCreate(
            product_name="多拉菌素",
            authorization_file_name="LOA.docx",
            initial_update=schemas.AuthorizationLedgerUpdateCreate(handler="张三"),
        )
    )
    assert created is main
    instance.ledger_repo.get_main_by_id = AsyncMock(return_value=main)
    instance.ledger_repo.get_next_update_sort_order = AsyncMock(return_value=2)
    assert (
        await instance.create_ledger_update(
            main_id, schemas.AuthorizationLedgerUpdateCreate(handler="李四")
        )
    ) is update
    instance.ledger_repo.update_main_entry = AsyncMock(return_value=main)
    instance.ledger_repo.update_update_entry = AsyncMock(return_value=update)
    assert (
        await instance.update_ledger_main(
            main_id, schemas.AuthorizationLedgerMainUpdate(status="已递交")
        )
    ) is main
    instance.ledger_repo.get_update_for_write = AsyncMock(return_value=update)
    assert (
        await instance.update_ledger_update(
            update_id, schemas.AuthorizationLedgerUpdateUpdate(handler="王五")
        )
    ) is update

    instance.ledger_repo.count_active_updates = AsyncMock(return_value=1)
    with pytest.raises(AppException):
        await instance.delete_ledger_update(update_id)
    instance.ledger_repo.count_active_updates.return_value = 2
    instance.ledger_repo.soft_delete_update_entry = AsyncMock()
    await instance.delete_ledger_update(update_id)
    instance.ledger_repo.soft_delete_main_entry = AsyncMock()
    await instance.delete_ledger_main(main_id)
    instance.ledger_repo.get_main_by_id.return_value = None
    with pytest.raises(NotFoundException):
        await instance.delete_ledger_main(main_id)

    grouped = SimpleNamespace(
        product_name="多拉菌素",
        market_name="欧盟",
        status="已递交",
        updates=[SimpleNamespace(sort_order=1), SimpleNamespace(sort_order=2)],
    )
    grouped_read = SimpleNamespace(
        product_name="多拉菌素",
        market_name="欧盟",
        status="已递交",
        updates=[SimpleNamespace(sort_order=1), SimpleNamespace(sort_order=2)],
    )
    instance.ledger_repo.list_main_entries = AsyncMock(return_value=[grouped])
    instance._to_ledger_main_read = Mock(return_value=grouped_read)
    records, grouped_overview = await instance.list_grouped_ledger_mains()
    assert records == [grouped_read]
    assert grouped_overview.total_update_records == 2


@pytest.mark.asyncio
async def test_authorization_letter_and_supplementary_reply_file_workflows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    instance = _service()
    letter_dir = tmp_path / "letters"
    letter_dir.mkdir()
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: letter_dir)
    letter = SimpleNamespace(
        id=uuid4(),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        output_file_key="out.doc",
    )
    instance.repo.create = AsyncMock(return_value=letter)
    instance._to_response = Mock(return_value=letter)
    data = schemas.AuthorizationLetterCreate(
        product_name="多拉菌素",
        registration_number="国药准字H1",
        preparation_unit="丽珠",
        preparation_name="张三",
        administration_route="口服",
    )
    created = await instance.generate_letter(
        data, bytes.fromhex("d0cf11e0a1b11ae1"), "template.doc", {"甲方": "张三"}
    )
    assert created is letter
    assert (tmp_path / "letters").exists()
    instance.repo.get_by_id = AsyncMock(return_value=letter)
    assert await instance.get_letter(letter.id) is letter
    instance.repo.list_letters = AsyncMock(return_value=([letter], 1))
    instance._to_list_item = Mock(return_value=letter)
    listed, total = await instance.list_letters(product_name="多拉菌素")
    assert listed == [letter]
    assert total == 1
    instance.repo.soft_delete = AsyncMock()
    await instance.delete_letter(letter.id)

    reply_module = __import__(
        "app.modules.registration.reply_generator",
        fromlist=["parse_cde_notice", "generate_reply_document"],
    )
    monkeypatch.setattr(
        reply_module,
        "parse_cde_notice",
        lambda _data: {
            "metadata": {"drug_name": "多拉菌素", "company_name": "丽珠"},
            "questions": [{"question": "补充资料"}],
        },
    )
    monkeypatch.setattr(
        reply_module, "generate_reply_document", lambda *_args: b"reply"
    )
    reply_service = authorization.SupplementaryReplyService.__new__(
        authorization.SupplementaryReplyService
    )
    reply_service.session = SimpleNamespace(commit=AsyncMock())
    reply = SimpleNamespace(
        id=uuid4(),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        output_file_key="reply.docx",
    )
    reply_service.repo = SimpleNamespace(create=AsyncMock(return_value=reply))
    reply_service._to_response = Mock(return_value=reply)
    reply_dir = tmp_path / "replies"
    reply_dir.mkdir()
    monkeypatch.setattr(authorization, "_get_reply_upload_dir", lambda: reply_dir)
    generated = await reply_service.generate_reply(
        b"notice", "notice.pdf", b"template", "template.docx"
    )
    assert generated is reply
    assert (tmp_path / "replies").exists()
    reply_service.repo.get_by_id = AsyncMock(return_value=reply)
    assert await reply_service.get_reply(reply.id) is reply
    reply_service.repo.list_replies = AsyncMock(return_value=([reply], 1))
    reply_service._to_list_item = Mock(return_value=reply)
    replies, total = await reply_service.list_replies(drug_name="多拉菌素")
    assert replies == [reply]
    assert total == 1
    reply_service.repo.soft_delete = AsyncMock()
    await reply_service.delete_reply(reply.id)
