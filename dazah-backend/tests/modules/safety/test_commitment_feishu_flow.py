"""安全承诺飞书链路测试（车间分填报 + 签署）。

覆盖：卡片构建器（分步/车间卡/提醒/回执/签署卡）、表单值合并与
enterprise_status 转换、车间配置种子、填报落库与汇总、催办、签署
token 与「用上次签名」。不连真实飞书（send_raw_card/send_group_card
打桩）。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.feishu.commitment_chat_handler import (
    _to_enterprise_status,
)
from app.modules.safety.models import (
    SafetyCommitmentReport,
    SafetyCommitmentSignature,
    SafetyFeishuAppSettings,
)
from app.modules.safety.service import commitment_card_forms as forms
from app.modules.safety.service import commitment_notify
from app.modules.safety.service import commitment_workshops as ws_service
from app.modules.safety.service.commitment_signatures import (
    create_sign_token,
    reuse_or_none,
    save_signature,
    verify_token,
)
from app.modules.safety.service.commitment_workshops import WORKSHOP_SEED_NAMES

_MARK = "SC填报测试"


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


# ── 卡片构建器 ──


def test_build_step_card_steps_shape() -> None:
    values = forms.initial_values(None)
    for step in range(1, forms.TOTAL_STEPS + 1):
        card = forms.build_step_card("2026-11-09", step, values)
        assert card["schema"] == "2.0"
        assert "安全承诺填报 2026-11-09" in card["header"]["title"]["content"]
        tags = [el.get("tag") for el in card["body"]["elements"]]
        assert "form" in tags


def test_build_ws_step_card_carries_workshop() -> None:
    values = forms.initial_values(None)
    card = forms.build_step_card(
        "2026-11-09", 1, values,
        module=forms.MODULE_WORKSHOP, ws_name="201-2车间（MC）",
        ws_reporter="张起智",
    )
    assert "201-2车间（MC）" in card["header"]["title"]["content"]
    form = next(el for el in card["body"]["elements"] if el.get("tag") == "form")
    submit = next(
        el for el in form["elements"]
        if el.get("tag") == "button" and str(el.get("name", "")).startswith("cmws")
    )
    assert submit["name"].startswith("cmws|step_save|2026-11-09|1|")
    # 车间名允许含括号，不含 | 时完整还原
    parsed = forms.parse_submit_name(submit["name"])
    assert parsed is not None
    assert parsed["ws"] == "201-2车间（MC）"
    assert parsed["module"] == forms.MODULE_WORKSHOP


def test_build_step_card_no_action_container() -> None:
    values = forms.initial_values(None)
    for module in (forms.MODULE_REPORT, forms.MODULE_WORKSHOP):
        for step in range(1, forms.TOTAL_STEPS + 1):
            card = forms.build_step_card(
                "2026-11-09", step, values,
                module=module, ws_name="锅炉",
            )

            def _walk(elements: list[dict]) -> None:
                for el in elements:
                    assert el.get("tag") != "action"
                    for child in el.get("elements") or []:
                        if isinstance(child, dict):
                            _walk([child])

            _walk(card["body"]["elements"])


def test_parse_submit_name_compat() -> None:
    # 旧 4 段格式兼容
    parsed = forms.parse_submit_name("cm|step_save|2026-11-09|2")
    assert parsed is not None and parsed["module"] == "commitment"
    # 新 5 段（无 ws）
    parsed2 = forms.parse_submit_name("cm|commitment|submit|2026-11-09|4")
    assert parsed2 is not None and parsed2["ws"] == ""
    # 非本模块
    assert forms.parse_submit_name("other|a|b|c") is None


def test_initial_values_prefill_from_status() -> None:
    values = forms.initial_values(
        {
            "workshop_total": 6,
            "special_work": {"hot_work_level1": 2},
            "person_main": "秦刚",
        }
    )
    assert values["workshop_total"] == 6
    assert values["special_work"]["hot_work_level1"] == 2
    assert values["person_main"] == "秦刚"


def test_merge_step_form_value_numbers_and_nested() -> None:
    values = forms.default_form_values()
    merged = forms.merge_step_form_value(
        values, 1, {"workshop_total": "6", "workshop_running": "5"},
    )
    assert merged["workshop_total"] == 6

    merged2 = forms.merge_step_form_value(
        dict(merged),
        2,
        {
            "special_work_total": "4",
            "special_work.hot_work_level1": "2",
            "special_work.height_work": "1",
        },
    )
    assert merged2["special_work_total"] == 4
    assert merged2["special_work"]["hot_work_level1"] == 2

    merged3 = forms.merge_step_form_value(
        dict(merged2), 1, {"workshop_total": "abc", "workshop_running": "-3"}
    )
    assert merged3["workshop_total"] == 0
    assert merged3["workshop_running"] == 0


def test_merge_step4_commitment_confirm() -> None:
    values = forms.default_form_values()
    merged = forms.merge_step_form_value(
        values,
        4,
        {
            "major_hazard_safe": "yes",
            "responsibility_implemented": "yes",
            "person_main": "秦刚",
            "person_tech": "史润",
            "person_ops": "贾晓",
            "commitment_confirm": "yes",
        },
    )
    assert merged["commitment_confirm"] == "yes"
    assert merged["person_main"] == "秦刚"


def test_to_enterprise_status_tri_state() -> None:
    values = {
        "workshop_total": 6,
        "hazard_rectified": "yes",
        "contractor_work": "no",
        "major_hazard_safe": "unknown",
        "person_main": "秦刚",
        "special_work": {"hot_work_level1": 1},
    }
    status = _to_enterprise_status(values)
    assert status["workshop_total"] == 6
    assert status["hazard_rectified"] is True
    assert status["contractor_work"] is False
    assert status["major_hazard_safe"] is None
    assert status["person_main"] == "秦刚"


def test_build_reminder_and_receipt_cards() -> None:
    reminder = forms.build_reminder_card(
        "2026-11-09", "今日待填报", "http://x/safety/safety-commitment"
    )
    buttons = [
        el for el in reminder["body"]["elements"] if el.get("tag") == "button"
    ]
    acts = [btn["value"]["act"] for btn in buttons if "value" in btn]
    assert "start_form" in acts

    ws_reminder = forms.build_reminder_card(
        "2026-11-09", "催办", "http://x",
        module=forms.MODULE_WORKSHOP, ws_name="锅炉", kind="remind",
    )
    assert "锅炉" in ws_reminder["header"]["title"]["content"]
    ws_start = [
        el for el in ws_reminder["body"]["elements"]
        if el.get("tag") == "button" and "value" in el
    ][0]
    assert ws_start["value"]["module"] == "commitment_ws"
    assert ws_start["value"]["ws"] == "锅炉"

    receipt = forms.build_receipt_card(
        "2026-11-09", "已提交", "责任人提示", ws_name="锅炉"
    )
    assert "锅炉" in receipt["header"]["title"]["content"]


def test_build_multi_ws_reminder_card() -> None:
    """一人多车间合并卡：已填/待填逐车间展示。"""
    multi = forms.build_multi_ws_reminder_card(
        "2026-11-09",
        "张三",
        [
            {"workshop": "锅炉", "filled": True},
            {"workshop": "动力部", "filled": False},
        ],
    )
    text = json.dumps(multi, ensure_ascii=False)
    assert "锅炉 已提交" in text
    assert "动力部 待填报" in text


def test_safety_form_card_same_structure_no_person_inputs() -> None:
    """安全部汇总表单卡与车间卡同结构：含「不涉及」选项、无三责任人输入框。"""
    values = forms.initial_values(
        {
            "workshop_total": 14,
            "hazard_rectified": True,
            "contractor_trained": None,
        }
    )
    step3 = forms.build_step_card("2026-12-09", 3, values)
    text3 = json.dumps(step3, ensure_ascii=False)
    assert "承包商是否已培训及落实现场安全措施" in text3
    assert '"na"' in text3 and "不涉及" in text3
    assert "（当前：是）" in text3  # 聚合布尔 true 预填为 yes

    step4 = forms.build_step_card("2026-12-09", 4, values)
    text4 = json.dumps(step4, ensure_ascii=False)
    # 与车间卡一致：第④步不出现三责任人输入框
    for label in ("主要负责人", "技术负责人", "操作负责人"):
        assert label not in text4
    assert "承诺确认" in text4
    assert '"value": "na"' in text4 or '"na"' in text4


async def test_start_safety_form_card_prefills_aggregate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """安全部汇总表单卡：预填聚合值入状态机（与手动发起同 key）。"""
    from app.modules.safety.feishu import commitment_chat_handler as h

    async def _bound(db: Any, oid: str) -> Any:
        return SimpleNamespace(id="u-1", name="安全部", feishu_open_id=oid)

    monkeypatch.setattr(h, "_ensure_bound_user", _bound)
    store: dict[str, str] = {}

    async def _get(key: str) -> str | None:
        return store.get(key)

    async def _set(key: str, payload: str, ex: int = 0) -> None:
        store[key] = payload

    monkeypatch.setattr(h, "cache_get", _get)
    monkeypatch.setattr(h, "cache_set", _set)

    aggregate = {
        "workshop_total": 14,
        "workshop_running": 6,
        "workshop_stopped": 5,
        "workshop_maintenance": 3,
        "special_work_total": 4,
        "special_work": {"hot_work_level1": 2, "height_work": 2},
        "hazard_count": 3,
        "hazard_rectified": True,
        "hazard_temp_measures": False,
        "contractor_work": True,
        "contractor_trained": None,
        "major_hazard_safe": True,
        "responsibility_implemented": None,
        "person_main": "",
    }
    card = await h.start_safety_form_card(
        object(), "ou-safety-1", "2026-12-09", aggregate
    )
    assert "安全承诺填报 2026-12-09" in card["header"]["title"]["content"]
    key = next(iter(store.keys()))
    assert key == "commitment_form:ou-safety-1:2026-12-09"
    state = json.loads(store[key])
    assert state["step"] == 1
    values = state["values"]
    assert values["workshop_total"] == 14
    assert values["special_work"]["hot_work_level1"] == 2
    # 布尔聚合值转为表单选项值（None → unknown 不预选）
    assert values["hazard_rectified"] == "yes"
    assert values["hazard_temp_measures"] == "no"
    assert values["contractor_trained"] == "unknown"
    assert values["responsibility_implemented"] == "unknown"
    # 卡片第①步预填数字
    text = json.dumps(card, ensure_ascii=False)
    assert '"14"' in text


def test_build_workshop_fills_summary_card() -> None:
    """各车间填报内容汇总卡：逐车间展示提交数据，未填车间单独提示。"""
    card = forms.build_workshop_fills_summary_card(
        "2026-12-09",
        [
            {
                "workshop_name": "锅炉",
                "filled_by_name": "张三",
                "fields": {
                    "workshop_total": 6,
                    "workshop_running": 5,
                    "workshop_stopped": 1,
                    "workshop_maintenance": 0,
                    "special_work_total": 2,
                    "special_work": {"hot_work_level1": 1},
                    "hazard_count": 1,
                    "hazard_rectified": "yes",
                    "contractor_work": "no",
                    "contractor_trained": "na",
                    "major_hazard_safe": "yes",
                    "responsibility_implemented": "na",
                },
            },
            {"workshop_name": "动力部"},
        ],
    )
    assert card["header"]["title"]["content"] == "各车间填报内容汇总 · 2026-12-09"
    text = json.dumps(card, ensure_ascii=False)
    # 装置六态逐项展示（与公告/填报卡同措辞），含试生产/开车/停车
    assert "正在运行装置套数 5" in text
    assert "已停产装置套数 1" in text
    assert "检修装置套数 0" in text
    assert "试生产装置套数 0" in text
    assert "正在开车装置套数 0" in text
    assert "正在停车装置套数 0" in text
    assert "/6" not in text  # 不再展示各车间填的总数格
    assert "生产装置总套数" not in text
    assert "特殊作业 1 处" in text
    assert "隐患 1 条（整改：是）" in text
    assert "承包商作业 否" in text
    assert "培训 不涉及" in text
    assert "重大危险源状态 是" in text
    assert "包保责任制 不涉及" in text
    assert "动力部" in text and "未填报" in text
    assert "已提交车间" in text and "1 个" in text


def test_step2_card_lists_all_work_types_and_dike() -> None:
    """第②步：参考图全部作业类型都有输入格；罐区防火堤内动火为是/否下拉。"""
    values = forms.initial_values(
        {
            "dike_hot_work": True,
            "special_work": {"hot_work_special": 1, "lifting": 2},
        }
    )
    assert values["dike_hot_work"] == "yes"
    assert values["special_work"]["hot_work_special"] == 1
    assert values["special_work"]["lifting"] == 2
    expected = [
        "special_work.hot_work_special",
        "special_work.hot_work_level1",
        "special_work.hot_work_level2",
        "dike_hot_work",
        "special_work.confined_space",
        "special_work.blind_plate",
        "special_work.height_work",
        "special_work.lifting",
        "special_work.temporary_electricity",
        "special_work.excavation",
        "special_work.road_breaking",
        "special_work.maintenance",
        "special_work.other",
    ]
    for module in (forms.MODULE_REPORT, forms.MODULE_WORKSHOP):
        card = forms.build_step_card(
            "2026-12-09", 2, values, module=module, ws_name="201一车间",
        )
        form = next(
            el for el in card["body"]["elements"] if el.get("tag") == "form"
        )
        names = [
            el.get("name")
            for el in form["elements"]
            if el.get("tag") in ("input", "select_static")
        ]
        if module == forms.MODULE_REPORT:
            assert names == ["special_work_total", *expected]
        else:
            assert names == expected  # 车间卡不显示总数格
        dike = next(
            el for el in form["elements"] if el.get("name") == "dike_hot_work"
        )
        assert [opt["value"] for opt in dike["options"]] == [
            "yes", "no", "unknown", "na",
        ]
        text = json.dumps(form, ensure_ascii=False)
        assert "是否存在易燃易爆介质的重大危险源罐区防火堤内动火" in text
        assert "（当前：是）" in text
        defaults = {
            el.get("name"): el.get("default_value")
            for el in form["elements"]
            if el.get("tag") == "input"
        }
        assert defaults["special_work.hot_work_special"] == "1"
        assert defaults["special_work.lifting"] == "2"
        assert defaults["special_work.blind_plate"] == "0"


def test_merge_step2_dike_hot_work() -> None:
    merged = forms.merge_step_form_value(
        forms.default_form_values(),
        2,
        {"special_work.hot_work_special": "1", "dike_hot_work": "no"},
    )
    assert merged["special_work"]["hot_work_special"] == 1
    assert merged["dike_hot_work"] == "no"
    # 未选择 → 保持「未确认」
    untouched = forms.merge_step_form_value(
        forms.default_form_values(), 2, {}
    )
    assert untouched["dike_hot_work"] == "unknown"
    assert untouched["special_work"]["maintenance"] == 0


def test_default_enterprise_status_contains_all_work_types() -> None:
    from app.modules.safety.service.safety_commitment import (
        default_enterprise_status,
    )

    status = default_enterprise_status()
    assert set(status["special_work"]) == {
        key for key, _label in forms.SPECIAL_WORK_BREAKDOWN
    }
    assert status["dike_hot_work"] is None


def test_aggregate_fills_sums_all_work_types_and_dike() -> None:
    """特殊作业总数 = 各类子项相加；罐区防火堤内动火任一车间「是」即「是」。"""

    def _row(**fields: Any) -> SimpleNamespace:
        return SimpleNamespace(fields=fields)

    rows = [
        _row(
            special_work={"hot_work_special": 1, "blind_plate": 2, "lifting": "3"},
            dike_hot_work="no",
        ),
        _row(
            special_work={"hot_work_level1": 4, "maintenance": 1, "other": 1},
            dike_hot_work=True,
        ),
        _row(special_work={"height_work": 2}, dike_hot_work="na"),
    ]
    status = ws_service._aggregate_fills(rows)
    sw = status["special_work"]
    assert sw["hot_work_special"] == 1 and sw["blind_plate"] == 2
    assert sw["lifting"] == 3 and sw["hot_work_level1"] == 4
    assert sw["maintenance"] == 1 and sw["other"] == 1
    assert sw["temporary_electricity"] == 0
    assert sum(sw.values()) == 14
    assert status["special_work_total"] == 14
    assert status["dike_hot_work"] is True

    # 全部「否/不涉及」→ 否；未填 → None
    only_no = ws_service._aggregate_fills(
        [_row(dike_hot_work="no"), _row(dike_hot_work=None)]
    )
    assert only_no["dike_hot_work"] is False
    assert ws_service._aggregate_fills([_row()])["dike_hot_work"] is None


def test_workshop_fills_summary_card_lists_all_work_types() -> None:
    """汇总卡：特殊作业明细列出全部类型（合计与各类相加一致）+ 堤内动火。"""
    card = forms.build_workshop_fills_summary_card(
        "2026-12-09",
        [
            {
                "workshop_name": "201一车间",
                "filled_by_name": "张三",
                "fields": {
                    "special_work": {"hot_work_special": 1, "blind_plate": 2},
                    "dike_hot_work": True,
                },
            },
        ],
    )
    text = json.dumps(card, ensure_ascii=False)
    assert "特殊作业 3 处" in text
    assert "特级动火 1" in text and "盲板抽堵 2" in text
    assert "吊装 0" in text and "检维修 0" in text
    assert "罐区防火堤内动火 是" in text


def _form_inputs(card: dict[str, Any]) -> dict[str, Any]:
    form = next(
        el for el in card["body"]["elements"] if el.get("tag") == "form"
    )
    return {
        el.get("name"): el.get("default_value")
        for el in form["elements"]
        if el.get("tag") == "input"
    }


def test_safety_card_step3_has_staff_counts_and_prefill() -> None:
    """安全部汇总卡第③步有在岗/承包商人数格并预填聚合值；车间卡没有。"""
    values = forms.initial_values(
        {
            "hazard_count": 3,
            "on_duty_staff_count": 248,
            "contractor_staff_count": 8,
        }
    )
    assert values["hazard_count"] == 3
    assert values["on_duty_staff_count"] == 248
    assert values["contractor_staff_count"] == 8

    safety = forms.build_step_card("2026-12-09", 3, values)
    workshop = forms.build_step_card(
        "2026-12-09", 3, values,
        module=forms.MODULE_WORKSHOP, ws_name="201一车间",
    )
    safety_inputs = _form_inputs(safety)
    assert safety_inputs["hazard_count"] == "3"
    assert safety_inputs["on_duty_staff_count"] == "248"
    assert safety_inputs["contractor_staff_count"] == "8"
    text = json.dumps(safety, ensure_ascii=False)
    assert "当日生产厂区内在岗职工人数" in text
    assert "作业承包商人员数" in text
    workshop_inputs = _form_inputs(workshop)
    assert "on_duty_staff_count" not in workshop_inputs
    assert "contractor_staff_count" not in workshop_inputs

    merged = forms.merge_step_form_value(
        forms.default_form_values(),
        3,
        {"on_duty_staff_count": "248", "contractor_staff_count": "8"},
    )
    assert merged["on_duty_staff_count"] == 248
    assert merged["contractor_staff_count"] == 8


def _persons() -> dict[str, dict[str, str]]:
    return {
        "main": {"name": "史润", "phone": "13369529413"},
        "tech": {"name": "路龙龙", "phone": "19909571769"},
        "ops": {"name": "贾晓", "phone": ""},
    }


def test_render_commitment_text_announcement_placeholders() -> None:
    """公告模板占位替换：三责任人「姓名(电话)」+ 在岗/承包商人数。"""
    from app.modules.safety.service.safety_commitment import (
        DEFAULT_COMMITMENT_TEMPLATE,
    )

    rendered = forms.render_commitment_text(
        DEFAULT_COMMITMENT_TEMPLATE,
        "安全员",
        "2026-12-10",
        persons=_persons(),
        status={"on_duty_staff_count": 248, "contractor_staff_count": 8},
    )
    assert (
        "主要负责人史润(13369529413)、技术负责人路龙龙(19909571769)、"
        "操作负责人贾晓" in rendered
    )
    assert "在岗职工248人、作业承包商人员8人" in rendered
    assert "{" not in rendered

    # 责任人未配置：主要负责人兜底当前承诺人，其余显示 —；人数缺省 0
    empty = {
        key: {"name": "", "phone": ""} for key in ("main", "tech", "ops")
    }
    fallback = forms.render_commitment_text(
        DEFAULT_COMMITMENT_TEMPLATE, "安全员", "2026-12-10", persons=empty,
    )
    assert "主要负责人安全员、技术负责人—、操作负责人—" in fallback
    assert "在岗职工0人、作业承包商人员0人" in fallback


def test_commitment_paragraph_switches_legacy_default() -> None:
    """存量旧默认模板正文展示时换成公告模板；用户改过的正文原样保留。"""
    from app.modules.safety.service import safety_commitment as svc

    legacy = svc._LEGACY_DEFAULT_TEMPLATE.format(date="2026-12-09")
    assert svc.is_legacy_default_text(legacy)
    assert not svc.is_legacy_default_text(
        legacy.replace("五、", "五（已改）、")
    )
    assert not svc.is_legacy_default_text(None)

    report = SimpleNamespace(
        commitment_text=legacy,
        publisher_name="安全员",
        report_date=date(2026, 12, 9),
        enterprise_status={"on_duty_staff_count": 248},
    )
    paragraph = svc.render_commitment_paragraph(report, _persons())
    assert paragraph.startswith("今日我公司已完成安全风险研判")
    assert "主要负责人史润(13369529413)" in paragraph
    assert "在岗职工248人" in paragraph

    custom = SimpleNamespace(
        commitment_text="自定义正文",
        publisher_name="安全员",
        report_date=date(2026, 12, 9),
        enterprise_status={},
    )
    assert svc.render_commitment_paragraph(custom, _persons()) == "自定义正文"


async def test_resolve_commitment_persons_keyword_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """按角色关键字匹配，未命名的按配置顺序补位；姓名/电话回退用户资料。"""
    from app.modules.safety.service import commitment_signatures as sig

    class _User:
        name = "平台姓名"
        mobile = "+8613800000000"

    class _DB:
        async def execute(self, *_a: Any, **_kw: Any) -> Any:
            return SimpleNamespace(scalar_one_or_none=lambda: _User())

    settings = SimpleNamespace(
        commitment_signers=[
            {"role": "技术负责人", "name": "李总", "open_id": "ou-b", "phone": "1"},
            {"role": "签名领导", "name": "", "open_id": "ou-x"},
            {"role": "操作负责人", "name": "赵总", "open_id": "ou-c", "phone": "3"},
        ],
        commitment_signer_open_id="",
    )

    async def _settings(_db: Any) -> Any:
        return settings

    monkeypatch.setattr(commitment_notify, "get_commitment_settings", _settings)
    persons = await sig.resolve_commitment_persons(_DB())
    assert persons["tech"] == {"name": "李总", "phone": "1"}
    assert persons["ops"] == {"name": "赵总", "phone": "3"}
    # 「签名领导」未命中关键字，按顺序补到空着的 main 槽位；姓名/电话回退
    # 用户资料（手机号去掉 +86 国家码，按 11 位公示）
    assert persons["main"] == {"name": "平台姓名", "phone": "13800000000"}

    from app.modules.safety.service.commitment_signatures import (
        _normalize_phone,
    )

    # 配置里填写的电话原样保留（含 +86 / 座机等）
    assert _normalize_phone("+8613900000000") == "13900000000"
    assert _normalize_phone(" 13900000000 ") == "13900000000"
    assert _normalize_phone("+861390000") == "+861390000"

    # 旧单值列兼容：未配列表时按主要负责人处理
    settings.commitment_signers = []
    settings.commitment_signer_open_id = "ou-legacy"
    legacy = await sig.resolve_commitment_persons(_DB())
    assert legacy["main"]["name"] == "平台姓名"
    assert legacy["main"]["phone"] == "13800000000"
    assert legacy["tech"] == {"name": "", "phone": ""}

    # 未配置签署人：全部为空且不查库
    settings.commitment_signer_open_id = ""
    monkeypatch.setattr(commitment_notify, "get_commitment_settings", _settings)
    empty = await sig.resolve_commitment_persons(_DB())
    assert empty == {
        key: {"name": "", "phone": ""} for key in ("main", "tech", "ops")
    }


def test_build_signature_card_reuse_button() -> None:
    card = forms.build_signature_card(
        "2026-11-09", "王总", "**承诺日期**：2026-11-09",
        "http://x/commitment-sign/tok", reuse_available=True,
    )
    texts = [
        el.get("text", {}).get("content", "")
        for el in card["body"]["elements"]
        if el.get("tag") == "button"
    ]
    assert any("用上次签名" in t for t in texts)
    card2 = forms.build_signature_card(
        "2026-11-09", "王总", "摘要", "http://x", reuse_available=False,
    )
    texts2 = [
        el.get("text", {}).get("content", "")
        for el in card2["body"]["elements"]
        if el.get("tag") == "button"
    ]
    assert not any("用上次签名" in t for t in texts2)


# ── 车间配置与汇总 ──


async def test_workshop_seed_and_progress(db_session: AsyncSession) -> None:
    configs = await ws_service.list_configs(db_session)
    assert len(configs) >= len(WORKSHOP_SEED_NAMES)
    assert configs, "车间配置应有数据"
    assert any(c.workshop_name == "动力科" for c in configs)
    progress = await ws_service.fills_progress(db_session, date.today())
    enabled_count = len(
        await ws_service.list_configs(db_session, enabled_only=True)
    )
    assert progress["total"] == enabled_count
    assert progress["filled"] == 0


async def test_save_workshop_fill_overwrites(db_session: AsyncSession) -> None:
    await ws_service.list_configs(db_session)
    first = await ws_service.save_workshop_fill(
        db_session, date.today(), "锅炉",
        {"workshop_total": 12, "hazard_count": 1},
        filled_by_name="张起智", filled_by_open_id="ou-a", source="feishu",
    )
    again = await ws_service.save_workshop_fill(
        db_session, date.today(), "锅炉",
        {"workshop_total": 12, "hazard_count": 0},
        filled_by_name="张起智", filled_by_open_id="ou-a", source="feishu",
    )
    assert again.id == first.id
    assert again.fields["hazard_count"] == 0


async def test_summarize_incomplete_and_complete(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await ws_service.list_configs(db_session)
    configs = await ws_service.list_configs(db_session, enabled_only=True)

    # 未齐全：不汇总
    summarized, report = await ws_service.summarize_if_complete(
        db_session, date.today()
    )
    assert summarized is False and report is None

    # 全部车间填齐 → 汇总进日报（AI mock 失败不阻断）
    from types import SimpleNamespace

    from app.core.llm.exceptions import LLMConfigError
    from app.modules.safety.service import safety_commitment_risk

    monkeypatch.setattr(
        safety_commitment_risk,
        "llm_client",
        SimpleNamespace(
            chat_json=AsyncMock(side_effect=LLMConfigError("未配置"))
        ),
    )
    fields = {"workshop_total": 1, "workshop_running": 1}
    for idx, cfg in enumerate(configs):
        await ws_service.save_workshop_fill(
            db_session, date.today(), cfg.workshop_name,
            {
                **fields,
                "special_work_total": idx + 1,
                "special_work": {"hot_work_level1": idx},
                "hazard_count": idx,
                "hazard_rectified": "yes" if idx % 2 == 0 else "no",
                "contractor_work": "yes" if idx == 0 else "no",
                "contractor_trained": "yes" if idx == 0 else "na",
            },
            filled_by_name="负责人", filled_by_open_id=f"ou-{idx}",
        )
    summarized, report = await ws_service.summarize_if_complete(
        db_session, date.today()
    )
    assert summarized is True and report is not None
    # 生产装置总套数 = 正在运行 + 已停产 + 正在停车 + 正在开车（每车间
    # running=1 → 共 N 个）；特殊作业总数 = 子项相加（不取各车间填的总数格）
    assert report.enterprise_status["workshop_total"] == len(configs)
    assert report.enterprise_status["special_work_total"] == sum(
        idx for idx in range(len(configs))
    )
    assert report.enterprise_status["contractor_work"] is True
    assert report.enterprise_status["contractor_trained"] is True
    assert report.enterprise_status["hazard_rectified"] is False
    assert report.enterprise_status["person_main"] == ""
    assert len(report.workshop_summary) == len(configs)
    assert report.fill_source == "feishu_summary"

    # 幂等：再跑不再重复汇总
    again, _ = await ws_service.summarize_if_complete(db_session, date.today())
    assert again is False


async def test_missing_workshops(db_session: AsyncSession) -> None:
    configs = await ws_service.list_configs(db_session)
    await ws_service.save_workshop_fill(
        db_session, date.today(), configs[0].workshop_name, {},
        filled_by_name="x", filled_by_open_id="ou-x",
    )
    missing = await ws_service.missing_workshops(db_session, date.today())
    assert len(missing) == len(configs) - 1
    assert configs[0].workshop_name not in {c.workshop_name for c in missing}


async def test_aggregate_fills_normalizes_bool_and_na() -> None:
    """聚合兼容布尔/字符串两种状态值；承包商培训只统计确有承包商的车间。"""
    rows = [
        SimpleNamespace(
            fields={
                "workshop_total": 2,
                "workshop_running": 2,
                "contractor_work": True,
                "contractor_trained": False,
                "hazard_rectified": True,
                "responsibility_implemented": True,
            }
        ),
        SimpleNamespace(
            fields={
                "workshop_total": 3,
                "workshop_stopped": 1,
                "contractor_work": False,
                "contractor_trained": "na",
                "hazard_rectified": "no",
            }
        ),
    ]
    status = ws_service._aggregate_fills(rows)
    # 总数是派生值：运行+停产+检修相加（2+1），不取各车间填的总数格
    assert status["workshop_total"] == 3
    assert status["contractor_work"] is True
    assert status["contractor_trained"] is False
    assert status["hazard_rectified"] is False
    assert status["responsibility_implemented"] is True

    rows_na = [SimpleNamespace(fields={"contractor_work": "no"})]
    na_status = ws_service._aggregate_fills(rows_na)
    assert na_status["contractor_work"] is False
    assert na_status["contractor_trained"] is None


async def test_ensure_seed_only_once_and_save_deletes_missing(
    db_session: AsyncSession,
) -> None:
    """种子只在空表播种一次；保存缺失的行按用户删除软删，不再回填。"""
    configs = await ws_service.list_configs(db_session, ensure=True)
    assert len(configs) == len(WORKSHOP_SEED_NAMES)

    # 用户删除一个车间（软删）→ 不会按名称补回
    from sqlalchemy import text

    target = configs[0].workshop_name
    await db_session.execute(
        text(
            "update safety.safety_commitment_workshop_configs "
            "set is_deleted = true where workshop_name = :name"
        ),
        {"name": target},
    )
    await db_session.commit()
    configs = await ws_service.list_configs(db_session, ensure=True)
    assert len(configs) == len(WORKSHOP_SEED_NAMES) - 1
    assert all(c.workshop_name != target for c in configs)

    # 保存配置：提交里缺失的既有行按用户删除软删
    keep = configs[0]
    saved = await ws_service.save_configs(
        db_session,
        [
            {
                "id": str(keep.id),
                "workshop_name": keep.workshop_name,
                "reporter_open_id": keep.reporter_open_id,
                "reporter_name": keep.reporter_name,
                "sort_order": keep.sort_order,
                "is_enabled": keep.is_enabled,
            }
        ],
    )
    assert len(saved) == 1
    assert saved[0].workshop_name == keep.workshop_name


# ── 推送 ──


@pytest.fixture
def _mock_send(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    sent_open_ids: list[str] = []

    async def _fake_send_raw_card(open_id: str, card: dict) -> str | None:
        sent_open_ids.append(open_id)
        return "om_test_message"

    monkeypatch.setattr(commitment_notify, "send_raw_card", _fake_send_raw_card)
    return sent_open_ids


async def test_push_workshop_cards(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    _mock_send: list[str],
) -> None:
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: SimpleNamespace(
            FRONTEND_URL="https://demo.example.com", BACKEND_PUBLIC_URL=""
        ),
    )
    configs = await ws_service.list_configs(db_session)
    assert len(configs) >= len(WORKSHOP_SEED_NAMES)

    # 无负责人：全部进 missing
    sent, failed, missing = await commitment_notify.push_workshop_cards(
        db_session, date.today().isoformat()
    )
    assert (sent, failed) == (0, 0) and len(missing) == len(configs)

    # 配置前两个负责人：只推这两个
    for cfg in configs[:2]:
        cfg.reporter_open_id = f"ou-{cfg.workshop_name[:2]}"
        cfg.reporter_name = "负责人"
    await db_session.commit()
    sent, failed, missing = await commitment_notify.push_workshop_cards(
        db_session, date.today().isoformat()
    )
    expected_oid = f"ou-{configs[0].workshop_name[:2]}"
    assert failed == 0 and sent == 1
    assert _mock_send == [expected_oid]


async def test_push_remind_cards_skips_filled(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    _mock_send: list[str],
) -> None:
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: SimpleNamespace(
            FRONTEND_URL="https://demo.example.com", BACKEND_PUBLIC_URL=""
        ),
    )
    configs = await ws_service.list_configs(db_session)
    for cfg in configs:
        cfg.reporter_open_id = f"ou-{cfg.workshop_name[:3]}"
    await db_session.commit()
    await ws_service.save_workshop_fill(
        db_session, date.today(), configs[0].workshop_name, {},
        filled_by_name="x", filled_by_open_id="ou-x",
    )
    sent, failed = await commitment_notify.push_remind_cards(
        db_session, date.today().isoformat()
    )
    assert failed == 0
    assert len(_mock_send) == sent == len({c.reporter_open_id for c in configs[1:]})


async def test_push_summary_to_safety(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.safety.feishu import commitment_chat_handler as _handler

    sent_open: list[str] = []

    async def _fake_send_raw_card(open_id: str, card: dict) -> str | None:
        sent_open.append(open_id)
        return "om-sum"

    monkeypatch.setattr(commitment_notify, "send_raw_card", _fake_send_raw_card)

    async def _bound(db: Any, oid: str) -> Any:
        return SimpleNamespace(id="u-1", name="安全部", feishu_open_id=oid)

    monkeypatch.setattr(_handler, "_ensure_bound_user", _bound)

    async def _cache_set(key: str, payload: str, ex: int = 0) -> None:
        return None

    monkeypatch.setattr(_handler, "cache_set", _cache_set)
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: SimpleNamespace(
            FRONTEND_URL="https://demo.example.com", BACKEND_PUBLIC_URL=""
        ),
    )
    settings = SafetyFeishuAppSettings(
        app_id=f"{_MARK}app",
        app_secret="x",
        commitment_safety_user_ids=["ou-safety-1", "ou-safety-1", "ou-safety-2"],
    )

    async def _fake_settings(_db: Any) -> Any:
        return settings

    monkeypatch.setattr(
        "app.modules.safety.service.commitment_notify.get_commitment_settings",
        _fake_settings,
    )
    aggregate = {
        "workshop_total": 14,
        "workshop_running": 6,
        "hazard_count": 3,
        "hazard_rectified": True,
    }
    item = {
        "report_date": "2026-11-09",
        "enterprise_status": aggregate,
        "commitment_text": "今日郑重承诺。",
        "workshop_summary": [
            {
                "workshop_name": "锅炉",
                "filled_by_name": "张三",
                "fields": {
                    "workshop_total": 6,
                    "workshop_running": 5,
                    "special_work_total": 1,
                    "hazard_count": 2,
                    "hazard_rectified": "yes",
                    "contractor_work": "no",
                    "contractor_trained": "na",
                    "major_hazard_safe": "yes",
                    "responsibility_implemented": "yes",
                },
            }
        ],
    }
    sent, failed = await commitment_notify.push_summary_to_safety(
        db_session, item
    )
    # 每人 2 条：①各车间填报内容汇总 ②可编辑全厂汇总表单卡（预填聚合值）
    assert (sent, failed) == (4, 0)
    assert sent_open == ["ou-safety-1", "ou-safety-1", "ou-safety-2", "ou-safety-2"]

    # 未配置安全部人员 → 跳过推送
    settings.commitment_safety_user_ids = []
    sent_open.clear()
    assert await commitment_notify.push_summary_to_safety(db_session, item) == (
        0,
        0,
    )
    assert sent_open == []


async def test_confirm_safety_missing_report_and_audit_failure(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """日报不存在先到失败；审计异常不阻断确认。"""
    ok, reason = await commitment_notify.confirm_safety(
        db_session, uuid4(), "ou-safety-1", "web"
    )
    assert ok is False
    assert "不存在" in reason

    async def _fake_push(_db: Any, _item: dict) -> tuple[int, int, int]:
        return 1, 0, 0

    monkeypatch.setattr(commitment_notify, "push_signature_cards", _fake_push)
    report = SafetyCommitmentReport(
        id=uuid4(),
        report_date=date(2026, 11, 10),
        enterprise_status={"workshop_total": 1},
        status="draft",
    )
    db_session.add(report)
    await db_session.flush()

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("audit down")

    monkeypatch.setattr(
        "app.platform.audit.service.record_audit_log", _boom
    )
    ok2, reason2 = await commitment_notify.confirm_safety(
        db_session, report.id, "ou-safety-2", "feishu"
    )
    assert ok2 is True and reason2 == ""


async def test_confirm_safety_first_wins(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    pushed: list[str] = []

    async def _fake_push(_db: Any, item: dict) -> tuple[int, int, int]:
        pushed.append(str(item.get("report_date") or ""))
        return 1, 0, 0

    monkeypatch.setattr(
        commitment_notify, "push_signature_cards", _fake_push
    )
    report = SafetyCommitmentReport(
        id=uuid4(),
        report_date=date(2026, 11, 9),
        enterprise_status={"workshop_total": 1},
        commitment_text="今日郑重承诺。",
        status="draft",
    )
    db_session.add(report)
    await db_session.flush()

    ok, reason = await commitment_notify.confirm_safety(
        db_session, report.id, "ou-safety-1", "web", publisher_name="秦刚"
    )
    assert ok is True and reason == ""
    await db_session.refresh(report)
    assert report.safety_confirmed_at is not None
    assert report.safety_confirmed_by == "ou-safety-1"
    assert report.safety_confirm_source == "web"
    assert report.status == "published"
    # 平台确认携带的承诺人（主要负责人）姓名写入日报
    assert report.publisher_name == "秦刚"
    assert pushed == ["2026-11-09"]

    # 另一入口再来确认：先到生效，返回已由平台确认
    ok2, reason2 = await commitment_notify.confirm_safety(
        db_session, report.id, "ou-safety-2", "feishu"
    )
    assert ok2 is False
    assert "已由平台确认" in reason2


async def test_push_signature_cards(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent_open_ids: list[str] = []

    async def _fake_send_raw_card(open_id: str, card: dict) -> str | None:
        sent_open_ids.append(open_id)
        return "om_sign"

    monkeypatch.setattr(commitment_notify, "send_raw_card", _fake_send_raw_card)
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
                {"role": "主要负责人", "name": "王总", "open_id": "ou-signer-1"},
                {"role": "技术负责人", "name": "李总", "open_id": "ou-signer-2"},
                {"role": "操作负责人", "name": "赵总", "open_id": ""},
            ],
        )
    )
    await db_session.flush()

    item = {
        "id": "00000000-0000-0000-0000-000000000000",
        "report_date": "2026-11-09",
        "enterprise_status": {},
        "publisher_name": "秦刚",
    }
    sent, failed, unconfigured = await commitment_notify.push_signature_cards(
        db_session, item
    )
    # 只推主要负责人；技术/操作负责人仅公示，不推签署卡
    assert (sent, failed) == (1, 0)
    assert sent_open_ids == ["ou-signer-1"]

    # 未按角色命名时：配置的第一位即主要负责人（配置谁推谁）
    sent_open_ids.clear()
    settings = await commitment_notify.get_commitment_settings(db_session)
    settings.commitment_signers = [
        {"role": "签署人1", "name": "王总", "open_id": "ou-signer-2"},
        {"role": "签署人2", "name": "李总", "open_id": "ou-signer-3"},
    ]
    await db_session.flush()
    sent, failed, _ = await commitment_notify.push_signature_cards(
        db_session, item
    )
    assert (sent, failed) == (1, 0)
    assert sent_open_ids == ["ou-signer-2"]

    # 无签署人配置：跳过
    await _cleanup_tables(db_session)
    sent, failed, _ = await commitment_notify.push_signature_cards(
        db_session, item
    )
    assert (sent, failed) == (0, 0)


async def test_signature_status_main_only(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """签署进度只看主要负责人：签完即生效；技术负责人的签名归入 extra。"""
    from app.modules.safety.service.commitment_signatures import (
        resolve_signing_signers,
        save_signature,
        signature_status,
    )

    settings = SafetyFeishuAppSettings(
        app_id=f"{_MARK}app",
        app_secret="x",
        commitment_signers=[
            {"role": "主要负责人", "name": "王总", "open_id": "ou-s1"},
            {"role": "技术负责人", "name": "李总", "open_id": "ou-s2"},
        ],
    )
    monkeypatch.setattr(
        "app.modules.safety.service.commitment_notify.get_commitment_settings",
        AsyncMock(return_value=settings),
    )
    assert [s["open_id"] for s in resolve_signing_signers(settings)] == ["ou-s1"]
    status = await signature_status(db_session, date.today())
    assert (status["signed_count"], status["total"]) == (0, 1)
    assert status["all_signed"] is False
    await save_signature(
        db_session, report_date=date.today(), signer_open_id="ou-s1",
        signer_name="王总", image_key="commitment-signatures/a.png",
    )
    status = await signature_status(db_session, date.today())
    assert (status["signed_count"], status["total"]) == (1, 1)
    assert status["all_signed"] is True
    await save_signature(
        db_session, report_date=date.today(), signer_open_id="ou-s2",
        signer_name="李总", image_key="commitment-signatures/b.png",
        reused=True,
    )
    status2 = await signature_status(db_session, date.today())
    assert status2["all_signed"] is True
    assert status2["signed_count"] == 1
    assert status2["extra_signatures"][0]["name"] == "李总"
    assert status2["extra_signatures"][0]["role"] == "技术负责人"
    assert resolve_signing_signers(None) == []


async def test_sign_token_roundtrip() -> None:
    token = create_sign_token(
        report_id="r-1", report_date="2026-11-09",
        open_id="ou-signer", signer_name="王总",
    )
    payload = verify_token(token)
    assert payload is not None
    assert payload["act"] == "commitment_sign"
    assert payload["rid"] == "r-1"
    assert payload["nm"] == "王总"
    assert verify_token(token + "tampered") is None


async def test_signature_reuse(db_session: AsyncSession) -> None:
    assert await reuse_or_none(db_session, signer_open_id="ou-signer") is None
    await save_signature(
        db_session,
        report_date=date.today() - timedelta(days=1),
        signer_open_id="ou-signer",
        signer_name="王总",
        image_key="commitment-signatures/old.png",
        reused=False,
    )
    image_key = await reuse_or_none(db_session, signer_open_id="ou-signer")
    assert image_key == "commitment-signatures/old.png"

    # 重签覆盖当日
    row = await save_signature(
        db_session,
        report_date=date.today(),
        signer_open_id="ou-signer",
        signer_name="王总",
        image_key="commitment-signatures/new.png",
        reused=True,
    )
    assert row.reused is True
    again = await save_signature(
        db_session,
        report_date=date.today(),
        signer_open_id="ou-signer",
        signer_name="王总",
        image_key="commitment-signatures/newest.png",
        reused=False,
    )
    assert again.id == row.id
    assert again.image_key == "commitment-signatures/newest.png"


# ── 多签署人定向覆盖（改动行覆盖率门禁） ──


async def test_resolve_signers_legacy_and_clean(db_session: AsyncSession) -> None:
    """旧单值列兼容 + 空行过滤（feishu_settings._clean_signers 分支）。"""
    from app.modules.safety.service.feishu_settings import _clean_signers

    assert _clean_signers(None) == []
    assert _clean_signers([{"role": "主要负责人", "open_id": ""}]) == []
    cleaned = _clean_signers(
        [
            {"role": "主要负责人", "name": "王总", "open_id": " ou-a "},
            {"role": "技术负责人", "name": "李总", "open_id": "ou-b"},
            {"role": "操作负责人", "name": "赵总", "open_id": "ou-c"},
        ]
    )
    assert cleaned[0]["open_id"] == "ou-a"
    assert len(cleaned) == 3
    # 公示用电话随签署人配置保留；未填为空串
    with_phone = _clean_signers(
        [{"role": "主要负责人", "name": "王总", "open_id": "ou-a", "phone": " 139 "}]
    )
    assert with_phone[0]["phone"] == "139"
    assert cleaned[0]["phone"] == ""


async def test_signature_status_legacy_signer_and_extra(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """旧单值列兼容 + 名单外历史签名归入 extra。"""
    from app.modules.safety.service.commitment_notify import (
        get_commitment_settings,
    )
    from app.modules.safety.service.commitment_signatures import (
        save_signature,
        signature_status,
    )

    db_session.add(
        SafetyFeishuAppSettings(
            app_id=f"{_MARK}app",
            app_secret="x",
            commitment_signer_open_id="ou-legacy",
        )
    )
    await db_session.flush()
    async def _fake_settings(_db: Any) -> Any:
        return await get_commitment_settings(db_session)

    monkeypatch.setattr(
        "app.modules.safety.service.commitment_notify.get_commitment_settings",
        _fake_settings,
    )
    await save_signature(
        db_session, report_date=date.today(), signer_open_id="ou-legacy",
        signer_name="王总", image_key="commitment-signatures/l.png",
    )
    await save_signature(
        db_session, report_date=date.today(), signer_open_id="ou-gone",
        signer_name="前签署人", image_key="commitment-signatures/g.png",
    )
    status = await signature_status(db_session, date.today())
    assert status["total"] == 1
    assert status["signers"][0]["name"] == "王总"
    assert status["all_signed"] is True
    assert status["extra_signatures"][0]["name"] == "前签署人"


async def test_push_signature_cards_name_fallback(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    _mock_send: list[str],
) -> None:
    """签署人无 name 时回退平台用户名/角色名（notify 分支）。"""
    from app.modules.safety.service import commitment_notify
    from app.platform.identity.models import User

    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: SimpleNamespace(
            FRONTEND_URL="https://demo.example.com",
            BACKEND_PUBLIC_URL="",
            SECRET_KEY="test-secret",
            SIGN_RELAY_GATEWAY_BASE="",
        ),
    )
    user = User(
        id=uuid4(),
        name="平台名王总",
        role="user",
        status="active",
        feishu_open_id=f"ou-fallback-{uuid4().hex[:8]}",
    )
    db_session.add(user)
    settings = SafetyFeishuAppSettings(
        app_id=f"{_MARK}app",
        app_secret="x",
        commitment_signers=[
            {"role": "主要负责人", "name": "", "open_id": user.feishu_open_id}
        ],
    )

    async def _fake_settings(_db: Any) -> Any:
        return settings

    monkeypatch.setattr(
        "app.modules.safety.service.commitment_notify.get_commitment_settings",
        _fake_settings,
    )

    item = {
        "id": "00000000-0000-0000-0000-000000000000",
        "report_date": "2026-11-09",
        "enterprise_status": {},
    }
    sent, failed, _ = await commitment_notify.push_signature_cards(db_session, item)
    assert (sent, failed) == (1, 0)
    assert _mock_send == [user.feishu_open_id]


def test_render_sign_page_contains_token_and_post_url() -> None:
    """免登手写板页渲染（token/post_url 嵌入）。"""
    from app.modules.safety.service.commitment_signatures import render_sign_page

    page = render_sign_page(
        report_date="2026-11-09", signer_name="王总",
        token="tok-abc", post_url="/api/v1/safety/commitment-sign",
    )
    assert "tok-abc" in page
    assert "/api/v1/safety/commitment-sign" in page
    assert "2026-11-09" in page
    assert "王总" in page
    assert "企业安全承诺签署" in page
