"""申购单预审规则：仅审阀门与法兰、三要素/六要素、编码核对。"""

import asyncio

from app.modules.procurement import price_plan_review as review
from app.modules.procurement.price_plan_review import (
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


def test_user_reported_accessory_rows_are_not_reviewed():
    """2026-12 真机反馈：读完整条描述，但"带/配…"配件分句不参与身份判定。"""
    # 261：法兰式软管是"法兰式"接口形式，不是法兰本体
    assert _classify("法兰式不锈钢钢丝编织软管,DN50/1米", "DN50/1米") == "plain"
    assert _row("", "法兰式不锈钢钢丝编织软管,DN50/1米", "DN50/1米", "个", "") is None
    # 398：球阀垫是检修垫
    assert _classify("球阀垫,33*12*7", "33*12*7") == "plain"
    assert _row("", "球阀垫,33*12*7", "33*12*7", "个", "") is None
    # 436：真实描述整条带"带排污阀门"，随桶配件不是买的阀
    assert _classify("塑料吨桶,1T/带排污阀门", "1T/带排污阀门、带外框") == "plain"
    assert _row("", "塑料吨桶,1T/带排污阀门", "1T/带排污阀门、带外框", "个", "") is None
    # 真阀门不受配件分句影响：闸阀带电磁阀仍是阀
    assert _classify("闸阀", "DN50 PN16 带电磁阀") == "valve"
    # 带颈对焊法兰本体不受影响
    assert _classify("带颈对焊法兰", "WN DN80 PN16 HG") == "flange"
    # "法兰安装"属于安装方式，不是法兰本体
    assert _classify("法兰安装用螺栓", "M16x60") == "plain"


def test_valve_missing_items_are_listed():
    """阀门只查三要素：无 PN 无标准 → 只报这两项。"""
    row = _row("", "气动球阀", "DN50", "", "")
    assert row.conclusion == CONCLUSION_WARN
    joined = "；".join(row.issues)
    assert "公称压力" in joined
    assert "执行标准" in joined
    # 型号/密封面/材质/单位不再作为缺项
    assert "型号" not in joined
    assert "密封面" not in joined
    assert "阀体材质" not in joined
    assert "计量单位" not in joined
    # DN 已给出，不再提示
    assert "DN" not in joined


def test_valve_three_elements_pass():
    """用户口径：阀门只要有 DN+PN+执行标准即通过，其余要素不缺项。"""
    row = _row("", "闸阀", "DN50 PN16 GB", "台", "")
    assert row.issues == []
    assert row.conclusion == CONCLUSION_OK


def test_valve_existing_code_still_audited_against_new_standard():
    """阀门/法兰不受编码豁免：编码在库也必须按要素审核。"""
    row = _row("51012345", "不锈钢球阀", "DN25", "个", "")
    assert row.category == "valve"
    assert row.conclusion == CONCLUSION_WARN
    joined = "；".join(row.issues)
    assert "公称压力" in joined
    assert "执行标准" in joined


def test_valve_with_catalog_code_and_full_elements_skips():
    """阀门要素齐全且编码在库 → 通过（有编码在库）直接下单。"""
    row = _row("51012345", "不锈钢球阀", "Q11F DN25 PN16 RF 304 HG", "个", "")
    assert row.conclusion == CONCLUSION_SKIP
    assert row.issues == []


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


def test_flange_full_elements_in_spec_pass():
    """用户口径：名称只写"不锈钢法兰"，要素全在规格列也通过。"""
    row = _row("", "不锈钢法兰", "PL DN125 PN16 RF 304 GB", "片", "")
    assert row.issues == []
    assert row.conclusion == CONCLUSION_OK


def test_national_standard_marker_satisfies_standard():
    """「国标」视同 GB 执行标准，不再报缺项。"""
    row = _row("", "碳钢涡轮蝶阀、DN500", "D41H-16C/DN500/PN16国标", "台", "")
    assert row.issues == []
    assert row.conclusion == CONCLUSION_OK


def test_chinese_descriptions_equal_abbreviations():
    """中文描述与缩写等价：直径/通径=DN、公称压力=PN、凸面=RF、不锈钢=材质。"""
    row = _row("", "球阀", "直径25 公称压力16 国标", "台", "")
    assert row.issues == []
    assert row.conclusion == CONCLUSION_OK
    flange = _row("", "不锈钢法兰", "PL 通径80 公称压力16 凸面 锻钢 国标", "片", "")
    assert flange.issues == []
    assert flange.conclusion == CONCLUSION_OK


def test_flange_gasket_is_not_flange():
    """法兰垫（片）是配套件不是法兰本体：不按法兰审核、不进结果。"""
    assert _classify("四氟法兰垫", "DN100（大内径）") == "plain"
    assert _row("", "四氟法兰垫", "DN100（大内径）", "个", "") is None
    assert _row("", "四氟法兰垫片", "DN200", "个", "") is None


def test_non_valve_flange_rows_are_excluded():
    """仅审阀门与法兰：仪表/普通五金/无名称行返回 None，不进结果。"""
    assert _row("", "压力变送器", "量程 0.1-3M 防爆", "台", "") is None
    assert _row("", "螺丝", "", "盒", "") is None
    assert _row("51012345", "随便写的名称", "", "", "") is None
    assert _row("51012345", "", "DN25", "", "") is None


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
        ],
        skipped_rows=0,
    )
    assert result.counts == {
        "skip": 1,
        "ok": 0,
        "warn": 1,
        "bad": 0,
    }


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
    # 仅阀门行进结果；"随便写的名称"（普通五金）不预审
    assert len(result.rows) == 1
    assert result.counts['warn'] == 1

    filled = review.build_grid_review_workbook(grid, result=result)
    workbook = load_workbook(BytesIO(filled))
    worksheet = workbook.active
    assert worksheet.cell(row=1, column=5).value == '预审结论'
    assert worksheet.cell(row=1, column=6).value == '缺项提示'
    assert worksheet.cell(row=2, column=5).value == '需补项'
    assert worksheet.cell(row=3, column=5).value is None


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
    # 结论列按绿/黄填色（skip 同为通过绿）
    fill = out.cell(row=2, column=3).fill
    assert fill.fill_type == 'solid'
    assert str(fill.start_color.rgb).endswith('C6EFCE')


def test_fill_plan_review_workbook_conclusion_colors():
    """结论列颜色：绿=通过、黄=需补；预审范围外的行结论留空不填色。"""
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
            # skip：阀门要素齐全且编码在库 → 绿
            _review_row(
                2, '51012345', '不锈钢球阀', 'Q11F DN25 PN16 RF 304 HG', '个', '',
                _catalog(),
            ),
            # warn：阀门缺 PN 与执行标准 → 黄
            _review_row(3, '', '气动球阀', 'DN50', '台', '', _catalog()),
            # ok：法兰要素齐全、无编码 → 绿
            _review_row(
                5, '', '不锈钢法兰', 'PL DN80 PN16 RF 304 HG', '片', '', _catalog(),
            ),
            # 第 4 行（预审范围外）不进结果 → 结论列留空
        ],
        skipped_rows=0,
    )
    filled = review.fill_plan_review_workbook(content, result=result)
    out = load_workbook_review(BytesIO(filled))

    def fill_color(row: int) -> str:
        return str(out.cell(row=row, column=3).fill.start_color.rgb)

    assert out.cell(row=2, column=3).value == '通过（有编码在库）'
    assert out.cell(row=2, column=3).fill.fill_type == 'solid'
    assert fill_color(2).endswith('C6EFCE')  # skip → 绿
    assert out.cell(row=3, column=3).value == '需补项'
    assert fill_color(3).endswith('FFEB9C')  # warn → 黄
    assert out.cell(row=4, column=3).value is None
    assert out.cell(row=4, column=3).fill.fill_type is None
    assert out.cell(row=5, column=3).value == '通过（必填项齐全）'
    assert fill_color(5).endswith('C6EFCE')  # ok → 绿


def test_fill_plan_review_workbook_single_issue_column():
    """合并下载口径：只追加「缺项/问题」一列，通过行留空但保留结论底色。"""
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
            _review_row(
                2, '51012345', '不锈钢球阀', 'Q11F DN25 PN16 RF 304 HG', '个', '',
                _catalog(),
            ),
            _review_row(3, '', '气动球阀', 'DN50', '台', '', _catalog()),
        ],
        skipped_rows=0,
    )
    filled = review.fill_plan_review_workbook(
        content, result=result, include_conclusion=False
    )
    out = load_workbook_review(BytesIO(filled))
    assert out.cell(row=1, column=3).value == '缺项/问题'
    assert out.max_column == 3
    # 通过行：缺项留空、绿色底
    assert out.cell(row=2, column=3).value in (None, '')
    assert str(out.cell(row=2, column=3).fill.start_color.rgb).endswith('C6EFCE')
    # 缺项行：写缺项内容、黄色底
    assert '公称压力' in (out.cell(row=3, column=3).value or '')
    assert str(out.cell(row=3, column=3).fill.start_color.rgb).endswith('FFEB9C')


def load_workbook_review(buffer):
    from openpyxl import load_workbook as lw
    return lw(buffer).active
