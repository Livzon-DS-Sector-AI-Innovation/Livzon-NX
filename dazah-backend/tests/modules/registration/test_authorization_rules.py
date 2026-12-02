import io
import os
import shutil
import subprocess
import sys
import zipfile
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as _SimpleNamespace
from typing import Any

import pytest
from docx import Document

from app.modules.registration.service import authorization as service
from app.modules.registration.service import authorization_sources, document_files

SimpleNamespace: Any = _SimpleNamespace


def _word_table(*rows: list[str], prefix: str = "", trailing: str = "") -> str:
    body = "".join("\n\x07".join(row) + "\n\x07\n" for row in rows)
    return f"{prefix}{body}{trailing}"


def _word_script_input(command: list[str]) -> Path:
    open_arguments = command[-1].split("$word.Documents.Open('", 1)[1]
    quoted_path = open_arguments.split("', $false", 1)[0]
    return Path(quoted_path.replace("''", "'"))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("  A\x07  B\n C ", "A B C"),
        ("", ""),
        ("  单行  ", "单行"),
    ],
)
def test_normalize_inline_text(value: str, expected: str) -> None:
    assert service._normalize_inline_text(value) == expected


def test_line_row_and_remark_normalization() -> None:
    assert service._normalize_lines(" 第一行 \n\n 第二行 ") == ["第一行", "第二行"]
    assert service._fit_row(["A", "B", "C", "D"], 3) == ["A", "B", "C D"]
    assert service._fit_row(["A"], 3) == ["A", "", ""]
    assert service._merge_remark(None, "新增说明") == "新增说明"
    assert service._merge_remark("—", "新增说明") == "新增说明"
    assert service._merge_remark("已有", "") == "已有"
    assert service._merge_remark("已有", "新增") == "已有 新增"
    assert service._is_generic_trailing_note("注明：收回授权时需归档") is True


@pytest.mark.parametrize(
    ("relative", "product", "market", "category"),
    [
        (
            "阿魏酸钠-list-of-authorized-parties-to-incorporate-by-reference.docx",
            "阿魏酸钠",
            "FDA",
            "FDA 引用授权名单",
        ),
        ("授权书台帐-艾普拉唑-欧盟.docx", "艾普拉唑", "欧盟", "授权书台账"),
        (
            "盐酸伊托必利授权客户明细/客户-登记-日本.docx",
            "盐酸伊托必利",
            "日本",
            "授权客户明细",
        ),
        ("普通产品/资料.docx", "普通产品", None, "产品授权资料"),
    ],
)
def test_extract_material_metadata(
    tmp_path: Path,
    relative: str,
    product: str,
    market: str | None,
    category: str,
) -> None:
    source_root = tmp_path / "授权资料"
    file_path = source_root / relative

    source = authorization_sources.classify_authorization_source(file_path, source_root)
    assert (source.product_name, source.market_name, source.category) == (
        product,
        market,
        category,
    )
    assert len(service._slugify_material_id(relative)) == 32
    assert service._powershell_quote("a'b") == "a''b"


def test_parse_word_table_preserves_prefix_rows_and_trailing_lines() -> None:
    raw = _word_table(
        ["序号", "公司", "日期"],
        ["1", "客户A", "2026-08-20"],
        prefix="授权名单\n",
        trailing="备注说明",
    )

    prefix, rows, trailing = service._parse_word_table(raw)

    assert prefix == ["授权名单"]
    assert rows == [["序号", "公司", "日期"], ["1", "客户A", "2026-08-20"]]
    assert trailing == ["备注说明"]


def test_parse_fda_records_inherits_merged_cells_and_filters_generic_note() -> None:
    raw = _word_table(
        ["No.", "Company", "Address", "Reference", "LOA", "Submission", "Sections"],
        ["1", "客户A", "地址A", "REF-1", "2026-01-01", "2026-01-02", "3.2.S"],
        ["2", " ", " ", " ", "2026-02-01", "2026-02-02", "3.2.P"],
        trailing="注明：收回授权时需归档\n有效备注",
    )

    records, note = service._parse_fda_records(service._legacy_authorization_table(raw))

    assert len(records) == 2
    assert records[1].company_name == "客户A"
    assert records[1].reference_number == "REF-1"
    assert records[1].referenced_sections == "3.2.P"
    assert note == "有效备注"


def test_parse_fda_records_handles_empty_and_short_merged_rows() -> None:
    empty_table = service._legacy_authorization_table("无表格")
    assert service._parse_fda_records(empty_table) == ([], None)
    raw = _word_table(
        ["Company", "Address", "Reference", "LOA", "Submission", "Sections"],
        ["客户A", "地址A", "REF-1", "2026-01-01", "2026-01-02", "3.2.S"],
        [" ", "2026-02-01", "2026-02-02", "3.2.P"],
        [" ", "REF-2", "2026-03-01", "2026-03-02", "3.2.A"],
    )

    records, _ = service._parse_fda_records(service._legacy_authorization_table(raw))

    assert len(records) == 3
    assert records[-1].reference_number == "REF-2"


def test_parse_ledger_records_splits_country_and_merges_explanation_rows() -> None:
    raw = _word_table(
        [
            "序号",
            "授权文件",
            "标准",
            "公司/国家",
            "客户编码",
            "用途",
            "日期",
            "经办人",
            "备注",
        ],
        [
            "1",
            "授权书A",
            "USP",
            "客户A / 中国",
            "C001",
            "注册",
            "2026-01-01",
            "张三",
            "首次递交",
        ],
        ["更新日期", "2026-02-01"],
        trailing="附加说明\n注明：收回授权时需归档",
    )

    table = service._legacy_authorization_table(raw)
    records, note = service._parse_ledger_records(table)

    assert len(records) == 1
    assert records[0].company_name == "客户A"
    assert records[0].country == "中国"
    assert records[0].remarks == "首次递交 更新日期 2026-02-01"
    assert note == "附加说明"
    assert service._split_company_and_country("") == (None, None)
    assert service._split_company_and_country("仅公司") == ("仅公司", None)


def test_scan_materials_builds_stable_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root = tmp_path / "授权资料"
    source_root.mkdir()
    fda = source_root / f"阿魏酸钠{authorization_sources.FDA_SUFFIX}.docx"
    ledger = source_root / "授权书台帐-阿魏酸钠-欧盟.docx"
    skipped = source_root / "~$temp.docx"
    for path in (fda, ledger, skipped):
        path.write_bytes(b"doc")
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source_root
    )

    materials, summary = service._scan_authorization_materials()

    assert [item.file_name for item in materials] == [fda.name, ledger.name]
    assert summary.total_products == 1
    assert summary.total_files == 2
    assert summary.fda_products == 1
    assert summary.fda_files == 1


def test_material_classification_respects_the_configured_source_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "历史授权客户明细备份" / "sources"
    source.mkdir(parents=True)
    plain = source / "客户-登记-日本.docx"
    plain.touch()
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source
    )

    (material,), _ = service._scan_authorization_materials()

    assert (material.product_name, material.market_name, material.category) == (
        plain.stem,
        None,
        "产品授权资料",
    )


def test_snapshot_changes_for_source_files_but_ignores_word_owner_files(
    tmp_path: Path,
) -> None:
    source = tmp_path / "授权书台帐-多拉菌素-博茨瓦纳.docx"
    source.touch()
    initial = authorization_sources.scan_authorization_source_files(tmp_path)

    (tmp_path / "~$授权书台帐-多拉菌素-博茨瓦纳.docx").write_bytes(b"word owner")
    with_owner_file = authorization_sources.scan_authorization_source_files(tmp_path)
    assert with_owner_file == initial

    source.write_bytes(b"updated")
    updated = authorization_sources.scan_authorization_source_files(tmp_path)
    assert updated != initial


def test_source_scan_distinguishes_a_missing_root_from_an_unavailable_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = authorization_sources.scan_authorization_source_files(
        tmp_path / "missing"
    )
    assert missing.root_missing
    assert not missing.failed_categories

    resolve = Path.resolve

    def unavailable_root(path: Path, strict: bool = False) -> Path:
        if path == tmp_path:
            raise PermissionError("synthetic source root failure")
        return resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", unavailable_root)
    unavailable = authorization_sources.scan_authorization_source_files(tmp_path)

    assert not unavailable.root_missing
    assert not unavailable.files
    assert unavailable.failed_categories == frozenset(
        authorization_sources.AuthorizationSourceCategory
    )


def test_authorization_index_scans_source_files_once_per_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: tmp_path
    )
    observed_roots: list[Path] = []
    scan_files = service.scan_authorization_source_files

    def observed_scan(
        source_root: Path,
    ) -> authorization_sources.AuthorizationSourceScan:
        observed_roots.append(source_root)
        return scan_files(source_root)

    monkeypatch.setattr(service, "scan_authorization_source_files", observed_scan)
    service._get_authorization_content_index()
    assert observed_roots == [tmp_path.absolute()]

    service._get_authorization_content_index()
    assert observed_roots == [tmp_path.absolute()] * 2


def test_docx_authorization_index_preserves_table_columns_without_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fda = Document()
    fda.add_paragraph("FDA 名册标题")
    fda_table = fda.add_table(rows=3, cols=7)
    fda_rows = (
        ("No.", "Company", "Address", "Reference", "LOA", "Submission", "Sections"),
        ("1", "客户A", "地址A", "REF-1", "2026-01-01", "2026-01-02", "3.2.S"),
        ("2", "", "", "", "2026-02-01", "2026-02-02", ""),
    )
    for row, values in zip(fda_table.rows, fda_rows, strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    for column in (1, 2, 3):
        fda_table.cell(1, column).merge(fda_table.cell(2, column))
    fda_source = tmp_path / f"产品A{authorization_sources.FDA_SUFFIX}.docx"
    fda.save(str(fda_source))

    ledger = Document()
    ledger_table = ledger.add_table(rows=3, cols=9)
    ledger_rows = (
        (
            "序号",
            "授权文件",
            "标准",
            "公司/国家",
            "编码",
            "用途",
            "日期",
            "经办人",
            "备注",
        ),
        ("1", "授权文件", "", "客户B / 德国", "C002", "", "2026-02-01", "", "已递交"),
    )
    for row, values in zip(ledger_table.rows[:2], ledger_rows, strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    ledger_table.cell(2, 0).merge(ledger_table.cell(2, 8)).text = "更新日期 2026-02-03"
    ledger.add_paragraph("补充备注")
    ledger.save(str(tmp_path / "授权书台帐-产品A-欧盟.docx"))

    def word_unavailable(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("Word is unavailable")

    monkeypatch.setattr(service.subprocess, "run", word_unavailable)
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: tmp_path
    )
    index = service._get_authorization_content_index()

    assert index.failed_categories == set()
    detail = index.details["产品A"]
    assert len(detail.fda_records) == 2
    second_fda = detail.fda_records[1]
    assert second_fda.company_name == "客户A"
    assert second_fda.address == "地址A"
    assert second_fda.reference_number == "REF-1"
    assert second_fda.loa_date == "2026-02-01"
    assert second_fda.submission_date == "2026-02-02"
    assert second_fda.referenced_sections is None
    (market,) = detail.ledger_records
    assert market.quality_standard is None
    assert (market.company_name, market.country) == ("客户B", "德国")
    assert market.authorization_date == "2026-02-01"
    assert market.handler is None
    assert market.remarks == "已递交 更新日期 2026-02-03 补充备注"


@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("soffice") is None,
    reason="Legacy Word conversion requires LibreOffice on a non-Windows host",
)
def test_legacy_doc_authorization_index_uses_available_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root = tmp_path / "sources"
    source_root.mkdir()
    stem = f"产品A{authorization_sources.FDA_SUFFIX}"
    fixture = tmp_path / f"{stem}.docx"
    template = Document()
    template.add_paragraph("FDA 名册")
    table = template.add_table(rows=2, cols=6)
    values = (
        ("Company", "Address", "Reference", "LOA", "Submission", "Sections"),
        ("客户A", "地址A", "REF-1", "2026-01-01", "2026-01-02", "3.2.S"),
    )
    for row, row_values in zip(table.rows, values, strict=True):
        for cell, value in zip(row.cells, row_values, strict=True):
            cell.text = value
    template.add_paragraph("附注")
    template.save(str(fixture))
    subprocess.run(
        [
            "soffice",
            "--headless",
            f"-env:UserInstallation={(tmp_path / 'fixture-office-profile').as_uri()}",
            "--convert-to",
            "doc:MS Word 97",
            "--outdir",
            str(source_root),
            str(fixture),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    legacy = source_root / f"{stem}.doc"
    assert legacy.read_bytes().startswith(bytes.fromhex("d0cf11e0a1b11ae1"))
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source_root
    )

    index = service._get_authorization_content_index()

    assert index.failed_categories == set()
    (record,) = index.details["产品A"].fda_records
    assert (record.company_name, record.reference_number) == ("客户A", "REF-1")
    assert list(source_root.iterdir()) == [legacy]


def test_native_fda_source_without_table_remains_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = Document()
    document.add_paragraph("缺少表格的授权名册")
    document.save(str(tmp_path / f"产品A{authorization_sources.FDA_SUFFIX}.docx"))
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: tmp_path
    )

    index = service._get_authorization_content_index()

    assert index.overview.total_files == 1
    assert index.overview.total_records == 0
    assert index.failed_categories == {
        authorization_sources.AuthorizationSourceCategory.FDA
    }


def test_docx_parser_reads_the_verified_copy_when_source_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = tmp_path / "selected.docx"
    replacement = tmp_path / "updated.docx"
    for path, value in ((original, "扫描版本"), (replacement, "更新版本")):
        document = Document()
        document.add_table(rows=1, cols=1).cell(0, 0).text = value
        package_bytes = io.BytesIO()
        document.save(package_bytes)
        # Store both packages at the same length regardless of compression.
        with (
            zipfile.ZipFile(package_bytes) as package,
            zipfile.ZipFile(path, "w") as out,
        ):
            for member in package.namelist():
                out.writestr(member, package.read(member))
    metadata = original.stat()
    os.utime(replacement, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
    monkeypatch.setattr(
        document_files, "_file_change_marker_ns", lambda stat: stat.st_mtime_ns,
    )
    selected = authorization_sources.inspect_authorization_source_file(
        original, tmp_path.resolve(),
    )
    assert selected is not None
    read_docx = service.read_authorization_docx
    opened_paths: list[Path] = []

    def replace_during_parse(path: Path) -> service.AuthorizationWordTable:
        if not opened_paths:
            replacement.replace(original)
        opened_paths.append(path)
        return read_docx(path)

    monkeypatch.setattr(service, "read_authorization_docx", replace_during_parse)
    first = service._read_word_content(selected)
    assert first.rows == [["扫描版本"]]
    assert service._read_word_content(selected) is first
    fresh = authorization_sources.inspect_authorization_source_file(
        original, tmp_path.resolve(),
    )
    assert fresh is not None
    assert fresh.snapshot.modified_ns == selected.snapshot.modified_ns
    assert fresh.snapshot.changed_ns == selected.snapshot.changed_ns
    assert fresh.snapshot.size_bytes == selected.snapshot.size_bytes
    assert fresh.snapshot.file_id != selected.snapshot.file_id
    assert service._read_word_content(fresh).rows == [["更新版本"]]
    assert len(opened_paths) == 2
    assert all(path != original and not path.exists() for path in opened_paths)


def test_docx_index_releases_its_staged_copy_when_the_package_is_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    sources = tmp_path / "sources"
    sources.mkdir()
    staging = tmp_path / "staging"
    staging.mkdir()
    broken = sources / f"产品A{authorization_sources.FDA_SUFFIX}.docx"
    with zipfile.ZipFile(broken, "w") as package:
        package.writestr("word/document.xml", "<document />")
    monkeypatch.setattr(
        service, "TemporaryDirectory", partial(TemporaryDirectory, dir=staging),
    )
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: sources,
    )

    result = service._get_authorization_content_index()

    assert result.failed_categories == {
        authorization_sources.AuthorizationSourceCategory.FDA,
    }
    assert result.overview.total_files == 1
    assert result.overview.fda_records == 0
    assert list(staging.iterdir()) == []


def test_authorization_index_refreshes_after_size_change_at_same_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: tmp_path
    )
    suffix = ".doc" if sys.platform == "win32" else ".rtf"
    source_file = tmp_path / f"多拉菌素{authorization_sources.FDA_SUFFIX}{suffix}"
    source_file.write_text("旧", encoding="utf-8")
    metadata = source_file.stat()
    read_companies = []
    staged_inputs: list[Path] = []

    def read_word(command: list[str], **_kwargs: object) -> SimpleNamespace:
        staged_file = _word_script_input(command)
        staged_inputs.append(staged_file)
        company = staged_file.read_text(encoding="utf-8")
        read_companies.append(company)
        return SimpleNamespace(
            returncode=0,
            stdout=_word_table(
                ["Company", "Address", "Reference", "LOA", "Submission", "Sections"],
                [company, "地址", "REF-1", "2026-01-01", "2026-01-02", "3.2.S"],
            ),
            stderr="",
        )

    monkeypatch.setattr(service.subprocess, "run", read_word)
    first = service._get_authorization_content_index().details["多拉菌素"]
    assert first.fda_records[0].company_name == "旧"

    source_file.write_text("客户更新", encoding="utf-8")
    os.utime(source_file, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
    assert source_file.stat().st_mtime_ns == metadata.st_mtime_ns

    updated = service._get_authorization_content_index().details["多拉菌素"]
    assert updated.fda_records[0].company_name == "客户更新"
    assert service._get_authorization_content_index().details["多拉菌素"] == updated
    assert read_companies == ["旧", "客户更新"]
    assert all(path != source_file and not path.exists() for path in staged_inputs)


@pytest.mark.parametrize("failure", ["timeout", "word-error"])
def test_authorization_index_retries_failed_files_after_cooldown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: tmp_path
    )
    suffix = ".doc" if sys.platform == "win32" else ".rtf"
    stable = tmp_path / f"产品A{authorization_sources.FDA_SUFFIX}{suffix}"
    recovering = tmp_path / f"产品B{authorization_sources.FDA_SUFFIX}{suffix}"
    for path in (stable, recovering):
        path.write_text(path.name, encoding="utf-8")

    clock = [100.0]
    monkeypatch.setattr(service, "monotonic", lambda: clock[0])
    reads: list[Path] = []
    parses: list[Path] = []
    options: list[dict[str, object]] = []
    parse_file = service._read_authorization_file_records

    def observed_parse(
        file: authorization_sources.AuthorizationSourceFile,
        source: authorization_sources.AuthorizationSource,
    ) -> service._AuthorizationFileRecords:
        parses.append(file.source_path)
        return parse_file(file, source)

    def read_word(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        options.append(kwargs)
        source = tmp_path / _word_script_input(command).read_text(encoding="utf-8")
        reads.append(source)
        if source == recovering and reads.count(recovering) == 1:
            if failure == "timeout":
                raise subprocess.TimeoutExpired(command, 1, stderr="private output")
            return subprocess.CompletedProcess(command, 1, "", "private output")

        return subprocess.CompletedProcess(
            command,
            0,
            _word_table(
                ["Company", "Address", "Reference", "LOA", "Submission", "Sections"],
                ["客户", "地址", "REF-1", "2026-01-01", "2026-01-02", "3.2.S"],
            ),
            "",
        )

    monkeypatch.setattr(service.subprocess, "run", read_word)
    monkeypatch.setattr(service, "_read_authorization_file_records", observed_parse)
    first = service._get_authorization_content_index().overview
    assert first.total_files == 2
    assert first.fda_records == 1
    assert service._get_authorization_content_index().overview == first
    assert reads == [stable, recovering]

    clock[0] += 29
    assert service._get_authorization_content_index().overview == first
    assert parses == [stable, recovering]

    clock[0] += 1
    recovered = service._get_authorization_content_index().overview
    assert recovered.fda_records == 2
    assert service._get_authorization_content_index().overview == recovered
    assert reads == [stable, recovering, recovering]
    assert parses == reads
    assert all(item.get("timeout") == 120 for item in options)
    assert "private output" not in caplog.text


def test_build_content_index_combines_fda_and_market_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_root = tmp_path / "授权资料"
    source_root.mkdir()
    fda = source_root / f"阿魏酸钠{authorization_sources.FDA_SUFFIX}.docx"
    ledger = source_root / "授权书台帐-阿魏酸钠-欧盟.docx"
    failed = source_root / "普通产品" / "损坏.docx"
    failed.parent.mkdir()
    for path in (fda, ledger, failed):
        path.write_bytes(b"doc")

    fda_text = _word_table(
        ["Company", "Address", "Reference", "LOA", "Submission", "Sections"],
        ["客户A", "地址A", "REF-1", "2026-01-01", "2026-01-02", "3.2.S"],
    )
    ledger_text = _word_table(
        [
            "序号",
            "授权文件",
            "标准",
            "公司/国家",
            "客户编码",
            "用途",
            "日期",
            "经办人",
            "备注",
        ],
        [
            "1",
            "授权书A",
            "USP",
            "客户B/德国",
            "C002",
            "注册",
            "2026-02-01",
            "李四",
            "已递交",
        ],
        trailing="补充备注",
    )

    def read_content(
        source_file: authorization_sources.AuthorizationSourceFile,
    ) -> service.AuthorizationWordTable:
        path = source_file.source_path
        if path == failed:
            raise RuntimeError("broken document")
        return service._legacy_authorization_table(
            fda_text if path == fda else ledger_text
        )

    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: source_root
    )
    monkeypatch.setattr(service, "_read_word_content", read_content)
    index = service._get_authorization_content_index()

    assert index.overview.total_products == 2
    assert index.overview.total_files == 3
    assert index.overview.fda_records == 1
    assert index.products[0].product_name == "阿魏酸钠"
    record = index.details["阿魏酸钠"].ledger_records[0]
    assert record.market_name == "欧盟"
    assert "补充备注" in (record.remarks or "")


def test_build_content_and_scan_return_empty_when_source_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "missing"
    monkeypatch.setattr(
        authorization_sources, "get_authorization_source_dir", lambda: missing
    )
    index = service._get_authorization_content_index()
    materials, summary = service._scan_authorization_materials()

    assert index.overview.total_files == 0
    assert index.products == []
    assert index.details == {}
    assert materials == []
    assert summary.total_files == 0


def test_generate_authorization_letter_replaces_docx_xml_and_binary_templates() -> None:
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as zipped:
        zipped.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>旧客户</w:t></w:r></w:p></w:body></w:document>",
        )
        zipped.writestr("other.txt", b"unchanged")

    rendered, docx_format = service._render_authorization_letter(
        source.getvalue(), [("旧客户", "新客户"), ("不存在", "忽略")]
    )
    assert docx_format == ".docx"
    with zipfile.ZipFile(io.BytesIO(rendered)) as zipped:
        assert "新客户" in zipped.read("word/document.xml").decode("utf-8")
        assert zipped.read("other.txt") == b"unchanged"

    signature = bytes.fromhex("d0cf11e0a1b11ae1")
    binary = signature + "客户A".encode("utf-16le")
    legacy, doc_format = service._render_authorization_letter(
        binary, [("客户A", "客户B")],
    )
    assert legacy == signature + "客户B".encode("utf-16le")
    assert doc_format == ".doc"
    with pytest.raises(ValueError, match="长度不匹配"):
        service._render_authorization_letter(binary, [("客户A", "长客户B")])


def test_docx_replace_rejects_non_utf8_document_xml() -> None:
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as zipped:
        zipped.writestr("word/document.xml", b"\xff\xfe")

    with pytest.raises(ValueError, match="UTF-8"):
        service._render_authorization_letter(source.getvalue(), [("A", "B")])


def test_docx_text_replacement_keeps_strict_namespace_and_run_boundaries() -> None:
    namespace = "http://purl.oclc.org/ooxml/wordprocessingml/main"
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w") as zipped:
        zipped.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{namespace}"><w:body><w:p>'
            "<w:r><w:t>前 A</w:t></w:r><w:r><w:t>B AB 后</w:t></w:r>"
            "</w:p></w:body></w:document>",
        )

    rendered, _ = service._render_authorization_letter(
        source.getvalue(), [("AB", "客户 & 伙伴")],
    )
    with zipfile.ZipFile(io.BytesIO(rendered)) as zipped:
        xml = zipped.read("word/document.xml").decode("utf-8")
    assert f'xmlns:w="{namespace}"' in xml
    assert "<w:t>前 客户 &amp; 伙伴</w:t>" in xml
    assert '<w:t xml:space="preserve"> 客户 &amp; 伙伴 后</w:t>' in xml
