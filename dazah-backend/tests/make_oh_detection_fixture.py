"""生成职业健康检测报告合成测试 PDF（tests/fixtures/oh_detection_mini.pdf）。

用 pymupdf 画线成表 + 写入文本，供解析引擎与 API 测试使用；
仅离线运行一次，产物提交仓库，不参与运行时。
"""

from pathlib import Path

import fitz  # pymupdf

OUT = Path(__file__).resolve().parent / "fixtures" / "oh_detection_mini.pdf"

PAGE_W, PAGE_H = 842, 595  # A4 横向


def _draw_table(
    page: fitz.Page,
    x: float,
    y: float,
    col_w: list[float],
    row_h: float,
    rows: list[list[str]],
) -> float:
    """画网格线并写入单元格文本，返回表格底边 y。"""
    total_w = sum(col_w)
    for i in range(len(rows) + 1):
        yy = y + i * row_h
        page.draw_line(fitz.Point(x, yy), fitz.Point(x + total_w, yy), width=0.6)
    xx = x
    xs = [x]
    for w in col_w:
        xx += w
        xs.append(xx)
        bottom = y + row_h * len(rows)
        page.draw_line(fitz.Point(xx, y), fitz.Point(xx, bottom), width=0.6)
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            if not text:
                continue
            rect = fitz.Rect(
                xs[c] + 1.5,
                y + r * row_h + 1.5,
                xs[c + 1] - 1.5,
                y + (r + 1) * row_h - 1.5,
            )
            page.insert_textbox(
                rect,
                text,
                fontname="china-s",
                fontsize=6.5,
                align=fitz.TEXT_ALIGN_CENTER,
            )
    return y + row_h * len(rows)


def build() -> None:
    doc = fitz.open()

    # ── 第 1 页：粉尘双子表 ──
    p1 = doc.new_page(width=PAGE_W, height=PAGE_H)
    p1.insert_textbox(
        fitz.Rect(40, 30, 800, 55),
        "测试制药有限公司职业病危害因素检测报告 TEST-J-2026-001",
        fontname="china-s",
        fontsize=12,
    )
    p1.insert_textbox(
        fitz.Rect(40, 70, 800, 90),
        "表5-2 定点粉尘（总尘）检测结果一览表",
        fontname="china-s",
        fontsize=10,
    )
    dust_rows = [
        [
            "序号",
            "车间",
            "岗位",
            "检测项目",
            "岗位检测结果及判定",
            "",
            "",
            "采样点检测结果及判定",
            "",
            "",
            "",
        ],
        [
            "",
            "",
            "",
            "",
            "CTWA（mg/m3）",
            "PC-TWA（mg/m3）",
            "结果判定",
            "采样点",
            "CPE（mg/m3）",
            "PE（mg/m3）",
            "结果判定",
        ],
        [
            "1",
            "101车间",
            "配料",
            "谷物粉尘",
            "0.93",
            "4",
            "未超标",
            "投料口",
            "7.94",
            "15",
            "未超标",
        ],
        ["2", "", "", "", "", "", "", "二层粉碎", "4.09", "12", "未超标"],
        [
            "3",
            "102车间",
            "包装",
            "其他粉尘",
            "7.14",
            "8",
            "未超标",
            "包装口",
            "24.56",
            "40",
            "未超标",
        ],
    ]
    _draw_table(
        p1, 40, 100, [26, 50, 50, 60, 80, 80, 60, 90, 70, 60, 60], 22, dust_rows
    )
    p1.insert_textbox(
        fitz.Rect(40, 560, 800, 580),
        "宁夏测试检测技术有限公司 0951-0000 第 1 页 共2页",
        fontname="china-s",
        fontsize=9,
    )

    # ── 第 2 页：噪声表（组行/成员行/无LEX组行） ──
    p2 = doc.new_page(width=PAGE_W, height=PAGE_H)
    p2.insert_textbox(
        fitz.Rect(40, 30, 800, 50),
        "测试制药有限公司职业病危害因素检测报告 TEST-J-2026-001",
        fontname="china-s",
        fontsize=12,
    )
    p2.insert_textbox(
        fitz.Rect(40, 65, 800, 85),
        "表5-18 噪声测量结果一览表",
        fontname="china-s",
        fontsize=10,
    )
    noise_rows = [
        [
            "序号",
            "车间",
            "岗位",
            "测量地点",
            "测量值dB（A）",
            "LEX,8h[dB(A)]",
            "LEX,40hdB(A)",
            "职业接触限值dB(A)",
            "判定结果",
        ],
        [
            "1",
            "201车间",
            "值班",
            "3F发酵罐",
            "89.9",
            "81.0",
            "81.2",
            "40h等效声级85dB(A)",
            "未超标（噪声作业岗位）",
        ],
        ["2", "", "", "3F控制室", "64.5", "", "", "", ""],
        ["3", "", "化验", "休息室", "62.1", "", "", "", "未超标（噪声作业岗位）"],
        ["4", "", "", "交接室", "60.5", "", "", "", ""],
    ]
    _draw_table(p2, 40, 95, [30, 60, 50, 90, 80, 80, 80, 110, 110], 22, noise_rows)

    doc.save(str(OUT))
    doc.close()
    print(f"written: {OUT}")


if __name__ == "__main__":
    build()
