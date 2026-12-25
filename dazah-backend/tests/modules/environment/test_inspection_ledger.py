from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.core.exceptions import AppException
from app.core.llm.exceptions import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.environment import inspection_ledger
from app.modules.environment.inspection_ledger import (
    build_view,
    classify_option,
    display_value,
    explain_hits,
    inspection_notice,
    normalize_tabs,
    notify_is_due,
    parse_ledger_url,
    parse_number,
)
from app.modules.environment.inspection_notify import (
    day_is_complete,
    sent_table_ids,
)


def test_base_link_keeps_the_token_and_table() -> None:
    token, table_id, is_wiki = parse_ledger_url(
        "https://example.feishu.cn/base/V87RbwiFsa1GTmsehgaceGhGnYf?table=tblA"
    )
    assert token == "V87RbwiFsa1GTmsehgaceGhGnYf"
    assert table_id == "tblA"
    assert is_wiki is False


def test_blank_or_unknown_link_is_rejected() -> None:
    with pytest.raises(AppException) as blank:
        parse_ledger_url("  ")
    assert blank.value.detail_msg["error_code"] == "ENVIRONMENT_INSPECTION_LINK"
    with pytest.raises(AppException) as unknown:
        parse_ledger_url("https://example.com/sheets/abc")
    assert unknown.value.status_code == 422


def test_duplicate_or_empty_tabs_cannot_be_saved() -> None:
    with pytest.raises(AppException) as empty:
        normalize_tabs("app", [])
    assert empty.value.detail_msg["error_code"] == "ENVIRONMENT_INSPECTION_TABS"
    with pytest.raises(AppException) as duplicate:
        normalize_tabs(
            "app",
            [
                {"table_id": "tblA", "tab_name": "101"},
                {"table_id": "tblA", "tab_name": "重复"},
            ],
        )
    assert duplicate.value.status_code == 422


def test_option_classes_keep_operating_states_quiet() -> None:
    assert classify_option("尾气喷淋运行", "异常") == "anomaly"
    assert classify_option("车间门窗", "未关闭") == "anomaly"
    assert classify_option("出口浓度是否超标", "是") == "anomaly"
    assert classify_option("出口浓度是否超标", "否") == "normal"
    assert classify_option("机柜正压是否达标", "否") == "anomaly"
    assert classify_option("机柜正压是否达标", "是") == "normal"
    assert classify_option("环保设施跑冒滴漏", "有") == "anomaly"
    assert classify_option("A塔状态", "吸附") == "neutral"
    assert classify_option("B炉状态", "停炉大修") == "neutral"
    assert classify_option("是否换水", "正在换水") == "neutral"
    assert classify_option("尾气处理设施", "") == "empty"
    assert classify_option("在线数据", "标准范围内正常波动") == "normal"
    assert classify_option("尾气处理设施", "待观察") == "unknown"


def test_people_cells_keep_names_only() -> None:
    shown = display_value([{"id": "ou_secret", "name": "吴义龙"}])
    assert shown == "吴义龙"
    assert "ou_secret" not in shown
    assert parse_number("4.1") == 4.1
    assert parse_number("换水中") is None
    assert parse_number(10.3) == 10.3


def _view(today: date, records: list[dict[str, Any]]) -> dict[str, Any]:
    fields = [
        {"field_name": "日期", "ui_type": "DateTime"},
        {"field_name": "原文", "ui_type": "Text"},
        {"field_name": "异常情况", "ui_type": "Text"},
        {"field_name": "汇报人 (人员 )", "ui_type": "User"},
        {"field_name": "尾气喷淋运行", "ui_type": "SingleSelect"},
        {"field_name": "A塔状态", "ui_type": "SingleSelect"},
        {"field_name": "喷淋pH实测", "ui_type": "Number"},
        {"field_name": "出口温度℃", "ui_type": "Number"},
        {"field_name": "空气流量", "ui_type": "Text"},
        {"field_name": "污水池压力Pa", "ui_type": "Number"},
    ]
    return build_view("201二车间", fields, records, today=today)


def test_rules_mark_options_notes_rise_and_gap_without_zeros() -> None:
    records = []
    for index, value in enumerate((1, 1, 1, 2, 3, 5)):
        day = f"2026-11-{index + 1:02d}"
        records.append(
            {
                "record_id": f"rec{index}",
                "fields": {
                    "日期": day,
                    "尾气喷淋运行": ["运行正常"] if index else ["异常"],
                    "A塔状态": ["吸附"],
                    "喷淋pH实测": value,
                    "出口温度℃": value,
                    "空气流量": "4.1" if index == 0 else "不是数字",
                    "污水池压力Pa": -10 - index,
                    "异常情况": "1号喷淋泵机封漏水" if index == 0 else None,
                    "汇报人 (人员 )": [{"id": "ou_secret", "name": "景文成"}],
                    "原文": "巡检",
                },
            }
        )
    view = _view(date(2026, 12, 13), records)
    assert "ou_secret" not in str(view["rows"])
    assert "原文" not in view["columns"]
    assert "巡检" not in str(view["rows"])
    reporter = view["rows"][0]["values"]["汇报人 (人员 )"]
    assert reporter == [{"name": "景文成", "avatar_url": ""}]
    positions = {item["position"] for item in view["hits"]}
    assert "尾气喷淋运行" in positions
    assert "异常情况" in positions
    assert "上报" in positions
    assert "A塔状态" not in positions
    assert "污水池压力Pa" not in positions
    ph_hits = [item for item in view["hits"] if item["position"] == "喷淋pH实测"]
    assert ph_hits
    assert all("超出标准" in item["text"] for item in ph_hits)
    assert all(item["condition"] != "rising" for item in view["hits"])
    flow = next(item for item in view["numeric"] if item["name"] == "空气流量")
    assert flow["points"] == [
        {"date": "2026-11-01", "value": 4.1, "outlier": False, "trend": False}
    ]
    assert 0 not in [point["value"] for point in flow["points"]]
    pressure = next(item for item in view["numeric"] if item["name"] == "污水池压力Pa")
    assert pressure["points"]
    gap = next(item for item in view["hits"] if item["condition"] == "gap")
    assert "201二车间" in gap["rule_text"]


def test_a_missing_day_in_the_middle_is_not_a_gap() -> None:
    records = [
        {"record_id": "a", "fields": {"日期": "2026-12-01", "出口温度℃": 1}},
        {"record_id": "b", "fields": {"日期": "2026-12-12", "出口温度℃": 1}},
    ]
    view = _view(date(2026, 12, 13), records)
    assert all(item["condition"] != "gap" for item in view["hits"])


def test_103_workshop_uses_the_written_limits() -> None:
    view = build_view(
        "103车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "环保螺旋板温度℃", "ui_type": "Number"},
            {"field_name": "楼顶压变Pa", "ui_type": "Number"},
            {"field_name": "通RTO管道压变Pa", "ui_type": "Number"},
            {"field_name": "一部净空居还原电位mV", "ui_type": "Number"},
            {"field_name": "一部碱洗塔pH", "ui_type": "Text"},
        ],
        [
            {
                "record_id": "bad",
                "fields": {
                    "日期": "2026-12-01",
                    "环保螺旋板温度℃": 35,
                    "楼顶压变Pa": -0.31,
                    "通RTO管道压变Pa": -1201,
                    "一部净空居还原电位mV": 1001,
                    "一部碱洗塔pH": "9.9",
                },
            },
            {
                "record_id": "ok",
                "fields": {
                    "日期": "2026-12-02",
                    "环保螺旋板温度℃": 34,
                    "楼顶压变Pa": -0.3,
                    "通RTO管道压变Pa": -1200,
                    "一部净空居还原电位mV": 200,
                    "一部碱洗塔pH": "10",
                },
            },
        ],
        today=date(2026, 12, 13),
    )
    by_name = {item["name"]: item for item in view["numeric"]}
    assert by_name["环保螺旋板温度℃"]["standard"] == "小于35"
    assert by_name["楼顶压变Pa"]["standard"] == "不低于-0.3"
    assert by_name["通RTO管道压变Pa"]["standard"] == "不低于-1200"
    assert by_name["一部净空居还原电位mV"]["standard"] == "200–1000"
    assert by_name["一部碱洗塔pH"]["standard"] == "不低于10"
    for name in by_name:
        marked = [
            point["date"] for point in by_name[name]["points"] if point["outlier"]
        ]
        assert marked == ["2026-12-01"]


def test_duola_pool_vacuum_and_lel_alarms() -> None:
    view = build_view(
        "102及201二多拉车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "102污水池压力Pa", "ui_type": "Number"},
            {"field_name": "LEL浓度mg/m³", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "bad",
                "fields": {
                    "日期": "2026-12-01",
                    "102污水池压力Pa": -9,
                    "LEL浓度mg/m³": 3001,
                },
            },
            {
                "record_id": "ok",
                "fields": {
                    "日期": "2026-12-02",
                    "102污水池压力Pa": -10,
                    "LEL浓度mg/m³": 3000,
                },
            },
        ],
        today=date(2026, 12, 13),
    )
    by_name = {item["name"]: item for item in view["numeric"]}
    assert by_name["102污水池压力Pa"]["standard"] == "负压不低于10"
    assert by_name["LEL浓度mg/m³"]["standard"] == "高报警3000，高高报警3500"
    for series in by_name.values():
        marked = [point["date"] for point in series["points"] if point["outlier"]]
        assert marked == ["2026-12-01"]


def test_201_third_workshop_uses_the_monitoring_hydrocarbon_limit() -> None:
    view = build_view(
        "201-3车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "非甲烷总烃hg/m³", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "high",
                "fields": {"日期": "2026-12-01", "非甲烷总烃hg/m³": 60.1},
            },
            {
                "record_id": "ok",
                "fields": {"日期": "2026-12-02", "非甲烷总烃hg/m³": 60},
            },
        ],
        today=date(2026, 12, 13),
    )
    series = view["numeric"][0]
    assert series["standard"] == "不超过60"
    marked = [point["date"] for point in series["points"] if point["outlier"]]
    assert marked == ["2026-12-01"]


def test_201_second_workshop_uses_spray_and_adsorption_limits() -> None:
    view = build_view(
        "201二车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "喷淋pH实测", "ui_type": "Number"},
            {"field_name": "风机转速实测r/min", "ui_type": "Number"},
            {"field_name": "出口压力实测Pa", "ui_type": "Number"},
            {"field_name": "出口浓度实测PPm", "ui_type": "Number"},
            {"field_name": "机柜正压实测KPa", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "out",
                "fields": {
                    "日期": "2026-11-01",
                    "喷淋pH实测": 9.9,
                    "风机转速实测r/min": 399,
                    "出口压力实测Pa": -201,
                    "出口浓度实测PPm": 2001,
                    "机柜正压实测KPa": 301,
                },
            },
            {
                "record_id": "ok",
                "fields": {
                    "日期": "2026-11-02",
                    "喷淋pH实测": 10,
                    "风机转速实测r/min": 800,
                    "出口压力实测Pa": 1000,
                    "出口浓度实测PPm": 2000,
                    "机柜正压实测KPa": 100,
                },
            },
        ],
        today=date(2026, 12, 13),
    )
    by_name = {item["name"]: item for item in view["numeric"]}
    assert by_name["喷淋pH实测"]["standard"] == "10–14"
    assert by_name["风机转速实测r/min"]["limits"] == [400.0, 800.0]
    assert by_name["出口压力实测Pa"]["standard"] == "-200–1000"
    assert by_name["出口浓度实测PPm"]["standard"] == "不超过2000"
    assert by_name["机柜正压实测KPa"]["limits"] == [100.0, 300.0]
    for series in by_name.values():
        marked = [point["date"] for point in series["points"] if point["outlier"]]
        assert marked == ["2026-11-01"]


def test_201_first_workshop_uses_adsorption_and_outlet_limits() -> None:
    view = build_view(
        "201一车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "A塔顶温度℃", "ui_type": "Number"},
            {"field_name": "出气LEL浓度mg/m³", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "high",
                "fields": {
                    "日期": "2026-11-01",
                    "A塔顶温度℃": 61,
                    "出气LEL浓度mg/m³": 2001,
                },
            },
            {
                "record_id": "ok",
                "fields": {
                    "日期": "2026-11-02",
                    "A塔顶温度℃": 32.3,
                    "出气LEL浓度mg/m³": 2000,
                },
            },
        ],
        today=date(2026, 12, 13),
    )
    by_name = {item["name"]: item for item in view["numeric"]}
    assert by_name["A塔顶温度℃"]["standard"] == "不超过60"
    assert by_name["出气LEL浓度mg/m³"]["standard"] == "不超过2000"
    assert [
        point["date"] for point in by_name["A塔顶温度℃"]["points"] if point["outlier"]
    ] == ["2026-11-01"]
    assert [
        point["date"]
        for point in by_name["出气LEL浓度mg/m³"]["points"]
        if point["outlier"]
    ] == ["2026-11-01"]


def test_named_standards_mark_points_outside_the_band() -> None:
    heat = build_view(
        "101与102车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "101换热器出口温度℃", "ui_type": "Number"},
            {"field_name": "102还原电位mV", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "hot",
                "fields": {
                    "日期": "2026-12-01",
                    "101换热器出口温度℃": 31,
                    "102还原电位mV": 199,
                },
            },
            {
                "record_id": "ok",
                "fields": {
                    "日期": "2026-12-02",
                    "101换热器出口温度℃": 16,
                    "102还原电位mV": 461,
                },
            },
        ],
        today=date(2026, 12, 13),
    )
    by_name = {item["name"]: item for item in heat["numeric"]}
    assert by_name["101换热器出口温度℃"]["standard"] == "不超过30"
    assert by_name["101换热器出口温度℃"]["limits"] == [30.0]
    assert by_name["102还原电位mV"]["limits"] == [200.0, 800.0]
    hot_days = [
        point["date"]
        for point in by_name["101换热器出口温度℃"]["points"]
        if point["outlier"]
    ]
    assert hot_days == ["2026-12-01"]
    potential_days = [
        point["date"]
        for point in by_name["102还原电位mV"]["points"]
        if point["outlier"]
    ]
    assert potential_days == ["2026-12-01"]
    assert by_name["102还原电位mV"]["standard"] == "200–800"

    ph = build_view(
        "203苯丙车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "203一车间次氯酸钠塔PH", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "low",
                "fields": {"日期": "2026-11-06", "203一车间次氯酸钠塔PH": 6.9},
            },
            {
                "record_id": "ok",
                "fields": {"日期": "2026-11-07", "203一车间次氯酸钠塔PH": 7},
            },
        ],
        today=date(2026, 12, 13),
    )
    series = ph["numeric"][0]
    assert series["standard"] == "不低于7"
    assert series["limits"] == [7.0]
    assert [point["date"] for point in series["points"] if point["outlier"]] == [
        "2026-11-06"
    ]


def test_notify_stays_due_after_the_chosen_minute_until_it_finishes() -> None:
    shanghai = ZoneInfo("Asia/Shanghai")
    at_time = datetime(2026, 12, 14, 8, 30, tzinfo=shanghai)
    later = datetime(2026, 12, 14, 9, 15, tzinfo=shanghai)
    before = datetime(2026, 12, 14, 8, 29, tzinfo=shanghai)
    today = date(2026, 12, 14)
    assert notify_is_due("08:30", at_time, None) is True
    assert notify_is_due("08:30", later, None) is True
    assert notify_is_due("08:30", before, None) is False
    assert notify_is_due("18:00", at_time, None) is False
    assert notify_is_due("", at_time, None) is False
    assert notify_is_due("08:30", later, today) is False
    same_day = {"day": "2026-12-14", "tables": ["tblA"]}
    previous = {"day": "2026-12-13", "tables": ["tblA"]}
    assert sent_table_ids(same_day, today) == {"tblA"}
    assert sent_table_ids(previous, today) == set()
    assert day_is_complete(set(), {"tblA"}) is False
    assert day_is_complete({"tblA", "tblB"}, {"tblA"}) is False
    assert day_is_complete({"tblA"}, {"tblA"}) is True


def test_notice_combines_standard_breaches_and_missing_places() -> None:
    today = date(2026, 12, 14)
    reported = build_view(
        "203苯丙车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "203一车间次氯酸钠塔PH", "ui_type": "Number"},
            {"field_name": "203楼顶风机转速HZ", "ui_type": "Number"},
            {"field_name": "A塔时长min", "ui_type": "Number"},
            {"field_name": "尾气处理设施", "ui_type": "SingleSelect"},
        ],
        [
            {
                "record_id": "today",
                "fields": {
                    "日期": "2026-12-14",
                    "203一车间次氯酸钠塔PH": 6.9,
                    "A塔时长min": 30,
                },
            }
        ],
        today=today,
    )
    quiet = build_view(
        "201一车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "A塔顶温度℃", "ui_type": "Number"},
        ],
        [{"record_id": "old", "fields": {"日期": "2026-11-06", "A塔顶温度℃": 40}}],
        today=today,
    )
    notes = inspection_notice(
        [("203苯丙车间", reported), ("201一车间", quiet)],
        today,
    )
    assert [note.splitlines()[0] for note in notes] == [
        "车间：203苯丙车间",
        "车间：201一车间",
    ]
    reported_note, quiet_note = notes
    assert "日期：2026-12-14" in reported_note
    assert "超出标准" in reported_note
    assert "当前值：6.9" in reported_note
    assert "标准：不低于7" in reported_note
    assert "项目：203楼顶风机转速HZ" in reported_note
    assert "项目：尾气处理设施" in reported_note
    assert "判定：未巡查" in reported_note
    assert "1.\n时间：" in reported_note
    assert "2.\n时间：" in reported_note
    assert "今天没有巡查记录，最近一条是2026-11-06" in quiet_note
    assert "时长" not in reported_note
    assert reported_note.index("超出标准") < reported_note.index("未巡查")


def test_idle_tower_and_legacy_spray_stay_out_of_the_notice() -> None:
    today = date(2026, 12, 14)
    first = build_view(
        "201一车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "A塔状态", "ui_type": "SingleSelect"},
            {"field_name": "B塔状态", "ui_type": "SingleSelect"},
            {"field_name": "A塔顶温度℃", "ui_type": "Number"},
            {"field_name": "B塔顶温度℃", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "today",
                "fields": {
                    "日期": "2026-12-14",
                    "A塔状态": ["运行正常"],
                    "B塔状态": ["干燥"],
                    "A塔顶温度℃": 24,
                    "B塔顶温度℃": 70,
                },
            }
        ],
        today=today,
    )
    duola = build_view(
        "102及201二多拉车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "201二尾气喷淋设施", "ui_type": "SingleSelect"},
            {"field_name": "201二尾气喷淋塔", "ui_type": "SingleSelect"},
        ],
        [{"record_id": "today", "fields": {"日期": "2026-12-14"}}],
        today=today,
    )
    notes = inspection_notice(
        [("201一车间", first), ("102及201二多拉车间", duola)],
        today,
    )
    first = next(note for note in notes if note.startswith("车间：201一车间"))
    duola_note = next(
        note for note in notes if note.startswith("车间：102及201二多拉车间")
    )
    assert "超出标准" in first
    assert "当前值：70" in first
    assert "未巡查" not in first
    assert "201二尾气喷淋设施" in duola_note
    assert "尾气喷淋塔" not in duola_note


def test_missed_today_still_lists_the_latest_standard_breach() -> None:
    today = date(2026, 12, 14)
    view = build_view(
        "201一车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "A塔顶温度℃", "ui_type": "Number"},
        ],
        [{"record_id": "old", "fields": {"日期": "2026-11-06", "A塔顶温度℃": 61}}],
        today=today,
    )
    notes = inspection_notice([("201一车间", view)], today)
    assert len(notes) == 1
    assert "今天没有巡查记录，最近一条是2026-11-06" in notes[0]
    assert "超出标准" in notes[0]
    assert "时间：2026-11-06" in notes[0]
    assert "当前值：61" in notes[0]


def test_hidden_spiral_blank_is_not_missing_but_a_breach_is() -> None:
    today = date(2026, 12, 14)
    blank = build_view(
        "103车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "环保螺旋板温度℃", "ui_type": "Number"},
            {"field_name": "楼顶压变Pa", "ui_type": "Number"},
        ],
        [{"record_id": "today", "fields": {"日期": "2026-12-14", "楼顶压变Pa": -0.2}}],
        today=today,
    )
    assert inspection_notice([("103车间", blank)], today) == []
    hot = build_view(
        "103车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "环保螺旋板温度℃", "ui_type": "Number"},
            {"field_name": "楼顶压变Pa", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "today",
                "fields": {
                    "日期": "2026-12-14",
                    "环保螺旋板温度℃": 36,
                    "楼顶压变Pa": -0.2,
                },
            }
        ],
        today=today,
    )
    notes = inspection_notice([("103车间", hot)], today)
    assert len(notes) == 1
    assert "超出标准" in notes[0]
    assert "当前值：36" in notes[0]
    assert "1.\n时间：" not in notes[0]
    assert "未巡查" not in notes[0]


def test_203_reduction_potential_stays_off_the_page() -> None:
    fields = [
        {"field_name": "日期", "ui_type": "DateTime"},
        {"field_name": "203一车间还原电位mV", "ui_type": "Number"},
        {"field_name": "203一车间次氯酸钠塔PH", "ui_type": "Number"},
        {"field_name": "203二车间次氯酸钠塔PH", "ui_type": "Number"},
        {"field_name": "203楼顶风机转速HZ", "ui_type": "Number"},
    ]
    records = [
        {
            "record_id": "r",
            "fields": {
                "日期": "2026-11-06",
                "203一车间还原电位mV": 300,
                "203一车间次氯酸钠塔PH": 8.5,
                "203二车间次氯酸钠塔PH": 8,
                "203楼顶风机转速HZ": 35,
            },
        }
    ]
    hidden = build_view("203苯丙车间", fields, records, today=date(2026, 12, 13))
    assert "203一车间还原电位mV" not in hidden["columns"]
    names = {item["name"]: item["unit"] for item in hidden["numeric"]}
    assert "203一车间还原电位mV" not in names
    assert names["203一车间次氯酸钠塔PH"] == "PH"
    assert names["203楼顶风机转速HZ"] == "HZ"
    kept = build_view(
        "101与102车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "102还原电位mV", "ui_type": "Number"},
        ],
        [{"record_id": "r", "fields": {"日期": "2026-12-12", "102还原电位mV": 461}}],
        today=date(2026, 12, 13),
    )
    assert "102还原电位mV" in kept["columns"]


def test_inside_standard_spikes_stay_marked_as_trend() -> None:
    records = [
        {
            "record_id": f"r{index}",
            "fields": {
                "日期": f"2026-08-{(index % 28) + 1:02d}"
                if index < 28
                else f"2026-09-{index - 27:02d}",
                "通RTO管道压变Pa": -800,
            },
        }
        for index in range(50)
    ]
    records.append(
        {
            "record_id": "spike",
            "fields": {"日期": "2026-10-01", "通RTO管道压变Pa": 8000},
        }
    )
    view = build_view(
        "103车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "通RTO管道压变Pa", "ui_type": "Number"},
        ],
        records,
        today=date(2026, 12, 13),
    )
    series = view["numeric"][0]
    assert series["standard"] == "不低于-1200"
    spike = next(point for point in series["points"] if point["date"] == "2026-10-01")
    assert spike["outlier"] is False
    assert spike["trend"] is True


def test_standard_wins_when_trend_band_is_wider() -> None:
    records = [
        {
            "record_id": f"r{index}",
            "fields": {
                "日期": f"2026-08-{(index % 28) + 1:02d}"
                if index < 28
                else f"2026-09-{index - 27:02d}",
                "通RTO管道压变Pa": -800 if index < 40 else -200,
            },
        }
        for index in range(50)
    ]
    records.append(
        {
            "record_id": "over",
            "fields": {"日期": "2026-10-01", "通RTO管道压变Pa": -1300},
        }
    )
    view = build_view(
        "103车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "通RTO管道压变Pa", "ui_type": "Number"},
        ],
        records,
        today=date(2026, 12, 13),
    )
    point = next(
        item for item in view["numeric"][0]["points"] if item["date"] == "2026-10-01"
    )
    assert point["outlier"] is True
    assert point["trend"] is False
    hit = next(
        item
        for item in view["hits"]
        if item["date"] == "2026-10-01" and item["position"] == "通RTO管道压变Pa"
    )
    assert "超出标准" in hit["text"]


def test_outlier_is_outside_six_standard_deviations() -> None:
    from app.modules.environment.inspection_ledger import _outlier_dates

    steady = [
        (f"2026-01-{index + 1:02d}", 8.0 if index % 2 == 0 else 12.0)
        for index in range(50)
    ]
    mild = [*steady, ("2026-03-01", 11.0), ("2026-03-02", 10.0)]
    points = [*steady, ("2026-03-01", 800.0), ("2026-03-02", 10.0)]
    assert _outlier_dates(mild) == set()
    assert _outlier_dates(points) == {"2026-03-01"}
    assert _outlier_dates([("2026-01-01", 10.0), ("2026-01-02", 10.0)]) == set()


def test_spike_is_higher_than_its_neighbors() -> None:
    records = []
    for index, value in enumerate((1, 1, 1, 1, 10, 1)):
        records.append(
            {
                "record_id": f"s{index}",
                "fields": {"日期": f"2026-12-{index + 1:02d}", "出口温度℃": value},
            }
        )
    view = _view(date(2026, 12, 6), records)
    spikes = [
        item
        for item in view["hits"]
        if item["position"] == "出口温度℃" and item["condition"] == "anomaly"
    ]
    assert spikes == []
    temperature = next(item for item in view["numeric"] if item["name"] == "出口温度℃")
    marked = [point["date"] for point in temperature["points"] if point["outlier"]]
    assert marked == []


def test_hits_follow_the_same_six_sigma_rule_as_the_chart() -> None:
    records = [
        {
            "record_id": f"r{index}",
            "fields": {
                "日期": f"2026-08-{(index % 28) + 1:02d}"
                if index < 28
                else f"2026-09-{index - 27:02d}",
                "出口温度℃": 10,
            },
        }
        for index in range(50)
    ]
    records.append(
        {
            "record_id": "spike",
            "fields": {"日期": "2026-10-01", "出口温度℃": 800},
        }
    )
    view = _view(date(2026, 12, 13), records)
    temperature = next(item for item in view["numeric"] if item["name"] == "出口温度℃")
    marked = [point["date"] for point in temperature["points"] if point["outlier"]]
    hits = [
        item["date"]
        for item in view["hits"]
        if item["position"] == "出口温度℃" and item["condition"] == "anomaly"
    ]
    assert marked == ["2026-10-01"]
    assert hits == ["2026-10-01"]


def test_trend_band_moves_when_history_grows() -> None:
    fields = [
        {"field_name": "日期", "ui_type": "DateTime"},
        {"field_name": "通RTO管道压变Pa", "ui_type": "Number"},
    ]

    def records(count: int) -> list[dict[str, object]]:
        rows = [
            {
                "record_id": f"r{index}",
                "fields": {
                    "日期": f"2026-08-{(index % 28) + 1:02d}"
                    if index < 28
                    else f"2026-09-{index - 27:02d}",
                    "通RTO管道压变Pa": -800,
                },
            }
            for index in range(count)
        ]
        rows.append(
            {
                "record_id": "peak",
                "fields": {"日期": "2026-10-01", "通RTO管道压变Pa": 1411.3},
            }
        )
        return rows

    short = build_view("103车间", fields, records(12), today=date(2026, 12, 13))
    long = build_view("103车间", fields, records(50), today=date(2026, 12, 13))
    short_peak = next(
        point
        for point in short["numeric"][0]["points"]
        if point["date"] == "2026-10-01"
    )
    long_peak = next(
        point for point in long["numeric"][0]["points"] if point["date"] == "2026-10-01"
    )
    assert short_peak["trend"] is False
    assert long_peak["trend"] is True


def test_hidden_runtime_columns_stay_out_of_hits() -> None:
    view = build_view(
        "103车间",
        [
            {"field_name": "日期", "ui_type": "DateTime"},
            {"field_name": "一部喷淋塔已运行小时", "ui_type": "Number"},
            {"field_name": "楼顶压变Pa", "ui_type": "Number"},
        ],
        [
            {
                "record_id": "r1",
                "fields": {
                    "日期": "2026-12-24",
                    "一部喷淋塔已运行小时": 300,
                    "楼顶压变Pa": -0.31,
                },
            }
        ],
        today=date(2026, 12, 24),
    )
    positions = {item["position"] for item in view["hits"]}
    assert "一部喷淋塔已运行小时" not in positions
    assert "楼顶压变Pa" in positions


def test_unknown_option_is_logged_and_not_a_hit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    records = [
        {
            "record_id": "u",
            "fields": {"日期": "2026-12-12", "尾气喷淋运行": ["待观察"]},
        }
    ]
    with caplog.at_level("INFO"):
        view = _view(date(2026, 12, 13), records)
    assert all(item["position"] != "尾气喷淋运行" for item in view["hits"])
    assert "待观察" in caplog.text
    assert "token" not in caplog.text


@pytest.mark.asyncio
async def test_explanation_replaces_only_matching_hits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hits = [
        {
            "date": "2026-11-05",
            "position": "尾气喷淋运行",
            "condition": "anomaly",
            "rule_text": "201二车间的尾气喷淋运行在2026-11-05为异常",
            "text": "201二车间的尾气喷淋运行在2026-11-05为异常",
        }
    ]

    async def chat_json(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {
            "items": [
                {
                    "date": "2026-11-05",
                    "position": "尾气喷淋运行",
                    "summary": "喷淋当天标成异常",
                },
                {"date": "2026-01-01", "position": "别处", "summary": "不该出现"},
            ]
        }

    monkeypatch.setattr(inspection_ledger, "explain_hits", explain_hits)
    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", chat_json)
    explained = await explain_hits(hits)
    assert explained[0]["text"] == "喷淋当天标成异常"
    assert explained[0]["rule_text"].startswith("201二车间")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        LLMConfigError("missing"),
        LLMOutputError("bad"),
        LLMRateLimitError("slow"),
        LLMProviderError("down"),
        TimeoutError("timed out"),
    ],
)
async def test_explanation_failures_keep_the_rule_text(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    hits = [
        {
            "date": "2026-11-05",
            "position": "尾气喷淋运行",
            "condition": "anomaly",
            "rule_text": "规则结论",
            "text": "规则结论",
        }
    ]

    async def chat_json(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise error

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", chat_json)
    explained = await explain_hits(hits)
    assert explained[0]["text"] == "规则结论"
    assert "missing" not in explained[0]["text"]
    assert "raw_response" not in str(explained)


@pytest.mark.asyncio
async def test_explanation_is_skipped_when_nothing_matched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    async def chat_json(*_args: object, **_kwargs: object) -> dict[str, object]:
        nonlocal called
        called = True
        return {"items": []}

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", chat_json)
    assert await explain_hits([]) == []
    assert called is False


@pytest.mark.asyncio
async def test_unbound_and_unknown_table_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def missing(_session: object) -> tuple[object, list[dict[str, str]]]:
        raise inspection_ledger.inspection_error(
            422, "尚未在环保设置中绑定巡查台账", "ENVIRONMENT_INSPECTION_UNBOUND"
        )

    monkeypatch.setattr(inspection_ledger, "_require_binding", missing)
    with pytest.raises(AppException) as caught:
        await inspection_ledger.list_tabs(None)  # type: ignore[arg-type]
    assert caught.value.detail_msg["error_code"] == "ENVIRONMENT_INSPECTION_UNBOUND"

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblA", "tab_name": "201二车间"}
        ]

    monkeypatch.setattr(inspection_ledger, "_require_binding", binding)
    with pytest.raises(AppException) as unknown:
        await inspection_ledger.list_records(None, "tblOther")  # type: ignore[arg-type]
    assert unknown.value.detail_msg["error_code"] == "ENVIRONMENT_INSPECTION_TABLE"


class _Result:
    def __init__(self, model: object) -> None:
        self.model = model

    def scalars(self) -> _Result:
        return self

    def first(self) -> object:
        return self.model


class _Session:
    def __init__(self, model: object = None) -> None:
        self.model = model
        self.committed = False

    async def execute(self, _statement: object) -> _Result:
        return _Result(self.model)

    def add(self, model: object) -> None:
        self.model = model

    async def commit(self) -> None:
        self.committed = True


@pytest.mark.asyncio
async def test_save_and_failed_connection_do_not_echo_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session()
    saved = await inspection_ledger.save_config(
        session,  # type: ignore[arg-type]
        app_token=" app ",
        tables=[{"table_id": "tblA", "tab_name": "201二车间"}],
    )
    assert saved["app_token"] == "app"
    assert session.committed is True

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli", "secret-value"

    class FakeClient:
        async def list_fields(self, _table_id: str) -> list[object]:
            raise RuntimeError("rejected secret-value")

    monkeypatch.setattr(inspection_ledger, "_credentials", credentials)
    monkeypatch.setattr(
        inspection_ledger, "_client", lambda *_args, **_kwargs: FakeClient()
    )
    result = await inspection_ledger.test_config(session)  # type: ignore[arg-type]
    assert result["success"] is False
    assert "secret-value" not in str(result["message"])


@pytest.mark.asyncio
async def test_resolve_lists_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    async def credentials(_session: object) -> tuple[str, str]:
        return "cli", "secret-value"

    class FakeClient:
        async def list_tables(self) -> list[dict[str, str]]:
            return [{"table_id": "tblA", "name": "201二车间"}]

    monkeypatch.setattr(inspection_ledger, "_credentials", credentials)
    monkeypatch.setattr(
        inspection_ledger, "_client", lambda *_args, **_kwargs: FakeClient()
    )
    resolved = await inspection_ledger.resolve_ledger_url(
        _Session(),  # type: ignore[arg-type]
        "https://example.feishu.cn/base/abc",
    )
    assert resolved["tables"] == [{"table_id": "tblA", "table_name": "201二车间"}]
    assert "secret-value" not in str(resolved)


def test_wiki_link_is_marked() -> None:
    token, table_id, is_wiki = parse_ledger_url(
        "https://example.feishu.cn/wiki/wikcnToken?table=tblA"
    )
    assert token == "wikcnToken"
    assert table_id == "tblA"
    assert is_wiki is True


@pytest.mark.asyncio
async def test_missing_credentials_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def missing(_session: object) -> None:
        return None

    monkeypatch.setattr(
        "app.modules.safety.public_api.shared_feishu_credentials", missing
    )
    with pytest.raises(AppException) as caught:
        await inspection_ledger.resolve_ledger_url(
            _Session(),  # type: ignore[arg-type]
            "https://example.feishu.cn/base/abc",
        )
    assert caught.value.detail_msg["error_code"] == "ENVIRONMENT_INSPECTION_CREDENTIALS"


@pytest.mark.asyncio
async def test_series_and_records_read_the_local_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    session = _Session(
        SimpleNamespace(
            app_token="app",
            tables=[{"table_id": "tblHot", "tab_name": "热动站"}],
            last_tested_at=None,
            last_test_status="",
            last_test_error="",
        )
    )

    async def snapshot(_session: object, table_id: str) -> SimpleNamespace:
        assert table_id == "tblHot"
        return SimpleNamespace(
            fields=[
                {"field_name": "日期", "ui_type": "DateTime"},
                {"field_name": "A炉状态", "ui_type": "SingleSelect"},
            ],
            records=[
                {
                    "record_id": "r1",
                    "fields": {
                        "日期": today.isoformat(),
                        "A炉状态": ["运行正常"],
                    },
                }
            ],
        )

    monkeypatch.setattr(inspection_ledger, "_snapshot", snapshot)
    records = await inspection_ledger.list_records(
        session,  # type: ignore[arg-type]
        "tblHot",
    )
    assert records["rows"][0]["values"]["A炉状态"] == "运行正常"
    series = await inspection_ledger.list_series(
        session,  # type: ignore[arg-type]
        "tblHot",
    )
    assert series["numeric"] == []
    assert series["status"][0]["name"] == "A炉状态"
    analysis = await inspection_ledger.list_analysis(
        session,  # type: ignore[arg-type]
        "tblHot",
        explain=False,
    )
    assert analysis["hits"] == []


@pytest.mark.asyncio
async def test_api_handlers_return_service_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import inspection_api

    async def payload(*_args: object, **_kwargs: object) -> dict[str, bool]:
        return {"ok": True}

    for name in (
        "read_config",
        "save_config",
        "resolve_ledger_url",
        "test_config",
        "sync_ledger",
        "list_tabs",
        "list_records",
        "list_series",
        "list_analysis",
        "list_notifications",
    ):
        monkeypatch.setattr(inspection_api, name, payload)
    session = _Session()
    config = inspection_api.InspectionConfigIn(app_token="app", tables=[])
    resolve = inspection_api.InspectionResolveIn(
        url="https://example.feishu.cn/base/abc"
    )
    handlers = [
        inspection_api.get_inspection_config(session),  # type: ignore[arg-type]
        inspection_api.put_inspection_config(config, session),  # type: ignore[arg-type]
        inspection_api.post_inspection_resolve(resolve, session),  # type: ignore[arg-type]
        inspection_api.post_inspection_test(session),  # type: ignore[arg-type]
        inspection_api.post_inspection_sync(session),  # type: ignore[arg-type]
        inspection_api.get_inspection_tabs(session),  # type: ignore[arg-type]
        inspection_api.get_inspection_records("tblA", session),  # type: ignore[arg-type]
        inspection_api.get_inspection_series("tblA", session),  # type: ignore[arg-type]
        inspection_api.get_inspection_analysis("tblA", False, session),  # type: ignore[arg-type]
        inspection_api.get_inspection_notifications("tblA", session),  # type: ignore[arg-type]
    ]
    for handler in handlers:
        response = await handler
        assert response.status_code == 200


def test_notice_bookkeeping_ignores_other_days_and_blank_ids() -> None:
    from app.modules.environment.inspection_notify import (
        day_is_complete,
        sent_table_ids,
    )

    today = date(2026, 12, 14)
    assert sent_table_ids({"day": "2026-12-13", "tables": ["tblA"]}, today) == set()
    assert sent_table_ids({"day": "2026-12-14", "tables": "tblA"}, today) == set()
    assert sent_table_ids(
        {"day": "2026-12-14", "tables": ["tblA", "", None]}, today
    ) == {"tblA"}
    assert day_is_complete(set(), {"tblA"}) is False
    assert day_is_complete({"tblA"}, {"tblA"}) is True


@pytest.mark.asyncio
async def test_unread_table_notice_says_the_record_was_not_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import inspection_notify

    async def missing(_session: object, _table_id: str) -> dict[str, object]:
        raise AppException(status_code=502, detail="down")

    monkeypatch.setattr(inspection_notify, "_load_view", missing)
    text = await inspection_notify._table_notice(
        None,  # type: ignore[arg-type]
        {"table_id": "tblA", "tab_name": "201二车间"},
        date(2026, 12, 14),
    )
    assert "未巡查" in text
    assert "201二车间" in text


@pytest.mark.asyncio
async def test_missing_snapshot_is_reported_as_unsynced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def selected(_session: object, table_id: str) -> tuple[object, str, str]:
        return SimpleNamespace(app_token="app"), table_id, "热动站"

    async def missing(_session: object, _table_id: str) -> None:
        return None

    monkeypatch.setattr(inspection_ledger, "_selected", selected)
    monkeypatch.setattr(inspection_ledger, "_snapshot", missing)
    with pytest.raises(AppException) as caught:
        await inspection_ledger.list_records(
            None,  # type: ignore[arg-type]
            "tblHot",
        )
    assert caught.value.detail_msg["error_code"] == "ENVIRONMENT_INSPECTION_UNSYNCED"


@pytest.mark.asyncio
async def test_sync_writes_snapshots_and_keeps_the_previous_copy_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = SimpleNamespace(
        table_id="tblB",
        tab_name="旧热动站",
        fields=[],
        records=[],
        synced_at=None,
        is_deleted=False,
    )
    stale = SimpleNamespace(table_id="tblGone", is_deleted=False)

    class _Scalars:
        def __init__(self, row: object) -> None:
            self._row = row

        def first(self) -> object:
            return self._row

        def all(self) -> object:
            return self._row

    class _Result:
        def __init__(self, row: object) -> None:
            self._row = row

        def scalars(self) -> _Scalars:
            return _Scalars(self._row)

    class _Session:
        def __init__(self) -> None:
            self.calls = 0
            self.added: list[object] = []
            self.committed = False

        async def execute(self, *_args: object, **_kwargs: object) -> _Result:
            self.calls += 1
            if self.calls == 1:
                return _Result(None)
            if self.calls == 2:
                return _Result(existing)
            return _Result([stale, existing])

        def add(self, row: object) -> None:
            self.added.append(row)

        async def commit(self) -> None:
            self.committed = True

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblA", "tab_name": "201二车间"},
            {"table_id": "tblB", "tab_name": "热动站"},
            {"table_id": "tblC", "tab_name": "污水站"},
        ]

    async def fetch(
        _session: object, table_id: str
    ) -> tuple[list[object], list[dict[str, object]]]:
        if table_id == "tblC":
            raise AppException(status_code=502, message="飞书不可用")
        return (
            [{"field_name": "日期"}, "skip"],
            [{"record_id": table_id, "fields": {"日期": "2026-12-24"}}],
        )

    monkeypatch.setattr(inspection_ledger, "_require_binding", binding)
    monkeypatch.setattr(inspection_ledger, "_fetch_table", fetch)
    session = _Session()
    result = await inspection_ledger.sync_ledger(session)  # type: ignore[arg-type]
    assert session.committed is True
    assert result["synced"] == 2
    assert result["failed"] == ["污水站"]
    assert "未更新：污水站" in str(result["message"])
    created = session.added[0]
    assert created.table_id == "tblA"
    assert created.fields == [{"field_name": "日期"}]
    assert existing.tab_name == "热动站"
    assert existing.records[0]["record_id"] == "tblB"
    assert stale.is_deleted is True


@pytest.mark.asyncio
async def test_scheduled_inspection_snapshot_swallows_binding_and_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core import database

    class _Session:
        def __init__(self) -> None:
            self.rolled_back = False

        async def rollback(self) -> None:
            self.rolled_back = True

    session = _Session()

    class _Factory:
        async def __aenter__(self) -> _Session:
            return session

        async def __aexit__(self, *_args: object) -> bool:
            return False

    monkeypatch.setattr(database, "async_session_factory", lambda: _Factory())

    async def ok(_session: object) -> dict[str, object]:
        return {"synced": 1}

    async def unbound(_session: object) -> dict[str, object]:
        raise inspection_ledger.inspection_error(
            422, "尚未绑定", "ENVIRONMENT_INSPECTION_UNBOUND"
        )

    async def broken(_session: object) -> dict[str, object]:
        raise RuntimeError("db")

    monkeypatch.setattr(inspection_ledger, "sync_ledger", ok)
    await inspection_ledger.run_inspection_snapshot_sync()
    monkeypatch.setattr(inspection_ledger, "sync_ledger", unbound)
    await inspection_ledger.run_inspection_snapshot_sync()
    monkeypatch.setattr(inspection_ledger, "sync_ledger", broken)
    await inspection_ledger.run_inspection_snapshot_sync()
    assert session.rolled_back is True
