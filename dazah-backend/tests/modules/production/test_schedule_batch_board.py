"""看板「批次实时状态」的判定规则（纯逻辑，不连库）：

- 展示范围：距接种时间不超过 24 小时、放罐窗口还没结束；
- 时刻"实际优先、排产兜底"，还没到时间的实际值不生效；
- 阶段推演（种子 → 二级种子 → 发酵 → 倒罐 → 放罐），只给日期的产品按日粒度；
- 已培养时长：发酵阶段从进罐起算，种子阶段从进当前种子罐起算；
- 弃种登记、其他异常登记、发酵罐检修标注；
- 两批一组（他汀）成组，供前端合并居中。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from uuid import uuid4

import pytest

from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.modules.production.schedule_batch_board import build_batch_rows
from app.modules.production.schedule_planned_events import (
    DUMP,
    FERMENT,
    SEED,
    SEED_SECONDARY,
    TURN,
    PlannedEvent,
)


def _ev(
    stage: str, batch_no: str, tank: str, day: int, hhmm: int | None = None
) -> PlannedEvent:
    """12 月某天的安排；hhmm 为 None 表示排产表只给了日期。"""
    moment = time(hhmm // 100, hhmm % 100) if hhmm is not None else None
    return PlannedEvent(stage, batch_no, tank, date(2026, 12, day), moment)


def _fa_events() -> list[PlannedEvent]:
    """L-苯丙氨酸：每天一批，种子 1 天、发酵约 3 天、放罐 10:00。"""
    plan = {  # 批号尾号: (种子日, 进罐日, 发酵罐, 放罐日)
        19: (2, 3, "302A", 6),
        20: (3, 4, "302A", 7),
        21: (4, 5, "304A", 8),
        22: (5, 6, "304A", 9),
        23: (6, 7, "302A", 10),
        24: (7, 8, "302A", 11),
    }
    events: list[PlannedEvent] = []
    for seq, (seed_day, ferm_day, tank, dump_day) in plan.items():
        batch_no = f"FA263{seq}"
        events += [
            _ev(SEED, batch_no, "201A", seed_day, 2000),
            _ev(FERMENT, batch_no, tank, ferm_day, 2100),
            _ev(DUMP, batch_no, tank, dump_day, 1000),
        ]
    return events


def _mv_events() -> list[PlannedEvent]:
    """美伐他汀：26101/26102 两批一组（倒罐进 301A），26103 直放。"""
    events: list[PlannedEvent] = []
    for suffix, tank in (("01", "401B"), ("02", "402B")):
        batch_no = f"MV-261{suffix}"
        events += [
            _ev(SEED, batch_no, "201A", 1, 1100),
            _ev(FERMENT, batch_no, tank, 2, 1400),
            _ev(TURN, batch_no, "301A", 5, 2300),
            _ev(DUMP, batch_no, "301A", 8, 800),
        ]
    events += [
        _ev(SEED, "MV-26103", "201A", 2, 1100),
        _ev(FERMENT, "MV-26103", "403B", 3, 1400),
        _ev(DUMP, "MV-26103", "403B", 9, 800),
    ]
    return events


def _record(
    batch_no: str | None,
    anomaly_type: str,
    reason: str,
    event_date: date,
    *,
    voided: bool = False,
) -> ScheduleAnomalyRecord:
    return ScheduleAnomalyRecord(
        id=uuid4(),
        product_code="FA",
        batch_no=batch_no,
        tank_no=None,
        stage=None,
        anomaly_type=anomaly_type,
        event_date=event_date,
        reason=reason,
        voided_at=datetime(2026, 12, 6, 18, 0) if voided else None,
        void_reason="登记重复" if voided else None,
    )


def _build(product: str, events: list[PlannedEvent], now: datetime, **kwargs):
    return build_batch_rows(
        product_code=product,
        events=events,
        actuals=kwargs.pop("actuals", []),
        anomalies=kwargs.pop("anomalies", []),
        maintenance=kwargs.pop("maintenance", []),
        tanks=kwargs.pop("tanks", []),
        now=now,
        **kwargs,
    )


def test_rows_follow_stage_by_effective_time() -> None:
    """在途批次按接种时间先后排；阶段跟着排产时刻走，放罐窗口内算放罐。"""
    rows = _build("FA", _fa_events(), datetime(2026, 12, 7, 11, 0))

    # FA26319 放罐窗口已结束，不再展示；FA26324 今晚才接种，算待接种
    assert [row["batch_no"] for row in rows] == [
        "FA26320",
        "FA26321",
        "FA26322",
        "FA26323",
        "FA26324",
    ]
    assert [row["stage"] for row in rows] == [DUMP, FERMENT, FERMENT, SEED, None]
    row = rows[2]
    assert row["steps"] == [SEED, FERMENT, DUMP]
    assert row["seed"] == {
        "tank_no": "201A",
        "plan_at": "2026-12-05T20:00:00",
        "actual_at": None,
    }
    assert row["ferment"] == {
        "tank_no": "304A",
        "plan_at": "2026-12-06T21:00:00",
        "actual_at": None,
    }
    assert row["dump"] == {
        "tank_no": "304A",
        "plan_at": "2026-12-09T10:00:00",
        "actual_at": None,
    }
    # 已培养 = 现在 − 进罐时刻；计划总周期 = 计划放罐 − 计划进罐
    assert row["cultured_hours"] == 14.0
    assert row["cycle_hours"] == 61.0
    assert rows[0]["cultured_hours"] == 62.0
    assert rows[1]["cultured_hours"] == 38.0
    # 种子阶段：从接种起算（12-06 20:00 至今 15 小时），总周期同样按排产给出；
    # 今晚才接种的没有培养时长
    assert (rows[3]["cultured_hours"], rows[3]["cycle_hours"]) == (15.0, 61.0)
    assert (rows[4]["cultured_hours"], rows[4]["cycle_hours"]) == (None, 61.0)
    assert rows[3]["ferment"] is not None
    assert all("start_at" not in item for item in rows)


def test_actual_times_take_over_once_reached() -> None:
    """实际时刻已到就用实际值；还没到的实际值不生效。"""
    actuals = [
        {"batch_no": "FA26321", "inoculated_at": "2026-12-05T18:30:00"},
        # 写到未来的实际移种：维持排产推演
        {"batch_no": "FA26322", "inoculated_at": "2026-12-08T08:00:00"},
    ]
    rows = _build("FA", _fa_events(), datetime(2026, 12, 7, 11, 0), actuals=actuals)

    early = next(row for row in rows if row["batch_no"] == "FA26321")
    assert early["ferment"]["actual_at"] == "2026-12-05T18:30:00"
    assert early["ferment"]["plan_at"] == "2026-12-05T21:00:00"
    assert early["cultured_hours"] == 40.5
    future = next(row for row in rows if row["batch_no"] == "FA26322")
    assert future["ferment"]["actual_at"] is None
    assert future["cultured_hours"] == 14.0

    # 实际放罐已到：阶段为放罐，培养时长冻结在实际放罐时刻；窗口结束后不在途
    dumped = [{"batch_no": "FA26321", "dumped_at": "2026-12-07T10:30:00"}]
    rows = _build("FA", _fa_events(), datetime(2026, 12, 7, 11, 0), actuals=dumped)
    row = next(item for item in rows if item["batch_no"] == "FA26321")
    assert (row["stage"], row["dump"]["actual_at"]) == (DUMP, "2026-12-07T10:30:00")
    assert row["cultured_hours"] == 37.5
    rows = _build("FA", _fa_events(), datetime(2026, 12, 7, 12, 30), actuals=dumped)
    assert all(item["batch_no"] != "FA26321" for item in rows)


def test_date_only_plan_runs_by_day() -> None:
    """DR 排产表只给日期：时刻按日下发，放罐当天算放罐中，次日起不在途。"""
    events = [
        _ev(SEED, "中试-2630", "B202", 3),
        _ev(FERMENT, "中试-2630", "B304", 5),
        _ev(DUMP, "中试-2630", "B305", 8),
    ]
    tanks = [{"tank_no": "B305", "status": "idle", "batch_no": None}]
    rows = _build("DR", events, datetime(2026, 12, 7, 15, 0), tanks=tanks)
    assert len(rows) == 1
    assert rows[0]["stage"] == FERMENT
    assert rows[0]["ferment"]["plan_at"] == "2026-12-05"
    assert rows[0]["dump"]["plan_at"] == "2026-12-08"
    assert rows[0]["cultured_hours"] == 63.0
    assert rows[0]["cycle_hours"] == 72.0
    # 发酵阶段检修操作对着发酵罐；放罐当天对着放罐罐
    assert rows[0]["action_tank_no"] == "B304"

    dumping = _build("DR", events, datetime(2026, 12, 8, 9, 0), tanks=tanks)[0]
    assert (dumping["stage"], dumping["action_tank_no"]) == (DUMP, "B305")
    assert dumping["tank"] is tanks[0]

    assert _build("DR", events, datetime(2026, 12, 9, 0, 0)) == []


def test_abandoned_registration_marks_the_batch() -> None:
    """种子阶段登记了"弃种"：该批标成弃种并带上原因；作废的登记不算。"""
    anomalies = [
        _record("26322", "abandoned", "镜检染菌，弃种", date(2026, 12, 6)),
        _record("26323", "abandoned", "登记错了", date(2026, 12, 6), voided=True),
    ]
    rows = _build("FA", _fa_events(), datetime(2026, 12, 7, 11, 0), anomalies=anomalies)

    abandoned = next(row for row in rows if row["batch_no"] == "FA26322")
    assert abandoned["abandoned"] is True
    assert abandoned["abandon_reason"] == "镜检染菌，弃种"
    # 弃种登记本身不再重复出现在异常列表里
    assert abandoned["anomalies"] == []
    kept = next(row for row in rows if row["batch_no"] == "FA26323")
    assert (kept["abandoned"], kept["abandon_reason"]) == (False, None)


def test_other_registrations_are_listed_on_the_batch() -> None:
    """批号对得上的其他异常登记（含只写编号）挂到该批；对不上的不影响。"""
    anomalies = [
        _record("26321", "delayed", "等料", date(2026, 12, 5)),
        _record("FA26322", "contamination", "取样异常", date(2026, 12, 6)),
        _record("FA26999", "reduced", "别的批", date(2026, 12, 6)),
    ]
    rows = _build("FA", _fa_events(), datetime(2026, 12, 7, 11, 0), anomalies=anomalies)

    assert next(r for r in rows if r["batch_no"] == "FA26321")["anomalies"] == [
        {"anomaly_type": "delayed", "type_label": "延后", "reason": "等料"}
    ]
    assert next(r for r in rows if r["batch_no"] == "FA26322")["anomalies"] == [
        {"anomaly_type": "contamination", "type_label": "染菌", "reason": "取样异常"}
    ]
    assert next(r for r in rows if r["batch_no"] == "FA26323")["anomalies"] == []


def test_paired_batches_share_group_and_turn_stage() -> None:
    """美伐他汀两批一组：同组批号相邻并带同一个组号；倒罐阶段的罐取倒罐目的罐。"""
    rows = _build("MV", _mv_events(), datetime(2026, 12, 6, 10, 0))

    assert [row["batch_no"] for row in rows] == ["MV-26101", "MV-26102", "MV-26103"]
    assert [row["group_id"] for row in rows] == ["g0", "g0", None]
    assert rows[0]["stage"] == TURN
    assert rows[0]["turn"] == {
        "tank_no": "301A",
        "plan_at": "2026-12-05T23:00:00",
        "actual_at": None,
    }
    # 倒罐后继续按原移种时刻累计培养时长
    assert rows[0]["cultured_hours"] == 92.0
    assert rows[0]["steps"] == [SEED, FERMENT, TURN, DUMP]
    # 直放批没有倒罐这一步
    assert rows[2]["steps"] == [SEED, FERMENT, DUMP]
    assert rows[2]["turn"] is None
    # 组内批号的差别在倒罐前的发酵罐
    assert [row["ferment"]["tank_no"] for row in rows[:2]] == ["401B", "402B"]


def test_composite_actual_record_applies_to_each_sub_batch() -> None:
    """两批一组只录一条复合批号记录：每个子批都按它取实际时刻。"""
    actuals = [{"batch_no": "MV-26101/102", "inoculated_at": "2026-12-02T15:00:00"}]
    rows = _build("MV", _mv_events(), datetime(2026, 12, 6, 10, 0), actuals=actuals)

    assert [row["ferment"]["actual_at"] for row in rows] == [
        "2026-12-02T15:00:00",
        "2026-12-02T15:00:00",
        None,
    ]


def test_maintenance_and_tank_row_attach_to_the_ferment_tank() -> None:
    """发酵罐标了检修：带上检修备注和该罐的罐状态行（操作按钮沿用其条件）。"""
    tanks = [
        {
            "tank_no": "401B",
            "status": "maintenance",
            "batch_no": None,
            "inoculate_at": None,
            "cultured_hours": None,
            "cycle_hours": None,
            "dump_at": None,
            "note": "检修：更换轴封",
        },
        {
            "tank_no": "402B",
            "status": "running",
            "batch_no": "MV-26102",
            "inoculate_at": "2026-12-02T14:00:00",
            "cultured_hours": 92.0,
            "cycle_hours": 138.0,
            "dump_at": "2026-12-08T08:00:00",
            "note": "运行中",
        },
    ]
    maintenance = [
        {
            "id": "m1",
            "tank_no": "401B",
            "reason": "更换轴封",
            "started_at": None,
            "expected_recovery_date": "2026-12-09",
        }
    ]
    # 12-03 10:00：26101/26102 还在各自的发酵罐，26103 在种子罐（今晚才进 403B）
    rows = _build(
        "MV",
        _mv_events(),
        datetime(2026, 12, 3, 10, 0),
        tanks=tanks,
        maintenance=maintenance,
    )

    assert rows[0]["maintenance"] == {
        "tank_no": "401B",
        "note": "检修：更换轴封，预计12-09恢复",
    }
    assert rows[0]["tank"] is tanks[0]
    assert rows[1]["maintenance"] is None
    assert rows[1]["tank"] is tanks[1]
    assert rows[2]["tank"] is None
    assert [row["action_tank_no"] for row in rows] == ["401B", "402B", "403B"]

    # 12-06 10:00：26101 已于 12-05 23:00 倒罐进 301A，检修操作对象跟着换罐
    later = _build(
        "MV",
        _mv_events(),
        datetime(2026, 12, 6, 10, 0),
        tanks=tanks,
        maintenance=maintenance,
    )
    assert later[0]["action_tank_no"] == "301A"
    assert later[0]["maintenance"] is None
    assert later[0]["tank"] is None


def test_action_flags_follow_stage_and_tank_state() -> None:
    """操作按钮是否可用：确认移种看阶段和移种日；标记检修看批次所在罐。"""
    tanks = [
        {
            "tank_no": "302A",
            "status": "maintenance",
            "batch_no": None,
            "inoculate_at": None,
            "cultured_hours": None,
            "cycle_hours": None,
            "dump_at": None,
            "note": "检修：清理罐内结垢",
        }
    ]
    anomalies = [_record("26322", "abandoned", "镜检染菌，弃种", date(2026, 12, 5))]
    rows = _build(
        "FA",
        _fa_events(),
        datetime(2026, 12, 7, 11, 0),
        tanks=tanks,
        anomalies=anomalies,
    )
    actions = {row["batch_no"]: row["actions"] for row in rows}

    # 已在发酵罐的可以确认移种；今晚 21:00 才进罐的今天就能提前确认；
    # 明天才进罐的、已进入放罐的、弃种的都不行
    assert actions["FA26321"] == {
        "confirm_inoculation": True,
        "mark_maintenance": True,
        "release_maintenance": False,
    }
    assert actions["FA26323"]["confirm_inoculation"] is True
    assert actions["FA26324"]["confirm_inoculation"] is False
    assert actions["FA26320"]["confirm_inoculation"] is False
    assert actions["FA26322"] == {
        "confirm_inoculation": False,
        "mark_maintenance": False,
        "release_maintenance": False,
    }
    by_no = {row["batch_no"]: row for row in rows}
    assert by_no["FA26321"]["confirm_batch_no"] == "FA26321"
    # 所在罐（302A）正在检修：按钮变为解除检修，不再提供标记检修
    assert actions["FA26320"] == {
        "confirm_inoculation": False,
        "mark_maintenance": False,
        "release_maintenance": True,
    }
    assert actions["FA26323"]["release_maintenance"] is True
    assert by_no["FA26323"]["confirm_batch_no"] == "FA26323"


def test_paired_batches_submit_one_composite_actual_record() -> None:
    """两批一组确认移种：组内两行都指向同一个复合批号；倒罐后不再提供确认。"""
    tanks = [
        {
            "tank_no": tank,
            "status": "running",
            "batch_no": batch_no,
            "batch_nos": [batch_no],
            "composite_batch_no": "MV-26101/102",
            "inoculate_at": "2026-12-02T14:00:00",
            "cultured_hours": 1.0,
            "cycle_hours": 138.0,
            "dump_at": "2026-12-08T08:00:00",
            "note": "运行中",
        }
        for tank, batch_no in (("401B", "MV-26101"), ("402B", "MV-26102"))
    ]
    rows = _build("MV", _mv_events(), datetime(2026, 12, 2, 15, 0), tanks=tanks)

    assert [row["confirm_batch_no"] for row in rows] == [
        "MV-26101/102",
        "MV-26101/102",
        None,
    ]
    turned = _build("MV", _mv_events(), datetime(2026, 12, 6, 10, 0), tanks=tanks)
    assert all(row["actions"]["confirm_inoculation"] is False for row in turned[:2])


def test_three_level_product_shows_secondary_seed() -> None:
    """霉酚酸三级发酵：一级种子 → 二级种子 → 发酵 → 放罐。"""
    events = [
        _ev(SEED, "MC26120", "101", 4, 800),
        _ev(SEED_SECONDARY, "MC26120", "201", 5, 800),
        _ev(FERMENT, "MC26120", "301", 6, 2000),
        _ev(DUMP, "MC26120", "301", 12, 1000),
    ]
    rows = _build("MC", events, datetime(2026, 12, 5, 12, 0))

    assert rows[0]["steps"] == [SEED, SEED_SECONDARY, FERMENT, DUMP]
    assert rows[0]["stage"] == SEED_SECONDARY
    assert rows[0]["seed2"]["tank_no"] == "201"
    assert rows[0]["group_id"] is None
    # 已培养从进当前种子罐起算：二级种子 08:00 进罐，12:00 已培养 4 小时
    assert rows[0]["cultured_hours"] == 4.0
    earlier = _build("MC", events, datetime(2026, 12, 4, 12, 0))
    assert earlier[0]["stage"] == SEED
    # 一级种子阶段同理：12-04 08:00 接种，12:00 已培养 4 小时
    assert earlier[0]["cultured_hours"] == 4.0


def test_mc_composite_batches_form_a_group() -> None:
    """霉酚酸复合批号（排产表写作 26246/47）：共用种子罐、分别进两台罐，成一组。"""
    events: list[PlannedEvent] = []
    for batch_no, tank in (("MC-26246", "A304"), ("MC-26247", "A311")):
        events += [
            _ev(SEED, batch_no, "A102", 6, 1600),
            _ev(SEED_SECONDARY, batch_no, "A203", 8, 1500),
            _ev(FERMENT, batch_no, tank, 9, 1400),
            _ev(DUMP, batch_no, tank, 17, 800),
        ]
    events += [
        _ev(SEED, "MC-26248", "A101", 7, 1600),
        _ev(SEED_SECONDARY, "MC-26248", "A203", 9, 1500),
        _ev(FERMENT, "MC-26248", "A306", 10, 1400),
        _ev(DUMP, "MC-26248", "A306", 18, 800),
    ]
    rows = _build("MC", events, datetime(2026, 12, 10, 12, 0))

    assert [row["batch_no"] for row in rows] == ["MC-26246", "MC-26247", "MC-26248"]
    assert [row["group_id"] for row in rows] == ["g0", "g0", None]
    # 两批的种子安排相同；发酵罐各是各的，检修操作也各对着自己的罐
    assert rows[0]["seed"] == rows[1]["seed"]
    assert [row["ferment"]["tank_no"] for row in rows[:2]] == ["A304", "A311"]
    assert [row["action_tank_no"] for row in rows[:2]] == ["A304", "A311"]


@pytest.mark.parametrize(
    ("product", "batch_no", "clock"),
    [
        ("FA", "FA27001", time(20, 30)),
        ("DR", "中试-27001", None),
        ("MC", "MC-27001", time(16)),
        ("MV", "MV-27001", time(11)),
        ("LV", "LV-27001", time(11)),
    ],
)
def test_upcoming_batch_appears_exactly_24_hours_early(
    product: str, batch_no: str, clock: time | None
) -> None:
    seed = PlannedEvent(SEED, batch_no, "101", date(2027, 1, 1), clock)
    ferment = PlannedEvent(FERMENT, batch_no, "301", date(2027, 1, 3), clock)
    events = [seed, ferment]
    start = seed.at - timedelta(hours=24)
    assert _build(product, events, start - timedelta(seconds=1)) == []
    for now in (start, seed.at - timedelta(seconds=1)):
        (pending,) = _build(product, events, now)
        assert pending["batch_no"] == batch_no
        assert pending["stage"] is None
        assert pending["cultured_hours"] is None
        assert pending["actions"]["confirm_inoculation"] is False
    (active,) = _build(product, events, seed.at)
    assert active["stage"] == SEED
    assert active["cultured_hours"] == 0


def test_without_seed_use_first_ferment_time_across_accounting_periods() -> None:
    events = [_ev(FERMENT, "LV-27001", "303B", 27, 1130)]
    assert _build("LV", events, datetime(2026, 12, 26, 11, 29)) == []
    (pending,) = _build("LV", events, datetime(2026, 12, 26, 11, 30))
    assert pending["stage"] is None
    assert pending["actions"]["confirm_inoculation"] is False
    assert _build("LV", events, datetime(2026, 12, 27, 11, 30))[0]["stage"] == FERMENT


def test_out_of_scope_batches_are_skipped() -> None:
    """放罐已结束、遗留批及没有批次时间线的产品不展示。"""
    # 12-06 23:00：FA26319 已放完罐，FA26324 还有 21 小时接种。
    rows = _build("FA", _fa_events(), datetime(2026, 12, 6, 23, 0))
    assert [row["batch_no"] for row in rows] == [
        "FA26320",
        "FA26321",
        "FA26322",
        "FA26323",
        "FA26324",
    ]
    assert rows[-1]["stage"] is None

    stale = [
        _ev(SEED, "FA26001", "201A", 1, 2000),  # 12-01 接种，之后一直没放罐
        _ev(FERMENT, "FA26001", "302A", 2, 2100),
    ]
    assert _build("FA", stale, datetime(2027, 3, 1)) == []
    assert _build("TY", _fa_events(), datetime(2026, 12, 7, 11, 0)) == []
