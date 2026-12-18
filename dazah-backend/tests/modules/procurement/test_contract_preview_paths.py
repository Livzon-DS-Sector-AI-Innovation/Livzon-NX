"""Drive the template, extract and numbering branches the page actually uses."""

from __future__ import annotations

import json
import sys
import types
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from openpyxl import Workbook

from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.procurement import contract_extract as extract
from app.modules.procurement import contract_numbering as numbering
from app.modules.procurement import contract_templates as templates
from app.modules.procurement.contract_award import (
    choose_awards,
    contract_lines,
    winner_terms,
)
from app.modules.procurement.contract_extract import (
    answers_from_json,
    apply_answers,
    extract_contract_draft,
    missing_questions,
    read_source,
)
from app.modules.procurement.contract_generator import generate_contract
from app.modules.procurement.contract_numbering import (
    ContractNumberSourceError,
    allocate_contract_number,
    group_contract_texts,
    latest_contract_message_id,
    local_contract_numbers,
    publish_contract_number,
    recall_contract_group_message,
    sequence_from_group_pages,
    sequence_text,
)
from app.modules.procurement.error_contract import ProcurementOperationError
from app.modules.procurement.schemas import (
    ContractAward,
    ContractCategory,
    ContractDraft,
    ContractDraftItem,
)
from app.modules.procurement.supplier_profile import (
    canonical_profile,
    cell_text,
    collapse_profiles,
    profile_field_map,
    recognize_columns,
)
from tests.modules.procurement.test_contract_generation import _payload


def _highlight(paragraph, text: str):
    run = paragraph.add_run(text)
    run.font.highlight_color = WD_COLOR_INDEX.RED
    return run


def test_amount_and_label_helpers_cover_the_sample_phrases() -> None:
    assert templates._amount_kind("不含税") == "net"
    assert templates._amount_kind("无税价") == "net"
    assert templates._amount_kind("税额") == "tax"
    assert templates._amount_kind("不含税之后含税") == "gross"
    assert templates._amount_kind("普通条款") is None
    assert templates._is_amountish("12,345.00")
    assert templates._is_amountish("壹万")
    assert not templates._is_amountish("备注")
    marked = templates._split_markers("名称：科隆 电话：021 账号：4043")
    assert marked is not None and marked[0]["text"]
    figures = templates._split_figures("合同总价壹万元，含13%增值税，另有12元")
    assert any(piece["fill"] for piece in figures)
    assert templates._pieces_from_highlight("合同总价壹万元")
    assert templates._pieces_from_highlight("交货日期：")[-1]["fill"]
    assert templates._pieces_from_highlight("随便写的红字")[0]["fill"]
    phone = templates._label_pieces("电话：021")
    assert phone is not None and phone[1]["bind"] == "seller_phone"
    assert templates._label_pieces("没有标签") is None
    signed = templates._seller_sign_pieces("卖方：科隆（盖章）地址：上海电话：021")
    assert signed is not None and signed[1]["bind"] == "seller_name"
    assert templates._seller_sign_pieces("卖方不完整") is None
    parts = [
        {"text": "不含税大写", "fill": False},
        {"text": "壹万元", "fill": True},
        {"text": "小写", "fill": False},
        {"text": "100.00", "fill": True},
        {"text": "以及", "fill": False},
        {"text": "壹角", "fill": True},
        {"text": "1.00", "fill": True},
    ]
    templates._bind_amounts(parts)
    assert parts[1]["bind"].endswith("_upper")
    assert parts[3]["bind"].startswith("net")


def test_highlighted_phrases_receive_their_binds() -> None:
    document = Document()
    cases = [
        ("合同编号：", "LZNX"),
        ("签订日期：", "2026年12月16日"),
        ("名称：", "科隆"),
        ("纳税人识别号：", "9131"),
        ("开户行：", "德意志"),
        ("地址：", "上海"),
        ("电话：", "021"),
        ("账号：", "4043"),
        ("最迟交货日期：", "下周三"),
        ("附上以下资料：", "合格证"),
        ("卖方逾期", "7"),
        ("付款方式", "电汇"),
        ("付款期限", "货到票到三十日"),
    ]
    for label, sample in cases:
        paragraph = document.add_paragraph(label)
        _highlight(paragraph, sample)
    origin = document.add_paragraph("提供全新设备")
    _highlight(origin, "提供")
    prepay = document.add_paragraph("预付款")
    _highlight(prepay, "100.00")
    prepay.add_run("和")
    _highlight(prepay, "30%")
    acceptance = document.add_paragraph("验收合格后支付至合同总价")
    _highlight(acceptance, "50.00")
    acceptance.add_run("和")
    _highlight(acceptance, "60%")
    warranty = document.add_paragraph("质保金")
    _highlight(warranty, "10%")
    table = document.add_table(rows=3, cols=4)
    for index, header in enumerate(("序号", "物料编码", "商品名称", "备注")):
        table.rows[0].cells[index].text = header
    table.rows[1].cells[2].text = "阀门"
    summary = table.rows[2].cells[0]
    summary.text = "不含税 大写"
    _highlight(summary.paragraphs[0], "")
    lower = table.rows[2].cells[1]
    lower.text = "小写"
    _highlight(lower.paragraphs[0], "")
    buffer = BytesIO()
    document.save(buffer)
    layout = templates.parse_template_docx(buffer.getvalue())
    binds = set()
    for block in layout["blocks"]:
        parts = block.get("parts") or []
        if block["type"] == "table":
            parts = [
                part
                for row in block["rows"]
                for cell in row["cells"]
                for part in cell["parts"]
            ]
        binds.update(part.get("bind") for part in parts if part.get("bind"))
    assert "contract_number" in binds
    assert "pay_method" in binds
    assert "prepay_amount" in binds
    assert layout["fill_count"] > 0


def test_highlight_fills_resize_the_bundled_item_table() -> None:
    layout = templates.template_layout(ContractCategory.fixed_assets)
    widths = next(
        block["widths"]
        for block in layout["blocks"]
        if block["type"] == "table" and block.get("widths")
    )
    fills = ["已填写"] * (int(layout["fill_count"]) + int(layout["item_slot_count"]))
    payload = _payload(ContractCategory.fixed_assets).model_copy(
        update={
            "highlight_fills": fills,
            "table_widths": widths,
            "contract_number": "LZNX20261216-Q1088",
        }
    )
    buffer, filename, _media = generate_contract(payload)
    assert filename.endswith("LZNX20261216-Q1088.docx")
    saved = Document(buffer)
    assert any("已填写" in paragraph.text for paragraph in saved.paragraphs) or any(
        "已填写" in cell.text
        for table in saved.tables
        for row in table.rows
        for cell in row.cells
    )
    templates.apply_table_widths(saved, [])
    templates.apply_table_widths(saved, [10.0])


def test_template_storage_and_doc_conversion(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(templates, "_directory", lambda: tmp_path)
    assert all(not item.uploaded for item in templates.list_contract_templates())
    saved = Document()
    saved.add_paragraph("固定资产")
    raw = BytesIO()
    saved.save(raw)
    (tmp_path / "fixed-assets.docx").write_bytes(raw.getvalue())
    (tmp_path / "fixed-assets.filename").write_text("固定资产.docx", encoding="utf-8")
    listed = templates.list_contract_templates()
    assert any(item.uploaded and item.filename == "固定资产.docx" for item in listed)
    layout = templates.template_layout(ContractCategory.fixed_assets)
    assert layout["source"] == "uploaded"
    assert layout["filename"] == "固定资产.docx"
    with pytest.raises(ValueError, match="空文件"):
        templates.save_contract_template(ContractCategory.hardware, b"", "a.docx")
    with pytest.raises(ValueError, match="doc 或 docx"):
        templates.to_docx_bytes(b"not-a-doc", "notes.txt")

    converted = raw.getvalue()

    def _save_as(path: str, **_kwargs) -> None:
        Path(path).write_bytes(converted)

    document = SimpleNamespace(SaveAs=_save_as, Close=lambda _discard: None)
    application = SimpleNamespace(
        Visible=False,
        DisplayAlerts=0,
        Quit=lambda: None,
        Documents=SimpleNamespace(Open=lambda *_args, **_kwargs: document),
    )
    win32 = types.ModuleType("win32com")
    client = types.ModuleType("win32com.client")
    client.DispatchEx = lambda _name: application
    win32.client = client
    monkeypatch.setitem(sys.modules, "win32com", win32)
    monkeypatch.setitem(sys.modules, "win32com.client", client)
    assert templates._convert_with_word(b"\xd0\xcf\x11\xe0").startswith(b"PK")

    def _skip_save(path: str, **_kwargs) -> None:
        del path

    document.SaveAs = _skip_save
    with pytest.raises(RuntimeError, match="Word"):
        templates._convert_with_word(b"\xd0\xcf\x11\xe0")

    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError, match="LibreOffice"):
        templates._convert_with_soffice(b"doc")

    def _run(command, **_kwargs):
        outdir = Path(command[command.index("--outdir") + 1])
        (outdir / "template.docx").write_bytes(converted)

    monkeypatch.setattr("shutil.which", lambda _name: "soffice")
    monkeypatch.setattr("subprocess.run", _run)
    assert templates._convert_with_soffice(b"doc").startswith(b"PK")

    def _missing_run(command, **_kwargs):
        del command

    monkeypatch.setattr("subprocess.run", _missing_run)
    with pytest.raises(RuntimeError, match="LibreOffice"):
        templates._convert_with_soffice(b"doc")

    def _word_fails(_content: bytes) -> bytes:
        raise OSError("no")

    monkeypatch.setattr(templates, "_convert_with_word", _word_fails)
    monkeypatch.setattr(templates, "_convert_with_soffice", lambda _content: b"nope")
    with pytest.raises(ValueError, match="转成 docx 失败"):
        templates.to_docx_bytes(b"\xd0\xcf\x11\xe0", "模板.doc")


def test_extract_reads_tables_and_applies_answers() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "报价"
    sheet.append(["名称", "数量", None])
    sheet.append(["阀门", 2, ""])
    buffer = BytesIO()
    workbook.save(buffer)
    text, images = read_source("报价.xlsx", buffer.getvalue())
    assert "阀门" in text and images == []
    document = Document()
    document.add_paragraph("五金买卖合同")
    docx_buffer = BytesIO()
    document.save(docx_buffer)
    docx_text, _images = read_source("合同.docx", docx_buffer.getvalue())
    assert "五金买卖合同" in docx_text
    note, _images = read_source("说明.txt", "到货前付款".encode())
    assert "到货前" in note
    assert read_source("照片.png", b"png")[1][0].startswith("data:image/png")
    assert read_source("未知.bin", b"abc") == ("", [])
    assert extract._xlsx_text(b"not a workbook") == ""
    assert extract._decimal(None) is None
    assert extract._decimal(Decimal("1.5")) == Decimal("1.5")
    assert extract._decimal(True) is None
    assert extract._decimal(3) == Decimal("3")
    assert extract._decimal("13%") == Decimal("13")
    assert extract._decimal("不是数") is None
    assert extract._parse_date(date(2026, 12, 16)) == date(2026, 12, 16)
    assert extract._parse_date("2026年12月16日") == date(2026, 12, 16)
    assert extract._parse_date("") is None
    assert extract._parse_date("昨天") is None
    assert answers_from_json("  ") == {}
    assert answers_from_json('{"seller.name": " 科隆 "}') == {"seller.name": "科隆"}
    with pytest.raises(ValueError, match="格式不正确"):
        answers_from_json("[1]")
    draft = ContractDraft(
        category=ContractCategory.hardware, contract_date=date.today()
    )
    filled = apply_answers(
        draft,
        {
            "seller.name": "科隆",
            "seller.missing": "忽略",
            "seller.tax_id": "  ",
            "contract_date": "2026-12-16",
            "delivery_date": "不是日期",
            "tax_rate": "13%",
            "delivery_terms": "下周到货",
            "ignored": "1",
        },
    )
    assert filled.seller.name == "科隆"
    assert filled.contract_date == date(2026, 12, 16)
    assert filled.delivery_terms == "下周到货"
    item = ContractDraftItem(name=" ", quantity=Decimal("0"), unit_price=None)
    prompts = missing_questions(
        filled.model_copy(
            update={
                "seller": filled.seller.model_copy(
                    update={"tax_id": "", "bank_account": ""}
                ),
                "items": [item],
            }
        )
    )
    assert any("信用代码" in prompt.prompt for prompt in prompts)
    assert any("数量" in prompt.prompt for prompt in prompts)
    parsed = extract._draft_from_model(
        ContractCategory.hardware,
        {
            "seller": {"name": "科隆", "tax_id": "9131"},
            "items": ["跳过", {"name": "阀门", "quantity": "2", "unit_price": 3}],
            "contract_date": "2026-12-16",
            "tax_rate": "13",
            "delivery_terms": "3天",
        },
    )
    assert parsed.items[0].name == "阀门"
    quotes = extract._quotes_from_model(
        {
            "quotes": [
                "跳过",
                {
                    "supplier_name": "科隆",
                    "checked": True,
                    "items": [{"name": "阀门", "quantity": 1, "unit_price": 2}],
                    "payment_terms": "到货前付款100%",
                    "delivery_terms": "3个工作周",
                },
            ]
        }
    )
    assert quotes[0].checked
    assert extract._quotes_from_model({}) == []
    assert extract._requirements_from_model({"requirements": [{"name": "地秤"}]})
    award_items = quotes[0].items
    lines = contract_lines(ContractCategory.fixed_assets, award_items, ())
    assert lines[0].specification == ""
    requirements = (
        ContractDraftItem(name="地秤", specification="量程 3t", unit_price=None),
    )
    copied = contract_lines(ContractCategory.fixed_assets, award_items, requirements)
    assert copied[0].unit_price == award_items[0].unit_price
    assert choose_awards(ContractCategory.hardware, quotes)
    assert winner_terms(quotes, "其他公司") == ("", "")
    contained = winner_terms(quotes, "科")
    assert contained[0] == "到货前付款100%"


@pytest.mark.parametrize(
    "error",
    [
        LLMRateLimitError("busy"),
        LLMProviderError("slow", status_code=504),
        LLMProviderError("down", status_code=503),
        LLMConfigError("missing"),
        LLMOutputError("bad"),
    ],
)
async def test_model_errors_become_procurement_errors(monkeypatch, error) -> None:
    class _Client:
        async def chat_json(self, *_args, **_kwargs):
            raise error

        async def chat_vision_json(self, *_args, **_kwargs):
            raise error

    import app.core.llm as llm_mod

    monkeypatch.setattr(llm_mod, "llm_client", _Client())
    with pytest.raises(ProcurementOperationError):
        await extract._read_with_model(ContractCategory.hardware, "标书", [])
    with pytest.raises(ProcurementOperationError):
        await extract._read_with_model(
            ContractCategory.hardware, "", ["data:image/png;base64,aa"]
        )


async def test_model_draft_and_extract_paths(monkeypatch) -> None:
    payload = {
        "title": "",
        "seller": {"name": "科隆"},
        "items": [{"name": "阀门", "quantity": 1, "unit_price": 2}],
        "quotes": [
            {
                "supplier_name": "科隆",
                "checked": True,
                "items": [{"name": "阀门", "quantity": 1, "unit_price": 2}],
                "payment_terms": "到货前付款100%",
                "delivery_terms": "3个工作周",
            }
        ],
        "requirements": [],
        "contract_date": "2026-12-16",
    }

    class _Client:
        async def chat_json(self, *_args, **_kwargs):
            return payload

        async def chat_vision_json(self, *_args, **_kwargs):
            return payload

    import app.core.llm as llm_mod

    monkeypatch.setattr(llm_mod, "llm_client", _Client())
    draft, quotes, _requirements = await extract._read_with_model(
        ContractCategory.hardware, "标书", []
    )
    assert draft.seller.name == "科隆" and quotes
    empty = await extract._read_with_model(ContractCategory.hardware, "", [])
    assert empty[1] == []

    async def _awards(*_args, **_kwargs):
        return [
            ContractAward(
                supplier_name="科隆",
                supplier_id=uuid4(),
                reason="标书已勾选中标",
                items=list(quotes[0].items),
            )
        ]

    async def _profile(*_args, **_kwargs):
        return "科隆", {
            "供应商全称": "科隆",
            "统一社会信用代码": "9131",
            "银行账号": "4043",
        }

    monkeypatch.setattr(extract, "_awards_from_quotes", _awards)
    monkeypatch.setattr(extract, "supplier_profile_by_id", _profile)
    result = await extract_contract_draft(
        SimpleNamespace(),
        category=ContractCategory.fixed_assets,
        sources=[("标书.txt", "五金合同正文".encode())],
        answers={},
        supplier_id=None,
        actor_name="不存在的人",
    )
    assert result.author_error
    assert result.awards
    with pytest.raises(ValueError, match="没有识别到文字"):
        await extract_contract_draft(
            SimpleNamespace(),
            category=ContractCategory.hardware,
            sources=[("空.bin", b"\x00")],
            answers={},
            supplier_id=None,
            actor_name="张三",
        )
    with pytest.raises(ValueError, match="请上传"):
        await extract_contract_draft(
            SimpleNamespace(),
            category=ContractCategory.hardware,
            sources=[],
            answers={},
            supplier_id=None,
            actor_name="张三",
        )


def test_supplier_cells_and_column_recognition() -> None:
    assert cell_text(None) == ""
    assert cell_text(True) == "是"
    assert cell_text(False) == "否"
    assert cell_text(12.0) == "12"
    assert cell_text(7) == "7"
    assert cell_text("8.0") == "8"
    assert canonical_profile(None)["供应商全称"] == ""
    assert canonical_profile({"供应商全称": "科隆"})["供应商全称"] == "科隆"
    assert profile_field_map({"供应商全称": "科隆"})["supplier_name"] == "科隆"
    rows = [
        (1, {"供应商编码": "S1", "供应商全称": "科隆"}),
        (2, {"供应商编码": "S1", "银行账号": "4043"}),
        (3, {"备注": ""}),
    ]
    mapping = {
        "供应商编码": "supplier_code",
        "供应商全称": "supplier_name",
        "银行账号": "bank_account",
    }
    collapsed = collapse_profiles(rows, mapping)
    assert collapsed[0]["银行账号"] == "4043"


async def test_column_recognition_uses_the_model(monkeypatch) -> None:
    seen: dict[str, object] = {}

    async def _ask(*_args, **_kwargs):
        seen["called"] = True
        return {"银行备注": "bank_name"}

    monkeypatch.setattr(
        "app.modules.procurement.supplier_profile._ask_model",
        _ask,
    )
    recognized = await recognize_columns(
        ["供应商全称", "银行备注"],
        [(1, {"供应商全称": "科隆", "银行备注": "德意志"})],
    )
    assert recognized.recognized_by == "rules+ai"
    assert seen["called"]

    async def _fail(*_args, **_kwargs):
        raise ProcurementOperationError(503, "AI 暂时无法识别", "ai")

    monkeypatch.setattr(
        "app.modules.procurement.supplier_profile._ask_model",
        _fail,
    )
    fallback = await recognize_columns(["供应商编码"], [(1, {"供应商编码": "S1"})])
    assert fallback.recognized_by == "rules"
    with pytest.raises(ProcurementOperationError):
        await recognize_columns(["随便一列"], [(1, {"随便一列": "x"})])


async def test_column_model_parses_and_rejects(monkeypatch) -> None:
    from app.modules.procurement import supplier_profile as profiles

    class _Client:
        def __init__(self, result=None, error=None):
            self.result = result
            self.error = error

        async def chat_json(self, **_kwargs):
            if self.error:
                raise self.error
            return self.result

    import app.core.llm as llm_mod

    monkeypatch.setattr(
        llm_mod,
        "llm_client",
        _Client(
            {"columns": {"开户银行": "bank_name", "忽略": None, "供应商全称": "nope"}}
        ),
    )
    extra = await profiles._ask_model(
        ["供应商全称", "开户银行"],
        [(1, {"供应商全称": "科隆", "开户银行": "德意志"})],
        {"供应商全称": "supplier_name"},
        ["开户银行"],
    )
    assert extra == {"开户银行": "bank_name"}
    monkeypatch.setattr(llm_mod, "llm_client", _Client({"columns": []}))
    assert await profiles._ask_model(["列"], [], {}, ["列"]) == {}
    assert await profiles._ask_model(["列"], [], {}, []) == {}
    monkeypatch.setattr(llm_mod, "llm_client", _Client(error=LLMRateLimitError("busy")))
    with pytest.raises(ProcurementOperationError):
        await profiles._ask_model(["列"], [], {}, ["列"])
    monkeypatch.setattr(llm_mod, "llm_client", _Client(error=LLMConfigError("missing")))
    with pytest.raises(ProcurementOperationError):
        await profiles._ask_model(["列"], [], {}, ["列"])


class _Scalars:
    def __init__(self, values):
        self.values = values

    def all(self):
        return self.values


class _Result:
    def __init__(self, values=None, one=None):
        self.values = values or []
        self.one = one

    def scalars(self):
        return _Scalars(self.values)

    def scalar_one_or_none(self):
        return self.one


class _DB:
    def __init__(self, result):
        self.result = result

    async def execute(self, *_args, **_kwargs):
        return self.result


def test_sequence_pages_skip_broken_messages() -> None:
    pages = [
        "not-json",
        json.dumps({"no": "list"}),
        json.dumps(["skip", {"body": {"content": "合同 1200"}}]),
        json.dumps([{"body": {"content": "{bad"}}]),
    ]
    assert sequence_from_group_pages(pages, []) == 1200
    assert sequence_from_group_pages([], ["LZNX20261216-Q0008"]) == 8
    assert (
        numbering._message_text({"body": {"content": json.dumps({"text": "合同 9"})}})
        == "合同 9"
    )
    assert numbering._message_text({"body": {"content": json.dumps(["x"])}}) == '["x"]'
    assert numbering._message_text({"body": "plain"}) == ""
    assert numbering._is_sequence_message("1088")
    assert not numbering._is_sequence_message("你好")
    with pytest.raises(ValueError, match="流水号"):
        sequence_text("没有数字")


async def test_contract_numbers_are_read_and_recalled(monkeypatch) -> None:
    supplier = SimpleNamespace(
        id=uuid4(), supplier_name="科隆", raw_data={"供应商全称": "科隆"}
    )
    numbers = await local_contract_numbers(_DB(_Result(["LZNX20261216-Q0003", None])))
    assert numbers == ["LZNX20261216-Q0003"]
    found = await extract.supplier_profile_by_id(
        _DB(_Result(one=supplier)), supplier.id
    )
    assert found[0] == "科隆"
    with pytest.raises(ValueError, match="不存在"):
        await extract.supplier_profile_by_id(_DB(_Result(one=None)), uuid4())
    matched = await extract._match_supplier(
        _DB(_Result(one=supplier)),
        supplier_id=supplier.id,
        seller_name="",
        tax_id="",
    )
    assert matched[1] == "科隆"
    assert await extract._match_supplier(
        _DB(_Result()), supplier_id=None, seller_name=" ", tax_id=""
    ) == (
        None,
        "",
        None,
    )
    many = await extract._match_supplier(
        _DB(_Result(values=[supplier, supplier])),
        supplier_id=None,
        seller_name="科隆",
        tax_id="9131",
    )
    assert many[0] is None
    one = await extract._match_supplier(
        _DB(_Result(values=[supplier])),
        supplier_id=None,
        seller_name="科隆",
        tax_id="",
    )
    assert one[0] == supplier.id

    credentials = SimpleNamespace(app_id="app", app_secret="secret")
    pages = [
        {
            "code": 0,
            "data": {
                "has_more": True,
                "page_token": "next",
                "items": [
                    {
                        "message_id": "om_1",
                        "sender": {"sender_type": "app"},
                        "body": {"content": json.dumps({"text": "1088"})},
                    }
                ],
            },
        },
        {"code": 0, "data": {"has_more": False, "items": []}},
    ]

    class _Response:
        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    class _Client:
        def __init__(self):
            self.pages = list(pages)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, *_args, **_kwargs):
            return _Response(self.pages.pop(0))

        async def delete(self, *_args, **_kwargs):
            return _Response({"code": 0})

    async def _token(*_args, **_kwargs):
        return "token"

    async def _credentials(db):
        return db

    monkeypatch.setattr(
        "app.modules.warehouse.public_api.get_active_feishu_credentials",
        _credentials,
    )
    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.FeishuAuth.get_tenant_access_token",
        _token,
    )
    monkeypatch.setattr(
        numbering,
        "open_feishu_client",
        lambda **_kwargs: _Client(),
    )
    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.open_feishu_client",
        lambda **_kwargs: _Client(),
    )
    texts = await group_contract_texts(credentials)
    assert texts and "1088" in texts[0]
    message_id = await latest_contract_message_id(credentials)
    assert message_id == "om_1"
    await recall_contract_group_message(credentials, "om_1")
    with pytest.raises(ContractNumberSourceError, match="未配置"):
        await group_contract_texts(None)

    async def _no_message(_db):
        return ""

    monkeypatch.setattr(numbering, "latest_contract_message_id", _no_message)
    with pytest.raises(ContractNumberSourceError, match="没有可撤回"):
        await recall_contract_group_message(credentials, " ")

    class _Failing(_Client):
        async def get(self, *_args, **_kwargs):
            return _Response({"code": 9, "msg": "denied"})

        async def delete(self, *_args, **_kwargs):
            raise httpx.ConnectError("down")

    monkeypatch.setattr(numbering, "open_feishu_client", lambda **_kwargs: _Failing())
    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.open_feishu_client",
        lambda **_kwargs: _Failing(),
    )
    with pytest.raises(ContractNumberSourceError, match="读取合同号群失败"):
        await group_contract_texts(credentials)
    with pytest.raises(ContractNumberSourceError, match="撤回群消息失败"):
        await recall_contract_group_message(credentials, "om_1")

    async def _pages(_db):
        del _db
        return [json.dumps([{"body": {"content": "合同 1088"}}])]

    monkeypatch.setattr(numbering, "group_contract_texts", _pages)
    allocated = await allocate_contract_number(
        _DB(_Result(["LZNX20261216-Q0004"])),
        contract_date=date(2026, 12, 16),
        author_name="张起智",
    )
    assert allocated.startswith("LZNX20261216-")

    class _IM:
        def __init__(self, _auth):
            return None

        async def send_text_message(self, *_args, **_kwargs):
            raise RuntimeError("no")

    monkeypatch.setattr("app.platform.integrations.feishu.im.FeishuIM", _IM)
    with pytest.raises(ContractNumberSourceError, match="未发到群里"):
        await publish_contract_number(credentials, "LZNX20261216-Q0005", "科隆")
    with pytest.raises(ContractNumberSourceError, match="未配置"):
        await publish_contract_number(None, "LZNX20261216-Q0005", "科隆")
