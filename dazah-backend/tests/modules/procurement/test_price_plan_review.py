"""申购单预审规则：分类、四道关必填项、编码核对与重码预防。"""

import asyncio

from app.modules.procurement import price_plan_review as review
from app.modules.procurement.price_plan_review import (
    CONCLUSION_BAD,
    CONCLUSION_OK,
    CONCLUSION_SKIP,
    CONCLUSION_WARN,
    CatalogEntry,
    _CatalogIndex,
    _classify,
    _review_row,
)


def _catalog() -> _CatalogIndex:
    return _CatalogIndex(
        [
            CatalogEntry(
                code="51019228",
                description="机封,109-18",
                rule_model="109-18",
                unit="套",
            ),
            CatalogEntry(
                code="51012345",
                description="不锈钢球阀",
                rule_model="Q11F DN25",
                unit="个",
            ),
            CatalogEntry(
                code="51012354",
                description="双钢丝软管",
                rule_model="DN10",
                unit="米",
            ),
        ]
    )


def _row(code, name, spec, unit="", quantity="", catalog=None):
    return _review_row(
        2, code or "", name or "", spec or "", unit or "", quantity or "",
        catalog or _catalog(),
    )


def test_classify_categories():
    assert _classify("球阀", "DN25") == "valve"
    assert _classify("截止阀", "J11H") == "valve"
    assert _classify("带颈对焊法兰", "WN DN80 PN16") == "flange"
    assert _classify("法兰盖", "BL DN50") == "flange"
    # "法兰安装"属于安装方式，不是法兰本体
    assert _classify("法兰安装用螺栓", "M16x60") == "plain"
    assert _classify("阀座", "DN25 配件") == "plain"
    assert _classify("压力变送器", "0.1-3M") == "instrument"
    assert _classify("六角螺栓", "M16x60 304") == "plain"


def test_valve_missing_items_are_listed():
    row = _row("", "气动球阀", "DN50", "", "")
    assert row.conclusion == CONCLUSION_WARN
    joined = "；".join(row.issues)
    assert "型号" in joined
    assert "公称压力" in joined
    assert "密封面" in joined
    assert "阀体材质" in joined
    assert "执行标准" in joined
    assert "计量单位" in joined
    # 类型与 DN 已给出，不再提示
    assert "DN" not in joined


def test_valve_existing_code_still_audited_against_new_standard():
    """阀门/法兰不受编码豁免：编码在库也必须按新标准审核。"""
    row = _row("51012345", "不锈钢球阀", "DN25", "个", "")
    assert row.category == "valve"
    assert row.conclusion == CONCLUSION_WARN
    joined = "；".join(row.issues)
    assert "密封面" in joined
    assert "执行标准" in joined


def test_valve_jb_standard_rejected_and_model_pressure_inferred():
    row = _row("", "闸阀", "Z41H-25C DN100 RF 碳钢 JB", "台", "")
    joined = "；".join(row.issues)
    assert "JB" in joined and "HG/GB" in joined
    assert any("按型号推断" in note for note in row.notes)
    # PN 已从型号推断，不再列为缺项
    assert "公称压力" not in joined


def test_flange_wn_q235b_rejected_but_pl_allowed():
    row = _row("", "带颈对焊法兰", "WN DN80 PN16 RF Q235B HG", "片", "")
    assert any("20#" in issue for issue in row.issues)
    row_pl = _row("", "板式平焊法兰", "PL DN80 PN16 RF Q235B HG", "片", "")
    assert not any("Q235B" in issue for issue in row_pl.issues)
    assert row_pl.conclusion == CONCLUSION_OK


def test_instrument_requires_model_and_brand_note():
    row = _row("", "压力变送器", "量程 0.1-3M 防爆", "台", "")
    assert row.conclusion == CONCLUSION_WARN
    assert any("型号" in issue for issue in row.issues)
    assert any("品牌" in note for note in row.notes)


def test_plain_bare_word_is_insufficient_spec():
    row = _row("", "螺丝", "", "盒", "")
    assert row.conclusion == CONCLUSION_WARN
    assert any("规格型号" in issue for issue in row.issues)
    assert not any("计量单位" in issue for issue in row.issues)


def test_plain_with_code_in_catalog_skips_spec_audit():
    """普通五金有编码且在库 → 直接通过，不再校验规格。"""
    row = _row("51012345", "随便写的名称", "", "", "")
    assert row.conclusion == CONCLUSION_SKIP
    assert row.issues == []


def test_row_without_name_is_rejected():
    row = _row("51012345", "", "DN25", "", "")
    assert row.conclusion == CONCLUSION_BAD
    assert any("无物料名称" in issue for issue in row.issues)


def test_fullwidth_note_not_raised():
    """半角字符检查已按用户确认移除：全角输入不产生提示。"""
    row = _row("", "球阀（气动）", "DN50，PN16", "台", "")
    assert not any("半角" in issue for issue in row.issues)


def test_counts_property():
    result = review.PlanReviewResult(
        file_name="a.xlsx",
        sheet_name="S",
        header_row=1,
        rows=[
            _row("51012345", "不锈钢球阀", "Q11F DN25 PN16 RF 304 HG", "个", ""),
            _row("", "气动球阀", "DN50", "", ""),
            _row("51012345", "随便写的名称", "", "", ""),
        ],
        skipped_rows=0,
    )
    assert result.counts == {
        "skip": 2,
        "ok": 0,
        "warn": 1,
        "bad": 0,
    }



def test_levenshtein_distance():
    from app.modules.procurement.price_plan_review import _levenshtein
    assert _levenshtein('51012345', '51012345') == 0
    assert _levenshtein('51012345', '51012354') == 2
    assert _levenshtein('', 'abc') == 3


def test_extract_model_ignores_standard_words():
    from app.modules.procurement.price_plan_review import _extract_model
    assert _extract_model('闸阀 Z41H-25C DN100') == 'Z41H-25C'
    assert _extract_model('法兰 RF HG GB DN50') == ''
    assert _extract_model('PN16 阀门') == ''


def test_review_grid_and_build_workbook():
    from io import BytesIO
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from openpyxl import load_workbook

    grid = [
        ['物料编码', '物料名称', '规格型号', '单位'],
        ['51012399', '不锈钢球阀', 'Q11F DN25', '个'],
        ['51012345', '随便写的名称', '', ''],
    ]
    class FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def scalars(self):
            return self

        def all(self):
            return list(self._rows)

    fake_db = SimpleNamespace(execute=AsyncMock(return_value=FakeResult([])))
    result = asyncio.run(
        review.preview_plan_review_grid(
            fake_db,
            grid=grid,
            file_name='链接表',
            sheet_name='S1',
        )
    )
    assert len(result.rows) == 2
    assert result.counts['warn'] == 2

    filled = review.build_grid_review_workbook(grid, result=result)
    workbook = load_workbook(BytesIO(filled))
    worksheet = workbook.active
    assert worksheet.cell(row=1, column=5).value == '预审结论'
    assert worksheet.cell(row=1, column=6).value == '缺项提示'
    assert worksheet.cell(row=2, column=5).value == '需补项'


def test_fill_plan_review_workbook_appends_two_columns():
    from io import BytesIO

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = '五金'
    ws.append(['物料编码', '物料名称'])
    ws.append(['51012345', '不锈钢球阀'])
    buffer = BytesIO()
    wb.save(buffer)
    content = buffer.getvalue()

    result = review.PlanReviewResult(
        file_name='x.xlsx',
        sheet_name='五金',
        header_row=1,
        rows=[
            _row('51012345', '不锈钢球阀', 'Q11F DN25 PN16 RF 304 HG', '个', ''),
        ],
        skipped_rows=0,
    )
    filled = review.fill_plan_review_workbook(content, result=result)
    out = load_workbook_review(BytesIO(filled))
    assert out.cell(row=1, column=3).value == '预审结论'
    assert out.cell(row=1, column=4).value == '缺项提示'
    assert out.cell(row=2, column=3).value == '通过（有编码在库）'
    # 结论列按绿/黄/红填色（skip 同为通过绿）
    fill = out.cell(row=2, column=3).fill
    assert fill.fill_type == 'solid'
    assert str(fill.start_color.rgb).endswith('C6EFCE')


def test_fill_plan_review_workbook_conclusion_colors():
    """结论列颜色：绿=通过、黄=需补、红=不通过。"""
    from io import BytesIO

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = '五金'
    ws.append(['物料编码', '物料名称'])
    for index in range(4):
        ws.append([f'51012{index:03d}', f'物料{index}'])
    buffer = BytesIO()
    wb.save(buffer)
    content = buffer.getvalue()

    result = review.PlanReviewResult(
        file_name='x.xlsx',
        sheet_name='五金',
        header_row=1,
        rows=[
            # skip：编码在库 → 绿
            _review_row(
                2, '51012345', '不锈钢球阀', 'Q11F DN25 PN16 RF 304 HG', '个', '',
                _catalog(),
            ),
            # warn：普通五金缺规格 → 黄
            _review_row(3, '', '挂锁', '', '把', '', _catalog()),
            # bad：整行无名称 → 红
            _review_row(4, '51012345', '', '', '', '', _catalog()),
            # ok：普通五金规格齐全 → 绿
            _review_row(5, '', '双头螺栓', 'M16x60 304', '根', '', _catalog()),
        ],
        skipped_rows=0,
    )
    filled = review.fill_plan_review_workbook(content, result=result)
    out = load_workbook_review(BytesIO(filled))

    def fill_color(row: int) -> str:
        return str(out.cell(row=row, column=3).fill.start_color.rgb)

    assert out.cell(row=2, column=3).fill.fill_type == 'solid'
    assert fill_color(2).endswith('C6EFCE')  # skip → 绿
    assert fill_color(3).endswith('FFEB9C')  # warn → 黄
    assert fill_color(4).endswith('FFC7CE')  # bad → 红
    assert fill_color(5).endswith('C6EFCE')  # ok → 绿


def load_workbook_review(buffer):
    from openpyxl import load_workbook as lw
    return lw(buffer).active
