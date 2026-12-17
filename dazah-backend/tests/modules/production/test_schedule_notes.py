"""排产备注行提取：从「备注」行读出几号减几批、为什么，生成待确认草稿。"""

from __future__ import annotations

from datetime import date

from app.modules.production import schedule_notes as notes

_DEC_TITLE = "2025年11月27日～2025年12月26日103车间FA450T罐排产"


def _fa_block(title: str, *notes: str) -> list[list]:
    """FA 周期块的骨架：标题、日期表头、几行安排，最后是备注。

    真实表里「备注」标签只写在第一行，后面每条备注各占一行（标签列留空）。
    """
    rows: list[list] = [
        [title],
        ["日期", "2025-11-27", "2025-11-28", "2025-11-29", "2025-11-30"],
        ["进罐批号", "FA26301", "", "FA26302", ""],
    ]
    for number, note in enumerate(notes):
        rows.append(["备注", note] if number == 0 else ["", note])
    rows.append([])
    return rows


def test_numbered_notes_drop_their_numbers_and_each_day_gets_a_draft() -> None:
    rows = _fa_block(
        _DEC_TITLE,
        "1.12月共放罐27批",
        "2.303A异常，5号减一批查罐",
        "3.302A/304A异常，15.16号减2批查罐拆洗",
    )

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    # 「共放罐27批」不是减批备注，不生成草稿
    assert [(d.event_date, d.tank_no, d.stage, d.cut_count) for d in drafts] == [
        (date(2025, 12, 5), "303A", None, 1),
        (date(2025, 12, 15), "302A/304A", None, 1),
        (date(2025, 12, 16), "302A/304A", None, 1),
    ]
    assert drafts[0].text == "303A异常，5号减一批查罐"
    assert drafts[1].text == "302A/304A异常，15.16号减2批查罐拆洗"
    # 同一句备注拆出来的几天共用一个标识：按整句登记 / 忽略
    assert drafts[1].note_key == drafts[2].note_key
    assert drafts[0].note_key != drafts[1].note_key


def test_notes_in_one_cell_or_along_the_label_row_are_read_too() -> None:
    """别的写法也能读：几条写在一格里（换行分开）、或并排写在标签那一行。"""
    one_cell = _fa_block(_DEC_TITLE, "1.12月共放罐27批\n2.303A异常，5号减一批查罐")
    along = _fa_block(_DEC_TITLE)
    along.insert(3, ["备注", "303A异常，5号减一批查罐", "302A异常，6号减一批查罐"])

    assert [
        (d.event_date, d.tank_no)
        for d in notes.extract_note_drafts(one_cell, product_code="FA")
    ] == [(date(2025, 12, 5), "303A")]
    assert [
        (d.event_date, d.tank_no)
        for d in notes.extract_note_drafts(along, product_code="FA")
    ] == [
        (date(2025, 12, 5), "303A"),
        (date(2025, 12, 6), "302A"),
    ]


def test_rows_below_the_notes_are_not_read_as_notes() -> None:
    rows = _fa_block(_DEC_TITLE, "303A异常，5号减一批查罐")
    # 备注下面接着下一段的标签行：不是备注的续行
    rows.insert(4, ["放罐", "303A异常，6号减一批查罐"])

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [d.event_date for d in drafts] == [date(2025, 12, 5)]


def test_single_unnumbered_note_keeps_two_day_dates() -> None:
    """没有序号时不能把「15.16号」的「15.」当成序号删掉。"""
    rows = _fa_block(_DEC_TITLE, "303A异常，15.16号减2批查罐")

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [d.event_date for d in drafts] == [
        date(2025, 12, 15),
        date(2025, 12, 16),
    ]
    assert all(d.text == "303A异常，15.16号减2批查罐" for d in drafts)


def test_seed_note_in_a_cross_month_block_lands_in_the_right_month() -> None:
    rows = _fa_block(
        "2025年12月27日～2026年01月26日103车间FA450T罐排产",
        "1.02月共放罐29批",
        "2.15号种子减一批年跟前检修查罐",
    )
    # 另一个块：结束日以后的大日号属于上一个月
    rows += _fa_block(_DEC_TITLE, "28号发酵罐减一批查罐")

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [(d.event_date, d.stage, d.cut_count) for d in drafts] == [
        (date(2026, 1, 15), "seed", 1),
        (date(2025, 11, 28), "ferment", 1),
    ]


def test_note_with_an_explicit_month_uses_that_month() -> None:
    rows = _fa_block(_DEC_TITLE, "11月30号303A异常减一批")
    # 备注写全了年月日的，以备注为准（不用周期块换算）
    rows += _fa_block(_DEC_TITLE, "2026年1月5号303A异常减一批")

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [d.event_date for d in drafts] == [
        date(2025, 11, 30),
        date(2026, 1, 5),
    ]


def test_month_title_block_reads_day_numbers_in_that_month() -> None:
    rows = [
        ["2026年09月MC放罐计划"],
        ["一级种子罐", "MC-26246/47", ""],
        ["发酵罐", "A304/311", ""],
        ["备注", "A301异常，3号减1批查罐"],
    ]

    drafts = notes.extract_note_drafts(rows, product_code="MC")

    assert [(d.event_date, d.tank_no) for d in drafts] == [(date(2026, 9, 3), "A301")]


def test_note_that_mentions_a_year_is_not_mistaken_for_a_block_title() -> None:
    rows = _fa_block(
        _DEC_TITLE,
        "1.303A异常，5号减一批查罐",
        "2.16号继续查罐（2026年1月处理）减一批",
    )

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [d.event_date for d in drafts] == [
        date(2025, 12, 5),
        date(2025, 12, 16),
    ]


def test_note_without_usable_date_leaves_the_date_for_a_person_to_fill() -> None:
    # 没有周期块标题：日号换算不出日期；「32号」不是有效日号；没写日号
    rows = [["备注", "303A异常，5号减一批查罐"]]
    rows += _fa_block(_DEC_TITLE, "303A异常，32号减一批查罐")
    rows += _fa_block(_DEC_TITLE, "303A异常，减一批查罐")

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [d.event_date for d in drafts] == [None, None, None]
    assert [d.cut_count for d in drafts] == [1, 1, 1]


def test_chinese_numerals_and_day_ranges() -> None:
    rows = _fa_block(_DEC_TITLE, "303A异常，5-6号减两批查罐")
    rows += _fa_block(_DEC_TITLE, "303A异常，7号减三批查罐")
    rows += _fa_block(_DEC_TITLE, "303A异常，8号减十二批查罐")

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [(d.event_date, d.cut_count) for d in drafts] == [
        (date(2025, 12, 5), 1),
        (date(2025, 12, 6), 1),
        # 一天减 3 批、12 批照实记
        (date(2025, 12, 7), 3),
        (date(2025, 12, 8), 12),
    ]


def test_count_that_does_not_split_evenly_is_left_open() -> None:
    rows = _fa_block(_DEC_TITLE, "303A异常，15.16号减3批查罐")

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [(d.event_date, d.cut_count) for d in drafts] == [
        (date(2025, 12, 15), None),
        (date(2025, 12, 16), None),
    ]


def test_other_remarks_and_non_note_rows_are_ignored() -> None:
    rows = _fa_block(_DEC_TITLE, "黄色正常罐批。")
    # 批号行里写了"减批"不算备注行，不去猜
    rows[2][2] = "303A异常减一批"

    assert notes.extract_note_drafts(rows, product_code="FA") == []


def test_the_same_text_keeps_its_key_and_a_changed_text_gets_a_new_one() -> None:
    # 同一句话出现在新一版表里（换了周期块、前面多了序号）：标识不变
    old = _fa_block(_DEC_TITLE, "303A异常，5号减一批查罐")
    new = _fa_block(
        "2025年12月27日～2026年01月26日103车间FA450T罐排产",
        "1.303A异常，5号减一批查罐",
    )
    changed = _fa_block(_DEC_TITLE, "303A异常，5号减一批查罐拆洗")

    old_key = notes.extract_note_drafts(old, product_code="FA")[0].note_key
    new_key = notes.extract_note_drafts(new, product_code="FA")[0].note_key
    changed_key = notes.extract_note_drafts(changed, product_code="FA")[0].note_key

    assert old_key == new_key
    assert changed_key != old_key
    assert old_key != notes.extract_note_drafts(old, product_code="DR")[0].note_key


def test_duplicate_note_text_is_listed_once() -> None:
    rows = _fa_block(_DEC_TITLE, "303A异常，5号减一批查罐")
    rows += _fa_block(_DEC_TITLE, "303A异常，5号减一批查罐")

    assert len(notes.extract_note_drafts(rows, product_code="FA")) == 1


def test_tank_written_as_number_with_jar_suffix_is_read() -> None:
    rows = _fa_block(_DEC_TITLE, "303罐异常，5号减一批查罐")

    drafts = notes.extract_note_drafts(rows, product_code="FA")

    assert [(d.tank_no, d.event_date) for d in drafts] == [("303", date(2025, 12, 5))]
