from datetime import date

import fitz  # type: ignore[import-untyped]

from app.modules.procurement.contract_extract import (
    missing_questions,
    overlay_supplier,
    read_source,
)
from app.modules.procurement.schemas import ContractCategory, ContractDraft


def test_supplier_profile_fills_the_seller_and_leaves_missing_lines_as_questions() -> (
    None
):
    draft = ContractDraft(
        category=ContractCategory.raw_materials,
        contract_date=date(2026, 12, 15),
    )
    filled = overlay_supplier(
        draft,
        {
            "供应商全称": "北京曌越东方科技有限公司",
            "统一社会信用代码": "91110000MA01234567",
            "开户行名称": "中国工商银行股份有限公司北京正阳门支行",
            "银行账号": "0200059309200062187",
        },
    )
    assert filled.seller.name == "北京曌越东方科技有限公司"
    assert filled.seller.tax_id == "91110000MA01234567"
    assert filled.seller.bank_account == "0200059309200062187"
    prompts = [question.prompt for question in missing_questions(filled)]
    assert len(prompts) == 1
    assert "采购明细" in prompts[0]


def test_legacy_doc_bid_text_is_read_without_word() -> None:
    body = (
        "Normal\n12.1.0.29690\nKSOTemplateDocerSaveRecord\n"
        "五金买卖合同\n签订日期：2026年12月03日 合同编号：LZNX20261203-M1056"
    )
    content = b"\xd0\xcf\x11\xe0" + body.encode("utf-16le")
    text, images = read_source("标书(1).doc", content)
    assert "五金买卖合同" in text
    assert "LZNX20261203-M1056" in text
    assert "Normal" not in text
    assert "KSOTemplateDocerSaveRecord" not in text
    assert images == []


def test_text_pdf_preserves_page_order_and_skips_image_fallback() -> None:
    labels = ("Contract A-100 / Purchase order 123", "Invoice total 123.45 CNY")
    with fitz.open() as document:
        for label in labels:
            document.new_page().insert_text((72, 72), label)
        content = document.tobytes()

    text, images = read_source("contract.pdf", content)

    assert text.split() == " ".join(labels).split()
    assert images == []


def test_short_pdf_keeps_both_text_and_image_for_verification() -> None:
    with fitz.open() as document:
        document.new_page().insert_text((72, 72), "Contract A-100")
        content = document.tobytes()

    text, images = read_source("short.pdf", content)

    assert text.strip() == "Contract A-100"
    assert len(images) == 1
    assert images[0].startswith("data:image/jpeg;base64,")


def test_scanned_pdf_without_text_is_read_as_page_images() -> None:
    document = fitz.open()
    document.new_page()
    content = document.tobytes()
    document.close()

    text, images = read_source("冷干机标书.pdf", content)

    assert text.strip() == ""
    assert len(images) == 1
    assert images[0].startswith("data:image/jpeg;base64,")
