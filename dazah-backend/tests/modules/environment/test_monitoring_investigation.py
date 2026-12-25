from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.modules.environment.monitoring_analysis import RuleHit
from app.modules.environment.monitoring_cards import (
    investigation_card,
    notification_markdown,
)
from app.modules.environment.monitoring_investigation import (
    handle_monitoring_investigation,
    list_notifications,
    notification_window,
    submit_investigation,
)


class _Result:
    def __init__(self, rows: list[object] | None = None) -> None:
        self._rows = list(rows or [])

    def scalars(self) -> _Result:
        return self

    def first(self) -> object | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[object]:
        return list(self._rows)


class _Session:
    def __init__(self, results: list[_Result]) -> None:
        self._results = list(results)
        self.committed = False

    async def execute(self, *_args: object, **_kwargs: object) -> _Result:
        if not self._results:
            raise AssertionError("unexpected query")
        return self._results.pop(0)

    async def commit(self) -> None:
        self.committed = True


def _hit() -> RuleHit:
    return RuleHit(
        "40164001201528",
        "热动站烟气检测数据",
        "a01013",
        "烟气压力",
        "anomaly",
        datetime(2026, 12, 23, 7, 0, tzinfo=UTC),
        "热动站烟气检测数据的烟气压力高于近期水平",
        -0.12,
        -0.45,
        "N",
    )


def test_notification_text_includes_time_value_baseline_and_standard() -> None:
    text = notification_markdown(_hit())
    assert "时间：2026-12-23 15:00" in text
    assert "站点：热动站烟气检测数据" in text
    assert "项目：烟气压力（a01013）" in text
    assert "当前值：-0.12 kPa" in text
    assert "趋势值：-0.45 kPa" in text
    assert "标准：未设定" in text
    converted = notification_markdown(
        RuleHit(
            "40164001201528",
            "热动站",
            "ZSa21002",
            "氮氧化物折算",
            "anomaly",
            datetime(2026, 12, 23, 7, 0, tzinfo=UTC),
            "超过标准",
            210,
            80,
            "N",
        )
    )
    assert "标准：≤200 mg/m³（基准氧含量 9%）" in converted


def test_investigation_card_asks_for_an_explanation() -> None:
    card = investigation_card("note-1", "时间：2026-12-23 15:00")
    form = card["elements"][1]
    assert form["tag"] == "form"
    field = form["elements"][0]
    assert field["input_type"] == "multiline_text"
    assert field["width"] == "fill"
    assert field["rows"] == 6
    button = form["elements"][1]
    assert button["value"]["module"] == "environment_monitoring"
    assert button["value"]["id"] == "note-1"
    done = investigation_card(
        "note-1",
        "时间：2026-12-23 15:00",
        submitted="已核对仪表",
        submitter="张起智",
    )
    assert "已提交调查说明" in done["elements"][2]["content"]
    assert "张起智：已核对仪表" in done["elements"][2]["content"]
    marked = investigation_card(
        "note-1",
        "时间：2026-12-23 15:00",
        submitted="读数*异常*",
        submitter="张起智",
    )
    assert "读数\\*异常\\*" in marked["elements"][2]["content"]


@pytest.mark.asyncio
async def test_submit_writes_the_explanation_back() -> None:
    row = SimpleNamespace(
        id=uuid4(),
        station_mn="40164001201528",
        detail="时间：2026-12-23 15:00",
        investigation_text="",
        investigated_by="",
        investigated_name="",
        investigated_at=None,
    )
    recipient = SimpleNamespace(display_name="张起智")
    user = SimpleNamespace(name="张起智")
    session = _Session([_Result([row]), _Result([recipient]), _Result([user])])
    result = await submit_investigation(
        session,  # type: ignore[arg-type]
        notification_id=str(row.id),
        open_id="ou_1",
        text="  现场仪表正常  ",
    )
    assert session.committed is True
    assert row.investigation_text == "现场仪表正常"
    assert row.investigated_name == "张起智"
    assert result["toast"]["type"] == "success"
    assert "现场仪表正常" in result["card"]["data"]["elements"][2]["content"]


@pytest.mark.asyncio
async def test_submit_rejects_blank_unknown_and_other_people() -> None:
    session = _Session([])
    blank = await submit_investigation(
        session,  # type: ignore[arg-type]
        notification_id=str(uuid4()),
        open_id="ou_1",
        text="  ",
    )
    assert blank["toast"]["content"] == "请填写调查说明"
    missing = await submit_investigation(
        _Session([_Result([])]),  # type: ignore[arg-type]
        notification_id=str(uuid4()),
        open_id="ou_1",
        text="已看",
    )
    assert missing["toast"]["content"] == "通知记录不存在"
    row = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        detail="说明",
        investigation_text="",
        investigated_name="",
    )
    denied = await submit_investigation(
        _Session([_Result([row]), _Result([])]),  # type: ignore[arg-type]
        notification_id=str(row.id),
        open_id="ou_other",
        text="已看",
    )
    assert denied["toast"]["content"] == "只有该站点的通知接收人可以提交"
    bad_id = await submit_investigation(
        _Session([]),  # type: ignore[arg-type]
        notification_id="not-a-uuid",
        open_id="ou_1",
        text="已看",
    )
    assert bad_id["toast"]["content"] == "通知记录不存在"
    too_long = await submit_investigation(
        _Session([]),  # type: ignore[arg-type]
        notification_id=str(uuid4()),
        open_id="ou_1",
        text="查" * 1001,
    )
    assert too_long["toast"]["content"] == "调查说明不能超过 1000 字"
    done = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        detail="说明",
        investigation_text="已经写过",
        investigated_name="张起智",
    )
    again = await submit_investigation(
        _Session([_Result([done]), _Result([SimpleNamespace(display_name="张起智")])]),  # type: ignore[arg-type]
        notification_id=str(done.id),
        open_id="ou_1",
        text="再写一次",
    )
    assert again["toast"]["content"] == "调查说明已提交"
    fallback = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        detail="说明",
        investigation_text="",
        investigated_by="",
        investigated_name="",
        investigated_at=None,
    )
    named = await submit_investigation(
        _Session(
            [
                _Result([fallback]),
                _Result([SimpleNamespace(display_name="接收人甲")]),
                _Result([]),
            ]
        ),  # type: ignore[arg-type]
        notification_id=str(fallback.id),
        open_id="ou_1",
        text="已看",
    )
    assert named["toast"]["type"] == "success"
    assert fallback.investigated_name == "接收人甲"


@pytest.mark.asyncio
async def test_list_notifications_returns_saved_investigation() -> None:
    row = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        factor_code="a01013",
        condition="anomaly",
        detail="当前值：-0.12 kPa",
        data_time=datetime(2026, 12, 23, 7, 0, tzinfo=UTC),
        investigation_text="已核对",
        investigated_name="张起智",
        investigated_at=datetime(2026, 12, 23, 8, 0, tzinfo=UTC),
        success=True,
    )
    session = _Session([_Result([SimpleNamespace(name="热动站")]), _Result([row])])
    items = await list_notifications(session, mn="MN1")  # type: ignore[arg-type]
    assert items[0]["factor_name"] == "烟气压力"
    assert items[0]["investigation_text"] == "已核对"
    assert items[0]["data_time"] == "2026-12-23 15:00"
    empty = await list_notifications(
        _Session([_Result([]), _Result([])]),  # type: ignore[arg-type]
        mn="MN-missing",
    )
    assert empty == []


@pytest.mark.asyncio
async def test_list_notifications_hides_old_hits_that_the_new_rule_rejects() -> None:
    station_id = uuid4()
    kept = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        factor_code="a34013",
        condition="anomaly",
        detail="旧烟尘通知",
        data_time=datetime(2026, 12, 24, 3, 0, tzinfo=UTC),
        investigation_text="",
        investigated_name="",
        investigated_at=None,
        success=True,
    )
    dropped = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        factor_code="a01013",
        condition="anomaly",
        detail="旧烟气压力通知",
        data_time=datetime(2026, 12, 24, 3, 0, tzinfo=UTC),
        investigation_text="",
        investigated_name="",
        investigated_at=None,
        success=True,
    )
    investigated = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        factor_code="a01013",
        condition="anomaly",
        detail="已调查的旧烟气压力通知",
        data_time=datetime(2026, 12, 23, 7, 0, tzinfo=UTC),
        investigation_text="已核对",
        investigated_name="张起智",
        investigated_at=datetime(2026, 12, 23, 8, 0, tzinfo=UTC),
        success=True,
    )
    readings = [
        SimpleNamespace(
            factor_code="a34013",
            data_time=datetime(2026, 12, 24, hour, 0, tzinfo=UTC),
            value=2.6,
            flag="C" if hour == 3 else "N",
        )
        for hour in range(4)
    ] + [
        SimpleNamespace(
            factor_code="a01013",
            data_time=datetime(2026, 12, 23, 7, 0, tzinfo=UTC),
            value=-0.12,
            flag="N",
        ),
        *[
            SimpleNamespace(
                factor_code="a01013",
                data_time=datetime(2026, 12, 24, hour, 0, tzinfo=UTC),
                value=-0.12,
                flag="N",
            )
            for hour in range(4)
        ],
    ]
    session = _Session(
        [
            _Result([SimpleNamespace(name="热动站", id=station_id)]),
            _Result([kept, dropped, investigated]),
            _Result(readings),
        ]
    )
    items = await list_notifications(session, mn="MN1")  # type: ignore[arg-type]
    assert [item["factor_code"] for item in items] == ["a34013"]
    assert "标记不是正常" in str(items[0]["detail"])
    history = await list_notifications(
        _Session(
            [
                _Result([SimpleNamespace(name="热动站", id=station_id)]),
                _Result([kept, dropped, investigated]),
                _Result(readings),
            ]
        ),  # type: ignore[arg-type]
        mn="MN1",
        history=True,
    )
    assert [item["factor_code"] for item in history] == ["a34013", "a01013"]
    assert history[1]["investigation_text"] == "已核对"


@pytest.mark.asyncio
async def test_rejudge_keeps_rows_without_a_matching_hour() -> None:
    station_id = uuid4()
    undated = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        factor_code="a01013",
        condition="anomaly",
        detail="没有时间",
        data_time=None,
        investigation_text="",
        investigated_name="",
        investigated_at=None,
        success=True,
    )
    missing = SimpleNamespace(
        id=uuid4(),
        station_mn="MN1",
        factor_code="a01013",
        condition="anomaly",
        detail="对不上小时",
        data_time=datetime(2026, 12, 22, 7, 0),
        investigation_text="",
        investigated_name="",
        investigated_at=None,
        success=True,
    )
    session = _Session(
        [
            _Result([SimpleNamespace(name="热动站", id=station_id)]),
            _Result([undated, missing]),
            _Result(
                [
                    SimpleNamespace(
                        factor_code="a01013",
                        data_time=datetime(2026, 12, 24, 3, 0, tzinfo=UTC),
                        value=None,
                        flag="N",
                    ),
                    SimpleNamespace(
                        factor_code="a01013",
                        data_time=datetime(2026, 12, 24, 4, 0),
                        value=-0.12,
                        flag="N",
                    ),
                ]
            ),
        ]
    )
    items = await list_notifications(session, mn="MN1")  # type: ignore[arg-type]
    assert [item["detail"] for item in items] == ["没有时间", "对不上小时"]


def test_notification_window_defaults_to_a_week_and_allows_old_dates() -> None:
    begin, end = notification_window(None, None)
    assert (end - begin).days == 6
    old_begin, old_end = notification_window(end - timedelta(days=400), end)
    assert old_begin == end - timedelta(days=400)
    assert old_end == end


@pytest.mark.asyncio
async def test_card_handler_ignores_other_modules_and_reads_the_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await handle_monitoring_investigation({"action": {"value": {}}}) is None

    captured: dict[str, Any] = {}

    async def fake_submit(session: object, **kwargs: object) -> dict[str, str]:
        del session
        captured.update(kwargs)
        return {"toast": {"type": "success", "content": "ok"}}

    class _Factory:
        async def __aenter__(self) -> object:
            return object()

        async def __aexit__(self, *_args: object) -> bool:
            return False

    monkeypatch.setattr(
        "app.modules.environment.monitoring_investigation.async_session_factory",
        lambda: _Factory(),
    )
    monkeypatch.setattr(
        "app.modules.environment.monitoring_investigation.submit_investigation",
        fake_submit,
    )
    result = await handle_monitoring_investigation(
        {
            "operator": {"open_id": "ou_1"},
            "action": {
                "name": "env_investigate|note-1",
                "form_value": {"investigation": "已核对"},
            },
        }
    )
    assert result == {"toast": {"type": "success", "content": "ok"}}
    assert captured["notification_id"] == "note-1"
    assert captured["text"] == "已核对"
    assert captured["open_id"] == "ou_1"

    async def boom(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise RuntimeError("db")

    monkeypatch.setattr(
        "app.modules.environment.monitoring_investigation.submit_investigation",
        boom,
    )
    failed = await handle_monitoring_investigation(
        {
            "operator": {"open_id": "ou_1"},
            "action": {
                "value": {
                    "module": "environment_monitoring",
                    "id": "note-1",
                },
                "form_value": {"investigation": "已核对"},
            },
        }
    )
    assert failed == {"toast": {"type": "error", "content": "提交失败，请稍后重试"}}
