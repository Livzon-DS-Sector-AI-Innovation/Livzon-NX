from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.modules.environment.inspection_investigation import (
    handle_inspection_investigation,
    inspection_card,
    list_notifications,
    notification_window,
    submit_investigation,
)
from app.modules.environment.inspection_notify import _deliver, _send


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
        self.added: list[object] = []

    async def execute(self, *_args: object, **_kwargs: object) -> _Result:
        if not self._results:
            raise AssertionError("unexpected query")
        return self._results.pop(0)

    def add(self, row: object) -> None:
        self.added.append(row)

    async def flush(self) -> None:
        for row in self.added:
            if getattr(row, "id", None) is None:
                row.id = uuid4()  # type: ignore[attr-defined]

    async def commit(self) -> None:
        self.committed = True


def test_inspection_card_asks_for_an_explanation() -> None:
    card = inspection_card("note-1", "车间：201二车间")
    assert card["header"]["title"]["content"] == "巡查异常调查"
    form = card["elements"][1]
    assert form["tag"] == "form"
    button = form["elements"][1]
    assert button["name"] == "env_inspect|note-1"
    assert button["value"]["module"] == "environment_inspection"
    done = inspection_card(
        "note-1",
        "车间：201二车间",
        submitted="已核对喷淋",
        submitter="张起智",
    )
    assert "已提交调查说明" in done["elements"][2]["content"]
    assert "张起智：已核对喷淋" in done["elements"][2]["content"]


@pytest.mark.asyncio
async def test_submit_writes_the_explanation_back() -> None:
    row = SimpleNamespace(
        id=uuid4(),
        table_id="tblA",
        detail="车间：201二车间",
        investigation_text="",
        investigated_by="",
        investigated_name="",
        investigated_at=None,
    )
    config = SimpleNamespace(
        recipients=[
            {
                "table_id": "tblA",
                "feishu_open_id": "ou_1",
                "display_name": "接收人甲",
            }
        ]
    )
    user = SimpleNamespace(name="张起智")
    session = _Session([_Result([row]), _Result([config]), _Result([user])])
    result = await submit_investigation(
        session,  # type: ignore[arg-type]
        notification_id=str(row.id),
        open_id="ou_1",
        text="  现场已复核  ",
    )
    assert session.committed is True
    assert row.investigation_text == "现场已复核"
    assert row.investigated_name == "张起智"
    assert result["toast"]["type"] == "success"
    assert "现场已复核" in result["card"]["data"]["elements"][2]["content"]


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
        table_id="tblA",
        detail="说明",
        investigation_text="",
        investigated_name="",
    )
    denied = await submit_investigation(
        _Session(
            [
                _Result([row]),
                _Result(
                    [
                        SimpleNamespace(
                            recipients=[
                                {
                                    "table_id": "tblB",
                                    "feishu_open_id": "ou_1",
                                    "display_name": "别人",
                                }
                            ]
                        )
                    ]
                ),
            ]
        ),  # type: ignore[arg-type]
        notification_id=str(row.id),
        open_id="ou_1",
        text="已看",
    )
    assert denied["toast"]["content"] == "只有该车间的通知接收人可以提交"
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
        table_id="tblA",
        detail="说明",
        investigation_text="已经写过",
        investigated_name="张起智",
    )
    config = SimpleNamespace(
        recipients=[
            {
                "table_id": "tblA",
                "feishu_open_id": "ou_1",
                "display_name": "接收人甲",
            }
        ]
    )
    again = await submit_investigation(
        _Session([_Result([done]), _Result([config])]),  # type: ignore[arg-type]
        notification_id=str(done.id),
        open_id="ou_1",
        text="再写一次",
    )
    assert again["toast"]["content"] == "调查说明已提交"
    fallback = SimpleNamespace(
        id=uuid4(),
        table_id="tblA",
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
                _Result([config]),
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
        table_id="tblA",
        workshop="201二车间",
        notify_day=date(2026, 12, 14),
        detail="当前值：7.2",
        investigation_text="已核对",
        investigated_name="张起智",
        investigated_at=datetime(2026, 12, 14, 10, 10, tzinfo=UTC),
        success=True,
    )
    items = await list_notifications(
        _Session([_Result([row])]),  # type: ignore[arg-type]
        table_id="tblA",
    )
    assert items[0]["workshop"] == "201二车间"
    assert items[0]["investigation_text"] == "已核对"
    assert items[0]["investigated_at"] == "2026-12-14 18:10"
    empty = await list_notifications(
        _Session([_Result([])]),  # type: ignore[arg-type]
        table_id="tbl-missing",
    )
    assert empty == []


def test_inspection_notice_window_defaults_to_a_week_and_allows_old_dates() -> None:
    begin, end = notification_window(None, None)
    assert (end - begin).days == 6
    old_begin, old_end = notification_window(end - timedelta(days=400), end)
    assert old_begin == end - timedelta(days=400)
    assert old_end == end


@pytest.mark.asyncio
async def test_card_handler_ignores_other_modules_and_reads_the_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await handle_inspection_investigation({"action": {"value": {}}}) is None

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
        "app.modules.environment.inspection_investigation.async_session_factory",
        lambda: _Factory(),
    )
    monkeypatch.setattr(
        "app.modules.environment.inspection_investigation.submit_investigation",
        fake_submit,
    )
    result = await handle_inspection_investigation(
        {
            "operator": {"open_id": "ou_1"},
            "action": {
                "name": "env_inspect|note-1",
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
        "app.modules.environment.inspection_investigation.submit_investigation",
        boom,
    )
    failed = await handle_inspection_investigation(
        {
            "operator": {"open_id": "ou_1"},
            "action": {
                "value": {
                    "module": "environment_inspection",
                    "id": "note-1",
                },
                "form_value": {"investigation": "已核对"},
            },
        }
    )
    assert failed == {"toast": {"type": "error", "content": "提交失败，请稍后重试"}}


@pytest.mark.asyncio
async def test_deliver_sends_an_investigation_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, object]] = []

    async def fake_send(**kwargs: object) -> SimpleNamespace:
        sent.append(kwargs)
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(
        "app.modules.environment.inspection_notify.send_feishu_message",
        fake_send,
    )
    session = _Session([_Result([])])
    delivered = await _deliver(
        session,  # type: ignore[arg-type]
        "token",
        {"table_id": "tblA", "tab_name": "201二车间"},
        date(2026, 12, 14),
        [{"feishu_open_id": "ou_1", "display_name": "接收人甲", "table_id": "tblA"}],
        "车间：201二车间\n日期：2026-12-14",
    )
    assert delivered is True
    assert sent[0]["msg_type"] == "interactive"
    assert "巡查异常调查" in str(sent[0]["content"])
    assert session.added[0].success is True  # type: ignore[attr-defined]

    existing = SimpleNamespace(
        id=uuid4(),
        table_id="tblA",
        workshop="旧名",
        notify_day=date(2026, 12, 14),
        success=False,
        detail="原文",
        investigation_text="",
        investigated_name="",
        delivered_open_ids=[],
    )
    reused = await _deliver(
        _Session([_Result([existing])]),  # type: ignore[arg-type]
        "token",
        {"table_id": "tblA", "tab_name": "201二车间"},
        date(2026, 12, 14),
        [{"feishu_open_id": "ou_1", "display_name": "接收人甲", "table_id": "tblA"}],
        "新的正文",
    )
    assert reused is True
    assert existing.workshop == "201二车间"
    assert existing.detail == "原文"
    assert existing.delivered_open_ids == ["ou_1"]


@pytest.mark.asyncio
async def test_send_marks_a_failed_card(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_send(**_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(ok=False)

    monkeypatch.setattr(
        "app.modules.environment.inspection_notify.send_feishu_message",
        fake_send,
    )
    assert (
        await _send(
            "token",
            [{"feishu_open_id": "ou_1", "display_name": "甲", "table_id": "tblA"}],
            {"header": {"title": {"content": "巡查异常调查"}}},
        )
        == set()
    )

    async def boom(**_kwargs: object) -> SimpleNamespace:
        raise RuntimeError("down")

    monkeypatch.setattr(
        "app.modules.environment.inspection_notify.send_feishu_message",
        boom,
    )
    assert (
        await _send(
            "token",
            [{"feishu_open_id": "ou_1", "display_name": "甲", "table_id": "tblA"}],
            {"header": {"title": {"content": "巡查异常调查"}}},
        )
        == set()
    )


@pytest.mark.asyncio
async def test_retry_only_sends_to_people_who_missed_the_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[str] = []
    failed_once = {"ou_2": False}

    async def fake_send(**kwargs: object) -> SimpleNamespace:
        open_id = str(kwargs["receive_id"])
        sent.append(open_id)
        if open_id == "ou_2" and not failed_once["ou_2"]:
            failed_once["ou_2"] = True
            return SimpleNamespace(ok=False)
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(
        "app.modules.environment.inspection_notify.send_feishu_message",
        fake_send,
    )
    notice = SimpleNamespace(
        id=uuid4(),
        table_id="tblA",
        workshop="201二车间",
        notify_day=date(2026, 12, 14),
        success=False,
        detail="原文",
        investigation_text="",
        investigated_name="",
        delivered_open_ids=[],
    )
    people = [
        {"feishu_open_id": "ou_1", "display_name": "甲", "table_id": "tblA"},
        {"feishu_open_id": "ou_2", "display_name": "乙", "table_id": "tblA"},
    ]
    first = await _deliver(
        _Session([_Result([notice])]),  # type: ignore[arg-type]
        "token",
        {"table_id": "tblA", "tab_name": "201二车间"},
        date(2026, 12, 14),
        people,
        "新的正文",
    )
    assert first is False
    assert sent == ["ou_1", "ou_2"]
    assert notice.delivered_open_ids == ["ou_1"]
    assert notice.detail == "原文"
    second = await _deliver(
        _Session([_Result([notice])]),  # type: ignore[arg-type]
        "token",
        {"table_id": "tblA", "tab_name": "201二车间"},
        date(2026, 12, 14),
        people,
        "更新后的正文",
    )
    assert second is True
    assert sent == ["ou_1", "ou_2", "ou_2"]
    assert notice.delivered_open_ids == ["ou_1", "ou_2"]
    assert notice.detail == "原文"
