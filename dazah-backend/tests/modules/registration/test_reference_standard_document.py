from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.shared import Pt

from app.modules.registration.reference_standard_generator import (
    doc_generator as generator,
)

TEMPLATE = (
    Path(generator.__file__).parents[1]
    / "dui-zhao-pin-shuo-ming-biao"
    / "assets"
    / "对照物质说明表模板.docx"
)


def test_reference_standard_template_fields_and_format(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        generator,
        "FIXED_INFO",
        {"provider": "单位", "handler": "经办", "contact": "联系"},
    )
    data = generator.generate_reference_standard_document(
        {
            "药品名称": "样品",
            "对照物质名称": "标样",
            "批号": "LOT-X",
            "英文名": "Sample",
            "生产厂家": "工厂",
            "有效期": "日期",
            "分子式": "X12Y3",
            "分子量": "42",
            "含量": "90",
            "贮存条件": "常温",
        },
        TEMPLATE.read_bytes(),
    )
    basic, detail, signature = Document(BytesIO(data)).tables[:3]
    assert basic.cell(0, 1).text == "样品"
    assert basic.cell(1, 1).text == "标样"
    assert basic.cell(1, 3).text == "LOT-X"
    assert "工厂" in basic.cell(2, 1).text
    assert detail.cell(0, 1).text == "Sample"
    assert detail.cell(0, 3).text == "日期"
    assert detail.cell(1, 3).text == "42"
    assert "☑含量测定" in detail.cell(4, 1).text
    assert "90" in detail.cell(5, 1).text
    assert "☑常温" in detail.cell(6, 1).text
    assert "☑直接折算" in detail.cell(7, 1).text
    assert "单位" in signature.cell(1, 1).text
    assert signature.cell(2, 1).text == "经办"
    assert signature.cell(2, 3).text == "联系"

    formula = detail.cell(1, 1)
    assert formula.text == "X12Y3"
    assert formula.vertical_alignment == WD_CELL_VERTICAL_ALIGNMENT.CENTER
    paragraph = formula.paragraphs[0]
    assert paragraph.paragraph_format.line_spacing_rule == WD_LINE_SPACING.SINGLE
    for run in paragraph.runs:
        if run.text:
            assert bool(run.font.subscript) == run.text.isdigit()
            assert run.font.name == "Times New Roman"
            assert run.font.size == Pt(12)
            assert run._element.rPr.rFonts.get(qn("w:eastAsia")) == "宋体"


def test_missing_batch_facts_are_not_inferred() -> None:
    data = generator.generate_reference_standard_document({}, TEMPLATE.read_bytes())
    basic, detail = Document(BytesIO(data)).tables[:2]
    assert basic.cell(1, 3).text == ""
    assert detail.cell(0, 3).text == ""
    assert "☑" not in detail.cell(6, 1).text


def test_invalid_template_is_rejected() -> None:
    stream = BytesIO()
    Document().save(stream)
    with pytest.raises(ValueError, match="模板"):
        generator.generate_reference_standard_document({}, stream.getvalue())
