"""安全承诺推送内容与承诺公告一致性测试（不连真实飞书）。

覆盖：车间卡 / 安全部表单卡的字段名与顺序、装置套数按公告注行换算、
安全部「各车间填报汇总卡」、主要负责人签署卡里的公告全文，以及不外发的
全链路（车间填齐 → 汇总 → 推安全部 2 张卡 → 确认 → 只推主要负责人签署卡
→ 签名 → 生效卡）。
"""

from __future__ import annotations

import json
import random
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.models import (
    SafetyCommitmentReport,
    SafetyCommitmentSignature,
    SafetyFeishuAppSettings,
)
from app.modules.safety.service import commitment_card_forms as forms
from app.modules.safety.service import commitment_notify
from app.modules.safety.service import commitment_workshops as ws_service
from app.modules.safety.service.commitment_signatures import save_signature
from app.modules.safety.service.safety_commitment import _to_item

_MARK = "SC推送内容"

# 公告「生产企业状态」20 项，顺序照参考图
ANNOUNCEMENT_ITEMS: tuple[str, ...] = (
    "生产装置总套数",
    "正在运行装置套数",
    "已停产装置套数",
    "正在开车装置套数",
    "正在停车装置套数",
    "企业是否处于试生产期",
    "特级动火作业",
    "一级动火作业",
    "二级动火作业",
    "是否存在易燃易爆介质的重大危险源罐区防火堤内动火",
    "进入受限空间作业",
    "盲板抽堵作业",
    "高处作业",
    "吊装作业",
    "临时用电作业",
    "动土作业",
    "断路作业",
    "检维修作业",
    "是否有承包商作业",
)
# 装置六态（互斥）：键与填报卡标签
UNIT_STATES: tuple[tuple[str, str], ...] = (
    ("workshop_running", "正在运行装置套数"),
    ("workshop_stopped", "已停产装置套数"),
    ("workshop_maintenance", "检修装置套数"),
    ("trial_production_count", "试生产装置套数"),
    ("startup_count", "正在开车装置套数"),
    ("shutdown_count", "正在停车装置套数"),
)
# 特殊作业计分子项：键与填报卡标签（与公告同措辞）
WORK_ITEMS: tuple[tuple[str, str], ...] = (
    ("hot_work_special", "特级动火作业"),
    ("hot_work_level1", "一级动火作业"),
    ("hot_work_level2", "二级动火作业"),
    ("confined_space", "进入受限空间作业"),
    ("blind_plate", "盲板抽堵作业"),
    ("height_work", "高处作业"),
    ("lifting", "吊装作业"),
    ("temporary_electricity", "临时用电作业"),
    ("excavation", "动土作业"),
    ("road_breaking", "断路作业"),
    ("maintenance", "检维修作业"),
)


async def _cleanup_tables(db: AsyncSession) -> None:
    await db.execute(
        delete(SafetyFeishuAppSettings).where(
            SafetyFeishuAppSettings.app_id.like(f"{_MARK}%")
        )
    )
    await db.execute(text("DELETE FROM safety.safety_commitment_workshop_fills"))
    await db.execute(text("DELETE FROM safety.safety_commitment_workshop_configs"))
    await db.execute(delete(SafetyCommitmentReport))
    await db.execute(delete(SafetyCommitmentSignature))
    await db.commit()


@pytest.fixture(autouse=True)
async def _clean(db_session: AsyncSession):  # noqa: ANN201 — 生成器 fixture
    await _cleanup_tables(db_session)
    yield
    await _cleanup_tables(db_session)


def _form(card: dict[str, Any]) -> dict[str, Any]:
    return next(el for el in card["body"]["elements"] if el.get("tag") == "form")


def _input_labels(card: dict[str, Any]) -> list[tuple[str, str]]:
    """表单里全部输入格（name, 标签），按出现顺序。"""
    return [
        (
            str(el.get("name")),
            str((el.get("label") or {}).get("content")),
        )
        for el in _form(card)["elements"]
        if el.get("tag") == "input"
    ]


def _md_texts(card: dict[str, Any]) -> str:
    return "\n".join(
        str(el.get("content") or "")
        for el in card["body"]["elements"]
        if el.get("tag") == "markdown"
    )


# ── 填报卡字段名 ──


def test_step_card_labels_match_announcement_wording() -> None:
    """车间卡与安全部表单卡：字段名与承诺公告逐项同措辞、同顺序。"""
    values = forms.initial_values(None)
    for module in (forms.MODULE_WORKSHOP, forms.MODULE_REPORT):
        with_total = module == forms.MODULE_REPORT
        step1 = forms.build_step_card(
            "2026-12-09", 1, values, module=module, ws_name="201一车间",
        )
        # 车间填不出全厂数：车间卡不显示总套数格
        assert _input_labels(step1) == (
            [("workshop_total", "生产装置总套数")] if with_total else []
        ) + list(UNIT_STATES)

        step2 = forms.build_step_card(
            "2026-12-09", 2, values, module=module, ws_name="201一车间",
        )
        assert _input_labels(step2) == (
            [("special_work_total", "特殊作业总数")] if with_total else []
        ) + [(f"special_work.{key}", label) for key, label in WORK_ITEMS] + [
            ("special_work.other", "其他危险作业")
        ]
        # 罐区防火堤内动火紧跟二级动火之后（与公告同序）
        text2 = json.dumps(step2, ensure_ascii=False)
        assert (
            text2.index("二级动火作业")
            < text2.index(forms.DIKE_HOT_WORK_LABEL)
            < text2.index("进入受限空间作业")
        )
        text1 = json.dumps(step1, ensure_ascii=False)
        # 旧措辞不再出现
        for stale in (
            "车间数", "特殊危险作业总数", "登高作业", "试生产装置数",
            "开车装置数", "停车装置数",
        ):
            assert stale not in text1 + text2

        step3 = forms.build_step_card(
            "2026-12-09", 3, values, module=module, ws_name="201一车间",
        )
        text3 = json.dumps(step3, ensure_ascii=False)
        assert "是否有承包商作业" in text3
        assert "今日是否有承包商作业" not in text3


# ── 装置套数汇总口径 ──


def test_aggregate_units_follow_announcement_note() -> None:
    """总套数 = 正在运行 + 已停产 + 正在停车 + 正在开车（公告注行）。

    车间按六态互斥填报；运行含试生产、停产含检修。任何组合下公式都成立。
    """

    def _row(**fields: Any) -> SimpleNamespace:
        return SimpleNamespace(fields=fields)

    status = ws_service._aggregate_fills(
        [
            # 201一车间：3 套运行、1 套检修
            _row(workshop_running=3, workshop_maintenance=1),
            # 201二车间：1 套试生产、1 套正在开车
            _row(trial_production_count=1, startup_count=1),
            # 动力部：无生产装置
            _row(workshop_running=0),
            # 仓储：1 套停产、1 套正在停车
            _row(workshop_stopped=1, shutdown_count=1),
        ]
    )
    assert status["workshop_running"] == 4  # 3 运行 + 1 试生产
    assert status["workshop_stopped"] == 2  # 1 检修 + 1 停产
    assert status["workshop_maintenance"] == 1
    assert status["trial_production_count"] == 1
    assert (status["startup_count"], status["shutdown_count"]) == (1, 1)
    assert status["workshop_total"] == 8

    rng = random.Random(20261211)
    keys = [key for key, _ in UNIT_STATES]
    for _ in range(300):
        rows = [
            _row(**{key: rng.randint(0, 3) for key in keys})
            for _ in range(rng.randint(1, 6))
        ]
        got = ws_service._aggregate_fills(rows)
        # 公告上印的注行：总套数 = 运行 + 已停产 + 停车 + 开车
        assert got["workshop_total"] == (
            got["workshop_running"]
            + got["workshop_stopped"]
            + got["shutdown_count"]
            + got["startup_count"]
        )


# ── 卡内公告全文 ──


_STATUS: dict[str, Any] = {
    "workshop_total": 8,
    "workshop_running": 4,
    "workshop_stopped": 2,
    "startup_count": 1,
    "shutdown_count": 1,
    "trial_production_count": 1,
    "dike_hot_work": True,
    "contractor_work": True,
    "special_work": {
        "hot_work_special": 1, "hot_work_level1": 2, "hot_work_level2": 1,
        "confined_space": 1, "blind_plate": 2, "height_work": 3,
        "lifting": 1, "temporary_electricity": 1, "excavation": 1,
        "road_breaking": 1, "maintenance": 2,
    },
}


def test_announcement_markdown_mirrors_announcement() -> None:
    """签署卡里的公告：20 项同序同措辞 + 风险等级 + 企业承诺正文。"""
    paragraph = "今日我公司已完成安全风险研判……在岗职工248人、作业承包商人员8人"
    md = forms.build_announcement_markdown(
        {
            "report_date": "2026-12-09",
            "enterprise_status": _STATUS,
            "risk_assessment": {
                "risk_level": "较高",
                "summary": "不应出现在公告里的研判结论",
                "suggestions": ["不应出现"],
            },
            "publisher_name": "安全员",
        },
        paragraph=paragraph,
    )
    positions = [md.find(item) for item in ANNOUNCEMENT_ITEMS]
    assert all(pos >= 0 for pos in positions), md
    assert positions == sorted(positions)
    assert "生产装置总套数：8套" in md
    assert "正在运行装置套数：4套" in md
    assert "已停产装置套数：2套" in md
    assert "企业是否处于试生产期：是" in md
    assert "特级动火作业：1处" in md
    assert f"{forms.DIKE_HOT_WORK_LABEL}：是" in md
    assert "高处作业：3处" in md
    assert "是否有承包商作业：是" in md
    assert "**风险等级**：较高风险" in md
    assert f"**企业承诺**\n{paragraph}" in md
    # 不放图外内容：AI 研判结论/建议、隐患、承诺人姓名（签署人另起一行）
    assert "不应出现" not in md
    assert "隐患" not in md
    assert "安全员" not in md
    assert "生产车间" not in md

    # 无承诺正文、无风险研判：只放生产企业状态
    bare = forms.build_announcement_markdown(
        {"enterprise_status": {"contractor_work": False}}
    )
    assert "**企业承诺**" not in bare
    assert "风险等级" not in bare
    assert "是否有承包商作业：否" in bare


def _fake_sender(cards: list[tuple[str, dict]]) -> Any:
    """替换真实发送：卡片进列表，不外发。"""
    async def _fake_send_raw_card(open_id: str, card: dict) -> str | None:
        cards.append((open_id, card))
        return "om_x"

    return _fake_send_raw_card


async def test_push_signature_card_carries_full_announcement(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """签署卡只推主要负责人，卡内是公告全文（三责任人与人数取配置/填报真值）。"""
    cards: list[tuple[str, dict]] = []
    monkeypatch.setattr(commitment_notify, "send_raw_card", _fake_sender(cards))
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: SimpleNamespace(
            FRONTEND_URL="https://demo.example.com",
            BACKEND_PUBLIC_URL="",
            SECRET_KEY="test-secret",
            SIGN_RELAY_GATEWAY_BASE="",
        ),
    )
    db_session.add(
        SafetyFeishuAppSettings(
            app_id=f"{_MARK}app",
            app_secret="x",
            commitment_signers=[
                {"role": "主要负责人", "name": "史润", "open_id": "ou-main",
                 "phone": "13369529413"},
                {"role": "技术负责人", "name": "路龙龙", "open_id": "ou-tech",
                 "phone": "19909571769"},
                {"role": "操作负责人", "name": "贾晓", "open_id": "ou-ops",
                 "phone": "13639583824"},
            ],
        )
    )
    await db_session.flush()
    item = {
        "id": "00000000-0000-0000-0000-000000000000",
        "report_date": "2026-12-09",
        "publisher_name": "秦刚",
        "commitment_text": (
            "今日我公司已完成安全风险研判,主要负责人{main_person}、"
            "技术负责人{tech_person}、操作负责人{ops_person}，"
            "在岗职工{on_duty_count}人、作业承包商人员{contractor_count}人"
        ),
        "enterprise_status": {
            **_STATUS,
            "on_duty_staff_count": 248,
            "contractor_staff_count": 8,
        },
    }
    sent, failed, _ = await commitment_notify.push_signature_cards(db_session, item)
    assert (sent, failed) == (1, 0)
    assert [oid for oid, _ in cards] == ["ou-main"]
    text = _md_texts(cards[0][1])
    assert "签署人：**主要负责人 史润**" in text
    positions = [text.find(label) for label in ANNOUNCEMENT_ITEMS]
    assert all(pos >= 0 for pos in positions), text
    assert positions == sorted(positions)
    assert "一级动火作业：2处" in text
    assert "主要负责人史润(13369529413)" in text
    assert "技术负责人路龙龙(19909571769)" in text
    assert "操作负责人贾晓(13639583824)" in text
    assert "在岗职工248人" in text and "作业承包商人员8人" in text
    assert "{" not in text  # 占位全部替换


def _fake_sender(cards: list[tuple[str, dict]]) -> Any:
    async def _fake_send_raw_card(open_id: str, card: dict) -> str | None:
        cards.append((open_id, card))
        return "om_x"

    return _fake_send_raw_card


# ── 不外发全链路 ──


async def test_full_push_chain_contents(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """车间填齐 → 汇总 → 推安全部 2 张卡 → 确认 → 只推主要负责人签署卡
    → 签名 → 生效卡。逐张核对卡内内容与公告一致。"""
    from app.core.llm.exceptions import LLMConfigError
    from app.modules.safety.feishu import commitment_chat_handler as _handler
    from app.modules.safety.service import safety_commitment_risk

    report_date = date(2026, 12, 9)
    cards: list[tuple[str, dict]] = []
    monkeypatch.setattr(commitment_notify, "send_raw_card", _fake_sender(cards))
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: SimpleNamespace(
            FRONTEND_URL="https://demo.example.com",
            BACKEND_PUBLIC_URL="",
            SECRET_KEY="test-secret",
            SIGN_RELAY_GATEWAY_BASE="",
        ),
    )
    # AI 研判不连模型
    monkeypatch.setattr(
        safety_commitment_risk,
        "llm_client",
        SimpleNamespace(
            chat_json=AsyncMock(side_effect=LLMConfigError("未配置"))
        ),
    )
    settings = SafetyFeishuAppSettings(
        app_id=f"{_MARK}app",
        app_secret="x",
        commitment_safety_user_ids=["ou-safety-1"],
        commitment_signers=[
            {"role": "主要负责人", "name": "史润", "open_id": "ou-main"},
            {"role": "技术负责人", "name": "路龙龙", "open_id": "ou-tech"},
        ],
        commitment_announce_user_ids=["ou-announce-1"],
    )

    async def _fake_settings(_db: Any) -> Any:
        return settings

    monkeypatch.setattr(
        "app.modules.safety.service.commitment_notify.get_commitment_settings",
        _fake_settings,
    )

    async def _bound(db: Any, oid: str) -> Any:
        return SimpleNamespace(id="u-1", name="安全员", feishu_open_id=oid)

    monkeypatch.setattr(_handler, "_ensure_bound_user", _bound)

    async def _cache_set(key: str, payload: str, ex: int = 0) -> None:
        return None

    async def _cache_get(key: str) -> str | None:
        return None

    monkeypatch.setattr(_handler, "cache_set", _cache_set)
    # 生效推送的当天防重走 Redis，这里打桩不连真实缓存
    monkeypatch.setattr("app.core.redis.cache_get", _cache_get)
    monkeypatch.setattr("app.core.redis.cache_set", _cache_set)

    # ① 车间配置 + 两个车间填报（按装置六态互斥填报）
    await ws_service.save_configs(
        db_session,
        [
            {"workshop_name": "201一车间", "reporter_open_id": "ou-ws1",
             "reporter_name": "甲", "is_enabled": True},
            {"workshop_name": "仓储部", "reporter_open_id": "ou-ws2",
             "reporter_name": "乙", "is_enabled": True},
        ],
    )
    fills = (
        ("201一车间", "ou-ws1", {
            "workshop_running": 5, "workshop_maintenance": 1,
            "special_work": {"hot_work_special": 1, "hot_work_level1": 2,
                             "height_work": 3},
            "dike_hot_work": "no",
            "contractor_work": "yes", "contractor_trained": "yes",
            "hazard_count": 1, "hazard_rectified": "yes",
            "major_hazard_safe": "yes", "responsibility_implemented": "yes",
        }),
        ("仓储部", "ou-ws2", {
            "workshop_running": 0,
            "special_work": {},
            "dike_hot_work": "na",
            "contractor_work": "no", "contractor_trained": "na",
            "hazard_count": 0,
        }),
    )
    for ws_name, open_id, fields in fills:
        await ws_service.save_workshop_fill(
            db_session, report_date, ws_name, fields,
            filled_by_name=ws_name, filled_by_open_id=open_id, source="feishu",
        )
    summarized, report = await ws_service.summarize_if_complete(
        db_session, report_date
    )
    assert summarized is True and report is not None
    status = report.enterprise_status
    # 注行公式：总套数 = 正在运行 + 已停产 + 正在停车 + 正在开车
    assert status["workshop_running"] == 5
    assert status["workshop_stopped"] == 1  # 检修计入已停产
    assert status["workshop_total"] == 6
    assert status["dike_hot_work"] is False
    assert status["contractor_work"] is True
    assert status["special_work_total"] == 6

    # ② 推安全部：各车间填报汇总 + 预填聚合值的可编辑表单卡
    cards.clear()
    sent, failed = await commitment_notify.push_summary_to_safety(
        db_session, _to_item(report)
    )
    assert (sent, failed) == (2, 0)
    summary_card, form_card = cards[0][1], cards[1][1]
    summary_text = _md_texts(summary_card)
    assert "201一车间" in summary_text and "仓储部" in summary_text
    assert "正在运行装置套数 5" in summary_text
    assert "检修装置套数 1" in summary_text
    assert "试生产装置套数 0" in summary_text
    assert "正在开车装置套数 0" in summary_text
    assert "特级动火 1" in summary_text and "高处 3" in summary_text
    assert "罐区防火堤内动火 否" in summary_text
    assert "已提交车间**：2 个" in summary_text
    assert _input_labels(form_card)[:3] == [
        ("workshop_total", "生产装置总套数"),
        ("workshop_running", "正在运行装置套数"),
        ("workshop_stopped", "已停产装置套数"),
    ]
    defaults = {
        el.get("name"): el.get("default_value")
        for el in _form(form_card)["elements"]
        if el.get("tag") == "input"
    }
    assert defaults["workshop_total"] == "6"
    assert defaults["workshop_running"] == "5"
    assert defaults["workshop_stopped"] == "1"

    # ③ 安全部确认（飞书卡内提交口径）→ 只给主要负责人推签署卡
    cards.clear()
    ok, reason = await commitment_notify.confirm_safety(
        db_session, report.id, "ou-safety-1", "feishu"
    )
    assert ok is True and reason == ""
    assert [oid for oid, _ in cards] == ["ou-main"]
    sign_text = _md_texts(cards[0][1])
    for label in ANNOUNCEMENT_ITEMS:
        assert label in sign_text
    assert "生产装置总套数：6套" in sign_text
    assert "已停产装置套数：1套" in sign_text
    assert "高处作业：3处" in sign_text
    assert "是否有承包商作业：是" in sign_text
    assert "**企业承诺**" in sign_text
    # 三责任人取签署人配置（未配电话且无平台用户资料时只出姓名）
    assert "主要负责人史润" in sign_text
    assert "技术负责人路龙龙" in sign_text

    # ④ 主要负责人签名 → 公告生效 → 生效卡推给公告接收人（技术负责人不参与）
    cards.clear()
    await save_signature(
        db_session, report_date=report_date, signer_open_id="ou-main",
        signer_name="史润", image_key="commitment-signatures/m.png",
    )
    assert await commitment_notify.push_announcement_if_effective(
        db_session, report_date.isoformat()
    ) is True
    assert [oid for oid, _ in cards] == ["ou-announce-1"]
    effective = _md_texts(cards[0][1])
    assert "签署进度 1/1 · 公告已生效" in effective
    assert "已由主要负责人完成签署" in effective
    assert "史润" in effective and "路龙龙" in effective


# ── 安全部报在岗人数 / 承包商人数 ──


async def test_safety_dept_reports_staff_counts_end_to_end(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """在岗人数与承包商人数只由安全部报：表单卡第③步保存 → 第④步提交 → 落库
    → 公告正文与签署卡带出这两个数。除缓存/发送外全部走真实代码。"""
    from contextlib import asynccontextmanager

    from app.modules.safety.feishu import commitment_chat_handler as _handler
    from app.modules.safety.service import safety_commitment

    report_date = date(2026, 12, 9)
    iso = report_date.isoformat()
    # 车间汇总后的企业状态：没有两个数（车间填不出）
    report, _ = await safety_commitment.get_or_create_report(
        db_session, report_date
    )
    report.enterprise_status = {
        "workshop_total": 6,
        "workshop_running": 6,
        "special_work": {"hot_work_level1": 2},
        "contractor_work": True,
    }
    await db_session.commit()

    cards: list[tuple[str, dict]] = []
    monkeypatch.setattr(commitment_notify, "send_raw_card", _fake_sender(cards))
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: SimpleNamespace(
            FRONTEND_URL="https://demo.example.com",
            BACKEND_PUBLIC_URL="",
            SECRET_KEY="test-secret",
            SIGN_RELAY_GATEWAY_BASE="",
        ),
    )
    settings = SafetyFeishuAppSettings(
        app_id=f"{_MARK}app",
        app_secret="x",
        commitment_signers=[
            {"role": "主要负责人", "name": "史润", "open_id": "ou-main"},
        ],
        commitment_announce_user_ids=["ou-announce-1"],
    )

    async def _fake_settings(_db: Any) -> Any:
        return settings

    monkeypatch.setattr(
        "app.modules.safety.service.commitment_notify.get_commitment_settings",
        _fake_settings,
    )

    # 表单会话（Redis）与防重缓存打桩
    store: dict[str, str] = {}

    async def _cache_get(key: str) -> str | None:
        return store.get(key)

    async def _cache_set(key: str, payload: str, ex: int = 0) -> None:
        store[key] = payload

    async def _cache_delete(key: str) -> None:
        store.pop(key, None)

    monkeypatch.setattr(_handler, "cache_get", _cache_get)
    monkeypatch.setattr(_handler, "cache_set", _cache_set)
    monkeypatch.setattr(_handler, "cache_delete", _cache_delete)
    monkeypatch.setattr(_handler, "_state_key", lambda *a, **kw: "k")
    monkeypatch.setattr("app.core.redis.cache_get", _cache_get)
    monkeypatch.setattr("app.core.redis.cache_set", _cache_set)

    @asynccontextmanager
    async def _factory():
        yield db_session

    monkeypatch.setattr(_handler, "async_session_factory", _factory)

    async def _bound(db: Any, oid: str) -> Any:
        return SimpleNamespace(id="u-1", name="安全员", feishu_open_id=oid)

    monkeypatch.setattr(_handler, "_ensure_bound_user", _bound)
    receipts: list[dict] = []

    async def _patch_msg(event: Any, card: Any) -> None:
        receipts.append(card)

    errors: list[str] = []

    async def _reply(open_id: str, text: str) -> None:
        errors.append(text)

    monkeypatch.setattr(_handler, "_patch_open_message", _patch_msg)
    monkeypatch.setattr(_handler, "_reply_error", _reply)

    # 安全部从推来的汇总表单卡进入，停在第③步
    store["k"] = json.dumps(
        {
            "date": iso,
            "step": 3,
            "values": forms.initial_values(report.enterprise_status),
        },
        ensure_ascii=False,
    )

    # 第③步「保存并下一步」：填在岗人数与承包商人数
    resp = await _handler.handle_commitment_card_action(
        {
            "operator": {"open_id": "ou-safety-1"},
            "action": {
                "form_value": {
                    "hazard_count": "1",
                    "on_duty_staff_count": "248",
                    "hazard_rectified": "yes",
                    "contractor_work": "yes",
                    "contractor_staff_count": "8",
                    "contractor_trained": "yes",
                },
                "name": forms.cm_submit_name("step_save", iso, 3),
            },
        }
    )
    assert errors == []
    state = json.loads(store["k"])
    assert state["step"] == 4
    assert state["values"]["on_duty_staff_count"] == 248
    assert state["values"]["contractor_staff_count"] == 8
    next_title = resp["card"]["data"]["header"]["title"]["content"]
    assert "④ 重大危险源与承诺确认" in next_title

    # 第④步提交（承诺确认选「是」）：落库 + 确认 + 只推主要负责人签署卡
    await _handler._submit_form(
        "ou-safety-1",
        {
            "action": {
                "form_value": {
                    "major_hazard_safe": "yes",
                    "responsibility_implemented": "yes",
                    "commitment_confirm": "yes",
                }
            }
        },
        {"date": iso, "step": 4},
    )
    assert errors == []
    assert "k" not in store  # 会话清除
    receipt = json.dumps(receipts[-1], ensure_ascii=False)
    assert "已提交并确认，签署卡已推送主要负责人" in receipt

    # 落库：两个数写入当日企业状态，其余聚合值原样保留
    await db_session.refresh(report)
    status = report.enterprise_status
    assert status["on_duty_staff_count"] == 248
    assert status["contractor_staff_count"] == 8
    assert status["workshop_total"] == 6
    assert report.safety_confirmed_at is not None

    # 签署卡：只推主要负责人，公告正文带出两个数
    assert [oid for oid, _ in cards] == ["ou-main"]
    sign_text = _md_texts(cards[0][1])
    assert "在岗职工248人" in sign_text
    assert "作业承包商人员8人" in sign_text
    assert "{" not in sign_text

    # 网页 / PDF 用的展示正文同样带出两个数
    item = await safety_commitment.to_item(db_session, report)
    assert "在岗职工248人" in item["commitment_text_rendered"]
    assert "作业承包商人员8人" in item["commitment_text_rendered"]
