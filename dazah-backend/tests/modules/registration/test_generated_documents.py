from __future__ import annotations

import asyncio
import builtins
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration import (
    reference_standard_generator,
    reply_generator,
    schemas,
)
from app.modules.registration.models import (
    AuthorizationLetter,
    ReferenceStandard,
    SupplementaryReply,
)
from app.modules.registration.service import (
    authorization,
    document_files,
    reference_standard,
)
from app.modules.registration.service.document_files import store_document_files

_LETTER_URL = "/api/v1/registration/authorization-letters"
_LETTER_FORM = {
    "product_name": "产品",
    "registration_number": "REG-1",
    "preparation_unit": "单位",
    "preparation_name": "制剂",
    "administration_route": "口服",
}
_DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
_BINARY_DOC = bytes.fromhex("d0cf11e0a1b11ae1")


def _word_template() -> bytes:
    template = Document()
    template.add_paragraph("旧客户")
    result = BytesIO()
    template.save(result)
    return result.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize("upload_suffix", [".doc", ".docx"])
async def test_authorization_generation_delivers_docx(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    upload_suffix: str,
) -> None:
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: tmp_path)
    template = _word_template()
    generated = await client.post(
        f"{_LETTER_URL}/generate",
        data={**_LETTER_FORM, "replacements": '[{"old":"旧客户","new":"新客户"}]'},
        files={"template": (f"template{upload_suffix}", template, _DOCX_MEDIA_TYPE)},
    )
    assert generated.status_code == 201, generated.text
    record_id = UUID(generated.json()["data"]["id"])
    record = await db_session.get(AuthorizationLetter, record_id)
    assert record is not None
    try:
        filename = "授权书-产品-单位.docx"
        assert generated.json()["data"]["output_file_name"] == filename
        detail = await client.get(f"{_LETTER_URL}/{record_id}")
        assert detail.json()["data"]["output_file_name"] == filename
        assert record.template_file_name == f"template{upload_suffix}"
        assert record.output_file_key.endswith(".docx")
        assert record.template_file_key.endswith("_template.docx")
        assert (tmp_path / record.template_file_key).read_bytes() == template

        download = await client.get(f"{_LETTER_URL}/{record_id}/download")
        assert download.status_code == 200
        assert download.headers["content-type"] == _DOCX_MEDIA_TYPE
        assert quote(filename) in download.headers["content-disposition"]
        document = Document(BytesIO(download.content))
        assert [paragraph.text for paragraph in document.paragraphs] == ["新客户"]
    finally:
        await db_session.delete(record)
        await db_session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("parts", "replacement"),
    [
        (("{{客户}}",), ' <甲方 & "乙方"> '),
        (("{{客", "户}}"), "新客户"),
    ],
    ids=["xml-characters", "split-placeholder"],
)
async def test_authorization_generation_replaces_word_text_and_preserves_runs(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    parts: tuple[str, ...],
    replacement: str,
) -> None:
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: tmp_path)
    document = Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("客户：").italic = True
    for part in parts:
        paragraph.add_run(part).bold = True
    paragraph.add_run("（确认）").underline = True
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "{{客户}} / {{客户}}"
    cell = table.cell(0, 1).paragraphs[0]
    cell.add_run("{{客").add_tab()
    cell.add_run("户}}")
    linked = document.add_paragraph("{{客")
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("w:anchor"), "reference")
    linked._p.append(hyperlink)
    for text in ("户}} / {{客", "户}}"):
        hyperlink.append(linked.add_run(text)._r)
    document.sections[0].header.paragraphs[0].text = "页眉 {{客户}}"
    template = BytesIO()
    document.save(template)

    generated = await client.post(
        f"{_LETTER_URL}/generate",
        data={
            **_LETTER_FORM,
            "replacements": json.dumps([{"old": "{{客户}}", "new": replacement}]),
        },
        files={"template": ("template.docx", template.getvalue(), _DOCX_MEDIA_TYPE)},
    )
    assert generated.status_code == 201, generated.text
    record_id = UUID(generated.json()["data"]["id"])
    record = await db_session.get(AuthorizationLetter, record_id)
    assert record is not None
    try:
        download = await client.get(f"{_LETTER_URL}/{record_id}/download")
        assert download.status_code == 200
        result = Document(BytesIO(download.content))
        paragraph = result.paragraphs[0]
        assert paragraph.text == f"客户：{replacement}（确认）"
        assert paragraph.runs[0].italic
        assert paragraph.runs[1].text == replacement and paragraph.runs[1].bold
        if replacement.startswith(" "):
            node = paragraph.runs[1]._r.find(qn("w:t"))
            assert node is not None and node.get(qn("xml:space")) == "preserve"
        assert paragraph.runs[-1].underline
        assert result.tables[0].cell(0, 0).text == f"{replacement} / {replacement}"
        assert result.tables[0].cell(0, 1).text == "{{客\t户}}"
        (link,) = result.paragraphs[1].hyperlinks
        assert result.paragraphs[1].text == f"{{{{客户}}}} / {replacement}"
        assert link.fragment == "reference"
        assert result.sections[0].header.paragraphs[0].text == "页眉 {{客户}}"
    finally:
        await db_session.delete(record)
        await db_session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rules", [[{"old": "", "new": "X"}], [{"old": "旧客户", "new": 1}]],
)
async def test_authorization_rejects_invalid_word_replacement_rules(
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rules: list[dict[str, object]],
) -> None:
    storage = tmp_path / "documents"
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: storage)
    response = await client.post(
        f"{_LETTER_URL}/generate",
        data={**_LETTER_FORM, "replacements": json.dumps(rules)},
        files={"template": ("template.docx", _word_template(), _DOCX_MEDIA_TYPE)},
    )
    assert response.status_code == 422
    assert response.json()["code"] == 422
    assert not storage.exists()


@pytest.mark.asyncio
async def test_authorization_rejects_incompatible_legacy_replacements(
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = tmp_path / "documents"
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: storage)
    response = await client.post(
        f"{_LETTER_URL}/generate",
        data={**_LETTER_FORM, "replacements": '[{"old":"A","new":"Long"}]'},
        files={"template": ("template.doc", _BINARY_DOC, "application/msword")},
    )
    assert response.status_code == 422
    assert response.json() == {
        "code": 422, "message": "无法使用该 Word 模板和替换规则生成授权书",
    }
    assert not storage.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("valid_package", [True, False])
async def test_historical_authorization_download_checks_the_delivered_format(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    valid_package: bool,
) -> None:
    monkeypatch.setattr(authorization, "_get_upload_dir", lambda: tmp_path)
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(
        document_files, "temporary_export_path",
        partial(document_files.temporary_export_path, parent=staging),
    )
    record = AuthorizationLetter(
        **_LETTER_FORM,
        api_company="原料药厂",
        template_file_key="history_template.doc",
        template_file_name="history.doc",
        output_file_key="history.doc",
        output_file_name="历史授权书.doc",
    )
    original = tmp_path / "history.doc"
    content = _word_template() if valid_package else b"PK\x03\x04broken package"
    original.write_bytes(content)
    db_session.add(record)
    await db_session.commit()
    try:
        endpoint = f"{_LETTER_URL}/{record.id}/download"
        download = await client.get(endpoint)
        if valid_package:
            assert download.status_code == 200
            assert download.content == content
            assert download.headers["content-type"] == _DOCX_MEDIA_TYPE
            assert quote("历史授权书.docx") in download.headers["content-disposition"]
            resumed = await client.get(endpoint, headers={
                "Range": "bytes=2-",
                "If-Range": download.headers["etag"],
            })
            assert resumed.status_code == 206
            assert resumed.headers["content-type"] == _DOCX_MEDIA_TYPE
            assert resumed.content == content[2:]
        else:
            assert download.status_code == 503
            assert download.json() == {
                "code": 503, "message": "生成文件暂不可用，请稍后重试",
            }
        await db_session.refresh(record)
        assert record.output_file_key == "history.doc"
        assert record.output_file_name == "历史授权书.doc"
        assert original.read_bytes() == content
        assert list(staging.iterdir()) == []
    finally:
        await db_session.delete(record)
        await db_session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "document", ["letter", "reply", "reply_with_template", "standard"]
)
@pytest.mark.parametrize(
    "outcome", ["success", "write", "flush", "cancel", "rejected", "unknown"]
)
async def test_generated_document_storage(
    document: str,
    outcome: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Mock(spec=AsyncSession)
    failure: BaseException | None = None
    storage = tmp_path / "documents"
    storage.mkdir()

    if document == "letter":
        monkeypatch.setattr(authorization, "_get_upload_dir", lambda: storage)
        service = authorization.AuthorizationLetterService(session)
        generate = service.generate_letter(
            schemas.AuthorizationLetterCreate(
                product_name="产品",
                registration_number="REG-1",
                preparation_unit="单位",
                preparation_name="制剂",
                administration_route="口服",
            ),
            _BINARY_DOC,
            "template.doc",
        )
        contents = {"template_file_key": _BINARY_DOC, "output_file_key": _BINARY_DOC}
    elif document in {"reply", "reply_with_template"}:
        monkeypatch.setattr(authorization, "_get_reply_upload_dir", lambda: storage)
        monkeypatch.setattr(
            reply_generator,
            "parse_cde_notice",
            Mock(return_value={"metadata": {"drug_name": "产品"}, "questions": []}),
        )
        monkeypatch.setattr(
            reply_generator, "generate_reply_document", Mock(return_value=b"output")
        )
        service = authorization.SupplementaryReplyService(session)
        contents = {"notice_file_key": b"notice", "output_file_key": b"output"}
        if document == "reply_with_template":
            contents["template_file_key"] = b"template"
            generate = service.generate_reply(
                b"notice", "notice.pdf", b"template", "template.docx"
            )
        else:
            generate = service.generate_reply(b"notice", "notice.pdf")
    else:
        monkeypatch.setattr(reference_standard, "_get_upload_dir", lambda: storage)
        monkeypatch.setattr(
            reference_standard, "_load_template", Mock(return_value=b"template")
        )
        monkeypatch.setattr(
            reference_standard_generator,
            "generate_reference_standard_document",
            Mock(return_value=b"output"),
        )
        service = reference_standard.ReferenceStandardService(session)
        generate = service.generate_document(b"coa", "coa.pdf", "产品")
        contents = {"coa_file_key": b"coa", "output_file_key": b"output"}

    existing = storage / "existing.doc"
    existing.write_bytes(b"existing")
    if outcome == "write":
        write_failure = OSError("disk full")
        failure = write_failure
        original_open = Path.open
        writes = 0

        @contextmanager
        def open_with_failure(path, mode, *args, **kwargs):
            nonlocal writes
            with original_open(path, mode, *args, **kwargs) as stream:
                if path.parent == storage and ("w" in mode or "x" in mode):
                    writes += 1
                    if writes == 2:
                        stream.write(b"partial")
                        yield Mock(write=Mock(side_effect=write_failure))
                        return
                yield stream

        monkeypatch.setattr(Path, "open", open_with_failure)
    elif outcome == "flush":
        failure = RuntimeError("flush failed")
        session.flush.side_effect = failure
    elif outcome == "cancel":
        failure = asyncio.CancelledError()
        session.flush.side_effect = failure
    elif outcome == "rejected":
        failure = IntegrityError(None, None, ValueError())
        session.commit.side_effect = failure
    elif outcome == "unknown":
        failure = ConnectionResetError()
        session.commit.side_effect = failure

    def add_defaults(record):
        record.id = uuid4()
        record.created_at = datetime.now(UTC)
        record.updated_at = record.created_at

    session.add.side_effect = add_defaults

    if failure is None:
        response = await generate
        record = session.add.call_args.args[0]
        assert response.id == record.id
    else:
        with pytest.raises(type(failure)) as caught:
            await generate
        assert caught.value is failure

    if outcome in {"success", "unknown"}:
        record = session.add.call_args.args[0]
        for key, content in contents.items():
            assert (storage / getattr(record, key)).read_bytes() == content
        assert len(list(storage.iterdir())) == len(contents) + 1
    else:
        assert list(storage.iterdir()) == [existing]

    assert existing.read_bytes() == b"existing"
    if outcome in {"success", "rejected", "unknown"}:
        session.commit.assert_awaited_once()
    else:
        session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_generated_document_duplicate_key_keeps_existing_file(
    tmp_path: Path,
) -> None:
    session = Mock(spec=AsyncSession)
    new_file = tmp_path / "new.doc"
    existing_file = tmp_path / "existing.doc"
    existing_file.write_bytes(b"existing")

    with pytest.raises(FileExistsError):
        async with store_document_files(session) as write_file:
            write_file(new_file, b"new")
            write_file(existing_file, b"replacement")

    assert not new_file.exists()
    assert existing_file.read_bytes() == b"existing"
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "family", ["authorization-letters", "supplementary-replies", "reference-standards"]
)
@pytest.mark.parametrize(
    "outcome", ["success", "missing", "directory", "removed", "replaced", "unreadable"],
)
async def test_generated_document_route_persists_download(
    family: str,
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(
        document_files, "temporary_export_path",
        partial(document_files.temporary_export_path, parent=staging),
    )
    generated_content = b"download"
    replaced_content = b"updated file"
    if family == "authorization-letters":
        monkeypatch.setattr(authorization, "_get_upload_dir", lambda: tmp_path)
        model = AuthorizationLetter
        form = _LETTER_FORM
        generated_content = _BINARY_DOC + generated_content
        replaced_content = _BINARY_DOC + replaced_content
        files = {"template": ("template.doc", generated_content, "application/msword")}
        download_name = "授权书-产品-单位.doc"
        media_type = "application/msword"
        file_resource = "授权书文件"
    else:
        form = {"drug_name": "产品"}
        media_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        pdf = ("upload.pdf", b"%PDF-1.7", "application/pdf")
        if family == "supplementary-replies":
            monkeypatch.setattr(
                authorization, "_get_reply_upload_dir", lambda: tmp_path
            )
            monkeypatch.setattr(
                reply_generator,
                "parse_cde_notice",
                Mock(return_value={"metadata": {}, "questions": []}),
            )
            monkeypatch.setattr(
                reply_generator,
                "generate_reply_document",
                Mock(return_value=b"download"),
            )
            model = SupplementaryReply
            files = {"notice": pdf}
            download_name = "发补回复-产品.docx"
            file_resource = "发补回复文件"
        else:
            monkeypatch.setattr(reference_standard, "_get_upload_dir", lambda: tmp_path)
            monkeypatch.setattr(
                reference_standard, "_load_template", Mock(return_value=b"template")
            )
            monkeypatch.setattr(
                reference_standard_generator,
                "generate_reference_standard_document",
                Mock(return_value=b"download"),
            )
            model = ReferenceStandard
            files = {"coa": pdf}
            download_name = "对照物质说明表-产品.docx"
            file_resource = "说明表文件"

    base_url = f"/api/v1/registration/{family}"
    created = await client.post(f"{base_url}/generate", data=form, files=files)
    assert created.status_code == 201, created.text
    body = created.json()["data"]
    record_id = UUID(body["id"])
    record = await db_session.get(model, record_id)
    assert record is not None
    try:
        assert body["output_file_name"] == download_name
        endpoint = f"{base_url}/{record_id}/download"
        output = tmp_path / record.output_file_key
        assert output.read_bytes() == generated_content
        transport = client._transport
        assert isinstance(transport, ASGITransport)
        stat_file = Path.stat
        open_file = builtins.open
        changed = False

        def change_after_stat(path: Path, *, follow_symlinks: bool = True):
            nonlocal changed
            result = stat_file(path, follow_symlinks=follow_symlinks)
            if not changed and path == output:
                changed = True
                if outcome == "removed":
                    output.unlink()
                else:
                    replacement = tmp_path / "replacement.doc"
                    replacement.write_bytes(replaced_content)
                    replacement.replace(output)
            return result

        def refuse_read(path, mode="r", *args, **kwargs):
            if isinstance(path, (str, Path)) and Path(path) == output and mode == "rb":
                raise PermissionError(13, "synthetic file read failure", str(path))
            return open_file(path, mode, *args, **kwargs)

        with monkeypatch.context() as injected:
            injected.setattr(transport, "raise_app_exceptions", False)
            if outcome in {"missing", "directory"}:
                output.unlink()
                if outcome == "directory":
                    output.mkdir()
            elif outcome in {"removed", "replaced"}:
                injected.setattr(Path, "stat", change_after_stat)
            elif outcome == "unreadable":
                injected.setattr(builtins, "open", refuse_read)
            downloaded = await client.get(endpoint)

        if outcome in {"missing", "directory"}:
            assert downloaded.status_code == 404
            assert downloaded.json() == {
                "code": 404, "message": f"{file_resource}不存在",
            }
        elif outcome in {"removed", "replaced", "unreadable"}:
            assert downloaded.status_code == 503
            assert downloaded.json() == {
                "code": 503, "message": "生成文件暂不可用，请稍后重试",
            }
        if outcome in {"missing", "removed", "directory"}:
            if outcome == "directory":
                output.rmdir()
            output.write_bytes(generated_content)
        if outcome != "success":
            downloaded = await client.get(endpoint)
        expected_content = (
            replaced_content if outcome == "replaced" else generated_content
        )
        assert downloaded.status_code == 200
        assert downloaded.headers["content-type"] == media_type
        assert quote(download_name) in downloaded.headers["content-disposition"]
        assert downloaded.content == expected_content
        assert output.read_bytes() == expected_content
        assert downloaded.headers["etag"] == f'"{sha256(expected_content).hexdigest()}"'
        partial_result = await client.get(endpoint, headers={
            "Range": "bytes=0-2", "If-Range": downloaded.headers["etag"],
        })
        assert partial_result.status_code == 206
        assert partial_result.content == expected_content[:3]
        expected_range = f"bytes 0-2/{len(expected_content)}"
        assert partial_result.headers["content-range"] == expected_range
        assert list(staging.iterdir()) == []
    finally:
        await db_session.delete(record)
        await db_session.commit()
