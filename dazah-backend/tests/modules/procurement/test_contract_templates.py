from io import BytesIO

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.shared import RGBColor

from app.modules.procurement.contract_templates import (
    parse_template_docx,
    save_contract_template,
    to_docx_bytes,
)
from app.modules.procurement.schemas import ContractCategory


def _docx_with_anchor() -> bytes:
    document = Document()
    document.add_paragraph("签订日期：2026年12月15日")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_docx_template_is_kept_as_is() -> None:
    content = _docx_with_anchor()
    assert to_docx_bytes(content, "五金.docx") == content


def test_legacy_doc_uses_the_converter(monkeypatch, tmp_path) -> None:
    converted = _docx_with_anchor()

    def convert(content: bytes) -> bytes:
        assert content.startswith(b"\xd0\xcf\x11\xe0")
        return converted

    monkeypatch.setattr(
        "app.modules.procurement.contract_templates._convert_with_word",
        convert,
    )
    monkeypatch.setattr(
        "app.modules.procurement.contract_templates._directory",
        lambda: tmp_path,
    )
    save_contract_template(
        ContractCategory.hardware,
        b"\xd0\xcf\x11\xe0legacy",
        "五金合同模板.doc",
    )
    assert (tmp_path / "hardware.docx").read_bytes() == converted
    assert (tmp_path / "hardware.filename").read_text(
        encoding="utf-8"
    ) == "五金合同模板.doc"


def test_consumables_reads_the_hardware_template(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        "app.modules.procurement.contract_templates._directory",
        lambda: tmp_path,
    )
    save_contract_template(
        ContractCategory.hardware,
        _docx_with_anchor(),
        "五金合同模板.docx",
    )
    from app.modules.procurement.contract_templates import template_bytes

    assert template_bytes(ContractCategory.consumables) == template_bytes(
        ContractCategory.hardware
    )


def test_amount_blanks_are_bound_for_totals() -> None:
    from docx.enum.text import WD_COLOR_INDEX

    document = Document()
    table = document.add_table(rows=2, cols=3)
    table.rows[0].cells[0].text = "商品名称"
    table.rows[0].cells[1].text = "数量"
    table.rows[0].cells[2].text = "单价"
    labels = ("合同金额（含13%增值税）：", "大写（人民币）：", "小写：￥")
    for cell, label in zip(table.rows[1].cells, labels, strict=False):
        run = cell.paragraphs[0].add_run(label)
        run.font.highlight_color = WD_COLOR_INDEX.RED
    buffer = BytesIO()
    document.save(buffer)
    layout = parse_template_docx(buffer.getvalue())
    table_block = next(block for block in layout["blocks"] if block["type"] == "table")
    binds = {
        part.get("bind")
        for cell in table_block["rows"][1]["cells"]
        for part in cell["parts"]
        if part.get("fill")
    }
    assert binds == {"gross_upper", "gross_lower"}


def test_order_number_sample_is_a_blank() -> None:
    document = Document()
    document.add_paragraph("合同标的：订单号：PO2609160016")
    buffer = BytesIO()
    document.save(buffer)
    layout = parse_template_docx(buffer.getvalue())
    parts = layout["blocks"][0]["parts"]
    shown = "".join(part["text"] for part in parts if not part.get("fill"))
    blanks = [part for part in parts if part.get("fill")]
    assert "PO2609160016" not in shown
    assert shown.endswith("订单号：")
    assert blanks[0]["bind"] == "order_number"
    assert blanks[0]["text"] == "PO2609160016"


def test_red_font_samples_stay_out_of_the_clause_text() -> None:
    document = Document()
    paragraph = document.add_paragraph("合同编号：")
    sample = paragraph.add_run("LZNX20260605-P0438")
    sample.font.color.rgb = RGBColor(0xFF, 0x00, 0x00)
    paragraph.add_run("。卖方按约定交货。")
    buffer = BytesIO()
    document.save(buffer)
    layout = parse_template_docx(buffer.getvalue())
    parts = layout["blocks"][0]["parts"]
    shown = "".join(part["text"] for part in parts if not part.get("fill"))
    fills = [part for part in parts if part.get("fill")]
    assert "LZNX20260605-P0438" not in shown
    assert "卖方按约定交货" in shown
    assert fills[0]["text"] == "LZNX20260605-P0438"
    assert fills[0]["bind"] == "contract_number"
    assert fills[0]["slot"] == 0


def test_uploaded_template_keeps_clause_text_and_marks_red_fields() -> None:
    document = Document()
    document.add_paragraph(
        "十、ESG要求：卖方承诺遵守《丽珠医药集团股份有限公司供应商行为准则》。"
    )
    delivery = document.add_paragraph("1、最迟交货日期：")
    date = delivery.add_run("2026年11月22日")
    date.font.highlight_color = WD_COLOR_INDEX.RED
    date.font.color.rgb = RGBColor(0xFF, 0x00, 0x00)
    delivery.add_run("（双方合同盖章并收到预付款后交货）")
    payment = document.add_paragraph("1、本合同生效后买方以")
    method = payment.add_run("电汇")
    method.font.highlight_color = WD_COLOR_INDEX.RED
    payment.add_run("的方式支付合同总价的")
    ratio = payment.add_run("30%")
    ratio.font.color.rgb = RGBColor(0x00, 0x00, 0x00)
    payment.add_run("作为预付款（金额")
    amount = payment.add_run("8850")
    amount.font.highlight_color = WD_COLOR_INDEX.RED
    payment.add_run("元）")
    buffer = BytesIO()
    document.save(buffer)

    layout = parse_template_docx(buffer.getvalue())
    clause = layout["blocks"][0]["parts"][0]["text"]
    assert "供应商行为准则" in clause
    assert layout["blocks"][0]["parts"][0]["fill"] is False
    binds = {
        part.get("bind")
        for block in layout["blocks"]
        for part in block["parts"]
        if part.get("fill")
    }
    assert {"delivery", "pay_method", "prepay_amount"} <= binds
    assert "prepay_ratio" not in binds
