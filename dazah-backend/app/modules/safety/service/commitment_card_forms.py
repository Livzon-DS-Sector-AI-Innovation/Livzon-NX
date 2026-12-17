"""安全承诺填报飞书卡片构建器（卡片 JSON 2.0）。

分步表单（仿作业票 chat 卡）：车间装置 → 特殊危险作业 → 隐患与承包商 →
重大危险源与承诺确认。字段名与日报 enterprise_status JSONB 键一致。

同一套分步构建器服务两类表单（module 区分，落库目标不同）::

    module="commitment"    安全员/负责人 DM 填报 → 当日日报
    module="commitment_ws" 车间填报（value/name 额外携带车间名）→ 车间填报记录

按钮 value 协议（card.action.trigger 回调分派）::

    {"module": "...", "act": "...", "date": "YYYY-MM-DD", "step": n[, "ws": 车间名]}
    act ∈ start_form / step_save / form_prev / form_cancel / submit

form_submit 回调不回传 value，动作编码进按钮 name：
``cm|{module}|{act}|{date}|{step}[|{ws}]``；表单提交时 ``action.form_value``
携带 input/select 的 name→value。
"""

from __future__ import annotations

import re
from typing import Any

MODULE_REPORT = "commitment"
MODULE_WORKSHOP = "commitment_ws"

# 步骤定义：1 车间装置 2 特殊作业 3 隐患/承包商 4 重大危险源+承诺确认
STEP_TITLES = {
    1: "① 车间与装置状态",
    2: "② 当日特殊危险作业",
    3: "③ 隐患与承包商作业",
    4: "④ 重大危险源与承诺确认",
}
TOTAL_STEPS = len(STEP_TITLES)

YES_NO_OPTIONS = [
    {"label": "是", "value": "yes"},
    {"label": "否", "value": "no"},
    {"label": "未确认", "value": "unknown"},
]

# 部分题目并非所有车间都涉及（如无承包商作业、无重大危险源包保责任），
# 提供「不涉及」选项，落库存 None（与未确认同为中性值）
YES_NO_NA_OPTIONS = [
    *YES_NO_OPTIONS,
    {"label": "不涉及", "value": "na"},
]

# 字段名与承诺公告「生产企业状态」逐项同措辞（图里叫"装置套数"）；六个装置
# 状态互斥（每套装置只计一种），公告取值口径见 commitment_workshops._aggregate_fills
_NUM_FIELDS: dict[int, list[tuple[str, str]]] = {
    1: [
        ("workshop_total", "生产装置总套数"),
        ("workshop_running", "正在运行装置套数"),
        ("workshop_stopped", "已停产装置套数"),
        ("workshop_maintenance", "检修装置套数"),
        ("trial_production_count", "试生产装置套数"),
        ("startup_count", "正在开车装置套数"),
        ("shutdown_count", "正在停车装置套数"),
    ],
    2: [
        ("special_work_total", "特殊作业总数"),
        ("special_work.hot_work_special", "特级动火作业"),
        ("special_work.hot_work_level1", "一级动火作业"),
        ("special_work.hot_work_level2", "二级动火作业"),
        ("special_work.confined_space", "进入受限空间作业"),
        ("special_work.blind_plate", "盲板抽堵作业"),
        ("special_work.height_work", "高处作业"),
        ("special_work.lifting", "吊装作业"),
        ("special_work.temporary_electricity", "临时用电作业"),
        ("special_work.excavation", "动土作业"),
        ("special_work.road_breaking", "断路作业"),
        ("special_work.maintenance", "检维修作业"),
        ("special_work.other", "其他危险作业"),
    ],
}

# 车间填报卡不显示总数输入格：单个车间填不出全厂数，总数由聚合派生
# （生产装置总套数=运行+已停产+停车+开车，见公告注行；特殊作业总数=各类子项相加）
WS_DERIVED_TOTAL_FIELDS = {"workshop_total", "special_work_total"}

# 特殊作业计分子项（键, 汇总文案）：顺序与承诺公告「生产企业状态」一致，
# 特殊作业总数 = 各子项相加。表单、汇总卡与全厂聚合共用同一份清单。
SPECIAL_WORK_BREAKDOWN: tuple[tuple[str, str], ...] = (
    ("hot_work_special", "特级动火"),
    ("hot_work_level1", "一级动火"),
    ("hot_work_level2", "二级动火"),
    ("confined_space", "进入受限空间"),
    ("blind_plate", "盲板抽堵"),
    ("height_work", "高处"),
    ("lifting", "吊装"),
    ("temporary_electricity", "临时用电"),
    ("excavation", "动土"),
    ("road_breaking", "断路"),
    ("maintenance", "检维修"),
    ("other", "其他"),
)

# 罐区防火堤内动火是「是/否」项（非计分数），与动火作业同在第②步
DIKE_HOT_WORK_LABEL = "是否存在易燃易爆介质的重大危险源罐区防火堤内动火"

# 仅安全部汇总卡显示的数字格（全厂人数，车间填不出）：承诺公告公示用
_SAFETY_ONLY_NUM_LABELS: dict[str, str] = {
    "on_duty_staff_count": "当日生产厂区内在岗职工人数",
    "contractor_staff_count": "作业承包商人员数",
}

# 装置六态（不含派生的总套数）：汇总卡逐车间展示用，与填报卡同一份清单
_UNIT_STATE_FIELDS: tuple[tuple[str, str], ...] = tuple(_NUM_FIELDS[1][1:])


def cm_submit_name(
    act: str, report_date: str, step: int, module: str = MODULE_REPORT,
    ws_name: str = "",
) -> str:
    """form_submit 按钮的动作编码（回调不回传 value，只回传 name）。

    格式 ``cm|{module}|{act}|{date}|{step}[|{ws_name}]``，由承诺分发器
    还原；车间名可能含括号等字符但不允许含 ``|``（配置侧已校验）。
    旧 4 段格式（无 module 段）按 module=commitment 兼容解析。
    """
    prefix = "cm" if module == MODULE_REPORT else "cmws"
    if ws_name:
        return f"{prefix}|{act}|{report_date}|{step}|{ws_name}"
    return f"cm|{module}|{act}|{report_date}|{step}"


def parse_submit_name(name: str) -> dict[str, Any] | None:
    """还原 cm_submit_name 编码；非本模块格式返回 None。"""
    parts = str(name or "").split("|")
    if parts[0] == "cm" and len(parts) >= 5:
        return {
            "module": parts[1],
            "act": parts[2],
            "date": parts[3],
            "step": parts[4],
            "ws": "|".join(parts[5:]) or "",
        }
    if parts[0] == "cmws" and len(parts) >= 5:
        return {
            "module": MODULE_WORKSHOP,
            "act": parts[1],
            "date": parts[2],
            "step": parts[3],
            "ws": "|".join(parts[4:]),
        }
    # 旧 4 段格式兼容：cm|{act}|{date}|{step}
    if parts[0] == "cm" and len(parts) == 4:
        return {
            "module": MODULE_REPORT,
            "act": parts[1],
            "date": parts[2],
            "step": parts[3],
            "ws": "",
        }
    return None


def _btn(
    text: str,
    value: dict[str, Any],
    *,
    module: str = MODULE_REPORT,
    type_: str = "default",
    form_submit: bool = False,
) -> dict[str, Any]:
    button: dict[str, Any] = {
        "tag": "button",
        "text": {"tag": "plain_text", "content": text},
        "type": type_,
        "value": {"module": module, **value},
    }
    if form_submit:
        # 卡片 2.0：表单提交按钮显式声明；回调按钮必须省略 action_type
        # （显式 "callback" 会被判 action_type is invalid，缺省即回调）
        button["action_type"] = "form_submit"
        button["form_action_type"] = "submit"
    return button


def _input(
    name: str,
    label: str,
    *,
    default: str | None = None,
    placeholder: str = "请输入",
) -> dict[str, Any]:
    element: dict[str, Any] = {
        "tag": "input",
        "name": name,
        "placeholder": {"tag": "plain_text", "content": placeholder},
        "width": "default",
        # input/select 的 label 属性只支持 plain_text（markdown tag 会被
        # 卡片校验拒绝 ErrCode 200621）
        "label": {"tag": "plain_text", "content": label},
    }
    if default:
        element["default_value"] = default
    return element


def _select(
    name: str,
    options: list[dict[str, str]],
    *,
    placeholder: str = "请选择",
) -> dict[str, Any]:
    """下拉框。卡片 2.0 的 select_static 仅支持 tag/name/options/placeholder
    （无 label、无 default_value——作业票级别选择也因此用按钮代替），
    标签与当前值需放在前一行 markdown 文本里。"""
    element: dict[str, Any] = {
        "tag": "select_static",
        "name": name,
        "options": [
            {
                "text": {"tag": "plain_text", "content": item["label"]},
                "value": item["value"],
            }
            for item in options
        ],
        "placeholder": {"tag": "plain_text", "content": placeholder},
    }
    return element


def _md(content: str) -> dict[str, Any]:
    return {"tag": "markdown", "content": content}


def _hr() -> dict[str, Any]:
    return {"tag": "hr"}


def _card(
    title: str,
    elements: list[dict[str, Any]],
    *,
    template: str = "blue",
) -> dict[str, Any]:
    return {
        "schema": "2.0",
        "config": {"update_multi": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "body": {"elements": elements},
    }


def _get_path(values: dict[str, Any], dotted: str) -> Any:
    node: Any = values
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _set_path(values: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = values
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def _num_display(value: Any) -> str:
    if value is None or value == "":
        return "0"
    return str(value)


def initial_values(enterprise_status: dict[str, Any] | None) -> dict[str, Any]:
    """以当前日报企业状态初始化表单值（继承式预填）。"""
    values: dict[str, Any] = default_form_values()
    if enterprise_status:
        for step_fields in _NUM_FIELDS.values():
            for name, _label in step_fields:
                current = _get_path(enterprise_status, name)
                if current is not None:
                    _set_path(values, name, current)
        for key in (
            "hazard_rectified",
            "hazard_temp_measures",
            "contractor_work",
            "contractor_trained",
            "major_hazard_safe",
            "responsibility_implemented",
            "dike_hot_work",
            "person_main",
            "person_tech",
            "person_ops",
        ):
            current = enterprise_status.get(key)
            if current is None or current == "":
                continue
            if isinstance(current, bool):
                # 库存布尔状态 → 表单选项值（下拉框才能回显当前选择）
                values[key] = "yes" if current else "no"
            else:
                values[key] = current
        # 非分步数字格：预填全厂聚合值（隐患条数 / 安全部填的人数）
        for key in ("hazard_count", *_SAFETY_ONLY_NUM_LABELS):
            current = enterprise_status.get(key)
            if current is not None and str(current).strip() != "":
                try:
                    values[key] = max(int(float(str(current).replace(",", ""))), 0)
                except ValueError:
                    continue
    return values


def default_form_values() -> dict[str, Any]:
    values: dict[str, Any] = {}
    for step_fields in _NUM_FIELDS.values():
        for name, _label in step_fields:
            _set_path(values, name, 0)
    values.update(
        {
            "hazard_count": 0,
            "on_duty_staff_count": 0,
            "contractor_staff_count": 0,
            "hazard_rectified": "unknown",
            "hazard_temp_measures": "unknown",
            "contractor_work": "no",
            "contractor_trained": "unknown",
            "major_hazard_safe": "unknown",
            "responsibility_implemented": "unknown",
            "dike_hot_work": "unknown",
            "person_main": "",
            "person_tech": "",
            "person_ops": "",
            "commitment_confirm": "",
        }
    )
    return values


def merge_step_form_value(
    values: dict[str, Any], step: int, form_value: dict[str, Any]
) -> dict[str, Any]:
    """把卡片表单提交值合并进表单状态（数字字段容错转换）。"""
    for name, _label in _NUM_FIELDS.get(step, []):
        raw = form_value.get(name)
        if raw is None:
            continue
        text = str(raw).strip().replace("，", "").replace(",", "")
        try:
            number = int(float(text)) if text else 0
        except ValueError:
            number = 0
        _set_path(values, name, max(number, 0))
    if step == 2:
        if form_value.get("dike_hot_work"):
            values["dike_hot_work"] = str(form_value["dike_hot_work"])
    if step == 3:
        for key in ("hazard_count", *_SAFETY_ONLY_NUM_LABELS):
            raw = form_value.get(key)
            if raw is None:
                continue
            text = str(raw).strip().replace("，", "").replace(",", "")
            try:
                values[key] = max(int(float(text or 0)), 0)
            except ValueError:
                pass
        for key in ("hazard_rectified", "hazard_temp_measures",
                    "contractor_work", "contractor_trained"):
            if form_value.get(key):
                values[key] = str(form_value[key])
    if step == 4:
        for key in ("major_hazard_safe", "responsibility_implemented"):
            if form_value.get(key):
                values[key] = str(form_value[key])
        for key in ("person_main", "person_tech", "person_ops"):
            if form_value.get(key) is not None:
                values[key] = str(form_value[key]).strip()
        if form_value.get("commitment_confirm"):
            values["commitment_confirm"] = str(form_value["commitment_confirm"])
    return values


def build_step_card(
    report_date: str,
    step: int,
    values: dict[str, Any],
    *,
    total: int = TOTAL_STEPS,
    module: str = MODULE_REPORT,
    ws_name: str = "",
    ws_reporter: str = "",
) -> dict[str, Any]:
    """构建分步表单卡；最后一步提交按钮带承诺确认校验。

    module=commitment_ws 时为车间填报卡（标题带车间名，value/name 携带
    车间名，提交落车间填报记录）。
    """
    if module == MODULE_WORKSHOP:
        owner = f" · 填报人：{ws_reporter}" if ws_reporter else ""
        title = f"企业状态填报 · {ws_name}{owner} · {STEP_TITLES[step]}"
    else:
        title = f"安全承诺填报 {report_date} · {STEP_TITLES[step]}"
    body: list[dict[str, Any]] = [
        _md(f"**进度**：第 {step}/{total} 步 · {STEP_TITLES[step]}"),
        _hr(),
    ]

    def _nav_value(act: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "act": act, "date": report_date, "step": step,
        }
        if module == MODULE_WORKSHOP:
            payload["ws"] = ws_name
        return payload

    def _labeled_select(
        name: str, label: str, current: Any, options: list[dict[str, str]],
        placeholder: str = "请选择",
    ) -> list[dict[str, Any]]:
        """标签行（含当前值）+ 下拉框（select 无 label/default_value）。"""
        known = {opt["value"]: opt["label"] for opt in options}
        current_label = known.get(str(current or ""), "")
        suffix = f"（当前：{current_label}）" if current_label else ""
        return [
            _md(f"**{label}**{suffix}"),
            _select(name, options, placeholder=placeholder),
        ]

    if step in _NUM_FIELDS:
        form_elements: list[dict[str, Any]] = []
        for name, label in _NUM_FIELDS[step]:
            if module == MODULE_WORKSHOP and name in WS_DERIVED_TOTAL_FIELDS:
                continue
            form_elements.append(
                _input(name, label, default=_num_display(_get_path(values, name)))
            )
            if name == "special_work.hot_work_level2":
                # 罐区防火堤内动火紧跟二级动火之后（与承诺公告「生产企业状态」同序）
                form_elements.extend(
                    _labeled_select(
                        "dike_hot_work", DIKE_HOT_WORK_LABEL,
                        values.get("dike_hot_work"), YES_NO_NA_OPTIONS,
                    )
                )
        submit = _btn(
            "保存并下一步",
            _nav_value("step_save"),
            module=module,
            type_="primary",
            form_submit=True,
        )
        # 表单内交互组件必须有非空 name（否则提交时报 200530）；
        # form_submit 回调不回传 value，动作编码进 name
        submit_with_name = dict(submit)
        submit_with_name["name"] = cm_submit_name(
            "step_save", report_date, step, module=module, ws_name=ws_name
        )
        body.append(
            {"tag": "form", "name": "commitment_form",
             "elements": [*form_elements, submit_with_name]}
        )
        body.append(_hr())
        # 卡片 2.0 不支持 tag:"action" 容器，按钮直接放 body 顶层（同作业票卡）
        if step > 1:
            body.append(
                _btn("上一步", _nav_value("form_prev"), module=module)
            )
        body.append(
            _btn("取消", _nav_value("form_cancel"), module=module, type_="danger")
        )
        return _card(title, body)

    def _safety_only_inputs(name: str) -> list[dict[str, Any]]:
        """仅安全部汇总卡显示的全厂数字格（车间填不出）。"""
        if module != MODULE_REPORT:
            return []
        return [
            _input(name, _SAFETY_ONLY_NUM_LABELS[name],
                   default=_num_display(values.get(name)))
        ]

    if step == 3:
        form_elements = [
            _input("hazard_count", "一般安全生产隐患条数",
                   default=_num_display(values.get("hazard_count"))),
            *_safety_only_inputs("on_duty_staff_count"),
            *_labeled_select("hazard_rectified", "隐患是否整改",
                             values.get("hazard_rectified"), YES_NO_OPTIONS),
            *_labeled_select("hazard_temp_measures",
                             "未整改隐患是否制定临时安全措施",
                             values.get("hazard_temp_measures"), YES_NO_OPTIONS),
            *_labeled_select("contractor_work", "是否有承包商作业",
                             values.get("contractor_work"), YES_NO_OPTIONS),
            *_safety_only_inputs("contractor_staff_count"),
            *_labeled_select("contractor_trained",
                             "承包商是否已培训及落实现场安全措施",
                             values.get("contractor_trained"),
                             YES_NO_NA_OPTIONS),
        ]
    else:  # step == 4
        form_elements = [
            *_labeled_select("major_hazard_safe",
                             "储区、仓库等重大危险源是否处于安全状态",
                             values.get("major_hazard_safe"), YES_NO_OPTIONS),
            *_labeled_select("responsibility_implemented",
                             "重大危险源安全包保责任制是否落实",
                             values.get("responsibility_implemented"),
                             YES_NO_NA_OPTIONS),
            _hr(),
            _md("**⚠️ 承诺确认**：我确认以上信息真实准确，当日装置、罐区、"
                "仓库处于安全运行状态，安全风险得到有效管控。"),
            _select("commitment_confirm",
                    [{"label": "是", "value": "yes"},
                     {"label": "否", "value": "no"}],
                    placeholder="承诺确认（必须选“是”才能提交）"),
        ]
    if step < TOTAL_STEPS:
        # 第③步：保存进状态后回第④步卡；仅最后一步（含承诺确认）做最终提交
        submit = _btn(
            "保存并下一步",
            _nav_value("step_save"),
            module=module,
            type_="primary",
            form_submit=True,
        )
        submit_name_act = "step_save"
    else:
        submit = _btn(
            "提交安全承诺填报",
            _nav_value("submit"),
            module=module,
            type_="primary",
            form_submit=True,
        )
        submit_name_act = "submit"
    submit_with_name = dict(submit)
    submit_with_name["name"] = cm_submit_name(
        submit_name_act, report_date, step, module=module, ws_name=ws_name
    )
    body.append(
        {"tag": "form", "name": "commitment_form",
         "elements": [*form_elements, submit_with_name]}
    )
    body.append(_hr())
    # 卡片 2.0 不支持 tag:"action" 容器，按钮直接放 body 顶层（同作业票卡）
    body.append(
        _btn("上一步", _nav_value("form_prev"), module=module)
    )
    body.append(
        _btn("取消", _nav_value("form_cancel"), module=module, type_="danger")
    )
    return _card(title, body, template="blue")


def build_reminder_card(
    report_date: str,
    status_text: str,
    detail_url: str,
    *,
    module: str = MODULE_REPORT,
    ws_name: str = "",
    ws_reporter: str = "",
    kind: str = "reminder",
) -> dict[str, Any]:
    """每日填报提醒卡（定时推送入口）；kind=cancel 用于取消后的回显。"""
    if module == MODULE_WORKSHOP:
        start_payload: dict[str, Any] = {
            "act": "start_form", "date": report_date, "ws": ws_name,
        }
        body = [
            _md(f"**日期**：{report_date}"),
            _md(status_text),
            _hr(),
            # 卡片 2.0 不支持 tag:"action" 容器，按钮直接放 body 顶层
            _btn("开始填报", start_payload, module=module, type_="primary"),
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "网页端查看"},
                "type": "default",
                "url": detail_url,
            },
        ]
        prefix = "催办" if kind == "remind" else "填报提醒"
        return _card(f"{prefix} · {ws_name} · {report_date}", body, template="orange")
    body = [
        _md(f"**日期**：{report_date}"),
        _md(status_text),
        _hr(),
        # 卡片 2.0 不支持 tag:"action" 容器，按钮直接放 body 顶层
        _btn(
            "开始填报",
            {"act": "start_form", "date": report_date},
            type_="primary",
        ),
        {
            "tag": "button",
            "text": {"tag": "plain_text", "content": "网页端查看"},
            "type": "default",
            "url": detail_url,
        },
    ]
    return _card(f"安全承诺填报提醒 · {report_date}", body, template="orange")


def build_receipt_card(
    report_date: str, status: str, publisher_hint: str,
    *, ws_name: str = "", next_ws: str = "", restart: bool = False,
) -> dict[str, Any]:
    """填报完成回执卡；restart=True 时附「重新填报」入口（全厂汇总填报用）。"""
    title = (
        f"企业状态填报回执 · {ws_name} · {report_date}"
        if ws_name
        else f"安全承诺填报回执 · {report_date}"
    )
    body = [
        _md(f"**日期**：{report_date}"),
        _md(f"**填报状态**：{status}"),
        _md(publisher_hint),
        _md("如需修改可在网页端编辑；感谢您的填报。"),
    ]
    if restart:
        body.append(
            _btn(
                "重新填报",
                {"act": "start_form", "date": report_date},
                type_="primary",
            )
        )
    if next_ws:
        body.append(
            _btn(
                f"继续填报 {next_ws}",
                {"act": "start_form", "date": report_date, "ws": next_ws},
                module=MODULE_WORKSHOP,
                type_="primary",
            )
        )
    return _card(title, body, template="green")


# 正文模板占位：承诺人（主要负责人）：____ / 承诺日期：2026-11-09
# （占位字符不含换行，避免替换后吞掉行分隔）
_COMMITMENT_SIGNER_PLACEHOLDER_RE = re.compile(
    r"(承诺人（主要负责人）[:：][ \t]*)[＿_＊*．.、]*"
)
_COMMITMENT_DATE_PLACEHOLDER_RE = re.compile(
    r"(承诺日期[:：][ \t]*)\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}日?"
)


def _person_label(person: dict[str, str] | None, fallback: str = "") -> str:
    """包保责任人公示文案：``姓名(电话)``；无电话只出姓名，无姓名出兜底。"""
    name = str((person or {}).get("name") or "").strip() or fallback.strip()
    phone = str((person or {}).get("phone") or "").strip()
    if not name:
        return "—"
    return f"{name}({phone})" if phone else name


def render_commitment_text(
    text: str | None,
    publisher_name: str | None,
    report_date: Any,
    *,
    persons: dict[str, dict[str, str]] | None = None,
    status: dict[str, Any] | None = None,
) -> str | None:
    """渲染承诺正文：把模板占位替换为当前真值（仅展示层，存储不动）。

    - 旧占位：承诺人（主要负责人）____ / 旧承诺日期 → 当前承诺人姓名与
      当天日期；
    - 公告模板占位：``{main_person}``/``{tech_person}``/``{ops_person}``
      （包保三责任人「姓名(电话)」）、``{on_duty_count}``/
      ``{contractor_count}``（安全部填报的在岗职工 / 作业承包商人员数）。

    无占位时原样返回。
    """
    if not text:
        return text
    result = text
    name = str(publisher_name or "").strip()
    if name:
        result = _COMMITMENT_SIGNER_PLACEHOLDER_RE.sub(
            rf"\g<1>{name}", result
        )
    date_text = str(report_date or "").strip()
    if date_text:
        result = _COMMITMENT_DATE_PLACEHOLDER_RE.sub(
            rf"\g<1>{date_text}", result
        )
    resolved = persons or {}
    enterprise = status or {}

    def _count(key: str) -> str:
        try:
            return str(max(int(float(str(enterprise.get(key) or 0))), 0))
        except ValueError:
            return "0"

    for token, value in (
        ("{main_person}", _person_label(resolved.get("main"), name)),
        ("{tech_person}", _person_label(resolved.get("tech"))),
        ("{ops_person}", _person_label(resolved.get("ops"))),
        ("{on_duty_count}", _count("on_duty_staff_count")),
        ("{contractor_count}", _count("contractor_staff_count")),
    ):
        result = result.replace(token, value)
    return result


def build_announcement_effective_card(
    report_date: str,
    commitment_text: str,
    signed_count: int,
    total: int,
) -> dict[str, Any]:
    """公告生效卡：主要负责人签完（公告生效）后推送给公告接收人。

    ``signed_count/total`` 为签署进度（只有主要负责人签名，通常 1/1）。
    内容只放承诺正文（与网页「企业安全承诺」卡一致），不放企业状态
    统计与 AI 研判。
    """
    body = [
        _md(f"**承诺日期**：{report_date}"),
        _hr(),
    ]
    if commitment_text.strip():
        body.append(_md(commitment_text.strip()))
        body.append(_hr())
    body.append(_md(f"✅ 签署进度 {signed_count}/{total} · 公告已生效"))
    body.append(_md("当日企业安全承诺公告已由主要负责人完成签署，正式生效。"))
    return _card(
        f"企业安全承诺公告（已生效） · {report_date}", body, template="green"
    )


def announcement_status_lines(status: dict[str, Any]) -> list[str]:
    """承诺公告「生产企业状态」20 项（与网页/PDF 同序同措辞），一行三项。"""
    sw = status.get("special_work") or {}

    def _count(key: str) -> str:
        return f"{max(int(sw.get(key) or 0), 0)}处"

    def _unit(key: str) -> str:
        return f"{max(int(status.get(key) or 0), 0)}套"

    def _yes(flag: Any) -> str:
        return "是" if flag else "否"

    def _row(*items: str) -> str:
        return " · ".join(items)

    return [
        _row(
            f"生产装置总套数：{_unit('workshop_total')}",
            f"正在运行装置套数：{_unit('workshop_running')}",
            f"已停产装置套数：{_unit('workshop_stopped')}",
        ),
        _row(
            f"正在开车装置套数：{_unit('startup_count')}",
            f"正在停车装置套数：{_unit('shutdown_count')}",
            f"企业是否处于试生产期：{_yes(status.get('trial_production_count'))}",
        ),
        _row(
            f"特级动火作业：{_count('hot_work_special')}",
            f"一级动火作业：{_count('hot_work_level1')}",
            f"二级动火作业：{_count('hot_work_level2')}",
        ),
        f"{DIKE_HOT_WORK_LABEL}：{_yes(status.get('dike_hot_work'))}",
        _row(
            f"进入受限空间作业：{_count('confined_space')}",
            f"盲板抽堵作业：{_count('blind_plate')}",
            f"高处作业：{_count('height_work')}",
        ),
        _row(
            f"吊装作业：{_count('lifting')}",
            f"临时用电作业：{_count('temporary_electricity')}",
            f"动土作业：{_count('excavation')}",
        ),
        _row(
            f"断路作业：{_count('road_breaking')}",
            f"检维修作业：{_count('maintenance')}",
            f"是否有承包商作业：{_yes(status.get('contractor_work'))}",
        ),
    ]


def build_announcement_markdown(
    item: dict[str, Any], *, paragraph: str = ""
) -> str:
    """承诺公告 markdown（签署卡用）：生产企业状态 20 项 + 风险等级 + 企业承诺。

    与网页/PDF 的公告同序同措辞；``paragraph`` 为占位替换后的承诺正文
    （包保三责任人、在岗与承包商人数），缺省时不放企业承诺分区。
    """
    status = item.get("enterprise_status") or {}
    risk = item.get("risk_assessment") or {}
    lines = ["**生产企业状态**", *announcement_status_lines(status)]
    if risk.get("risk_level"):
        lines.append(f"**风险等级**：{risk['risk_level']}风险")
    if str(paragraph or "").strip():
        lines.append("**企业承诺**")
        lines.append(str(paragraph).strip())
    return "\n".join(lines)


def build_multi_ws_reminder_card(
    report_date: str,
    person_name: str,
    entries: list[dict[str, Any]],
    *,
    kind: str = "reminder",
) -> dict[str, Any]:
    """一人负责多车间时合并成一条消息：逐车间按钮，已填的置灰说明。"""
    body: list[dict[str, Any]] = [
        _md(f"**日期**：{report_date}\n**填报人**：{person_name or '—'}"),
        _hr(),
    ]
    for entry in entries:
        ws = str(entry.get("workshop") or "")
        filled = bool(entry.get("filled"))
        if filled:
            body.append(_md(f"✅ {ws} 已提交"))
        else:
            body.append(_md(f"⬜ {ws} 待填报"))
            body.append(
                _btn(
                    f"填报 {ws}",
                    {"act": "start_form", "date": report_date, "ws": ws},
                    module=MODULE_WORKSHOP,
                    type_="primary",
                )
            )
    return _card(
        f"{'催办' if kind == 'remind' else '企业状态填报'} · {report_date}",
        body,
        template="orange",
    )


def _ws_tri_label(value: Any) -> str:
    """车间填报状态值 → 展示文案（兼容 yes/no/na 字符串与 true/false 布尔）。"""
    text = str(value if value is not None else "").strip().lower()
    return {
        "yes": "是", "true": "是",
        "no": "否", "false": "否",
        "na": "不涉及",
    }.get(text, "未确认")


def build_workshop_fills_summary_card(
    report_date: str, rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """各车间填报内容汇总卡：逐车间展示当天提交的企业状态数据。"""
    body: list[dict[str, Any]] = [
        _md(f"**填报日期**：{report_date}"),
        _hr(),
    ]
    submitted = 0
    for row in rows:
        name = str(row.get("workshop_name") or "")
        fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
        if not fields:
            body.append(_md(f"⬜ **{name}** 未填报"))
            continue
        submitted += 1
        filler = str(row.get("filled_by_name") or "") or "—"
        sw = fields.get("special_work") or {}
        sw_counts = {
            key: max(int(sw.get(key) or 0), 0) for key, _ in SPECIAL_WORK_BREAKDOWN
        }
        sw_total = sum(sw_counts.values())
        sw_text = "、".join(
            f"{label} {sw_counts[key]}" for key, label in SPECIAL_WORK_BREAKDOWN
        )
        # 装置六态逐项列出（与公告/填报卡同措辞），安全部核对聚合值用
        body.append(
            _md(
                f"**{name}**（{filler}）："
                + "、".join(
                    f"{label} {_num_display(fields.get(key))}"
                    for key, label in _UNIT_STATE_FIELDS
                )
            )
        )
        body.append(
            _md(
                f"特殊作业 {sw_total} 处（{sw_text}）· 罐区防火堤内动火 "
                f"{_ws_tri_label(fields.get('dike_hot_work'))}"
            )
        )
        body.append(
            _md(
                f"隐患 {fields.get('hazard_count', 0)} 条（整改："
                f"{_ws_tri_label(fields.get('hazard_rectified'))}）· "
                f"承包商作业 {_ws_tri_label(fields.get('contractor_work'))} · "
                f"培训 {_ws_tri_label(fields.get('contractor_trained'))}"
            )
        )
        body.append(
            _md(
                f"重大危险源状态 {_ws_tri_label(fields.get('major_hazard_safe'))} · "
                f"包保责任制 {_ws_tri_label(fields.get('responsibility_implemented'))}"
            )
        )
        body.append(_hr())
    body.append(_md(f"**已提交车间**：{submitted} 个"))
    return _card(f"各车间填报内容汇总 · {report_date}", body, template="blue")


def build_signature_card(
    report_date: str,
    signer_name: str,
    summary_markdown: str,
    sign_url: str,
    reuse_available: bool,
) -> dict[str, Any]:
    """企业安全承诺签署卡（推送给主要负责人）。

    「✔ 用上次签名」为回调按钮（服务端复用最近签名落库并 PATCH 本卡）；
    无历史签名时不渲染该按钮。
    """
    body = [
        _md(f"**承诺日期**：{report_date}"),
        _md(summary_markdown),
        _hr(),
        _md(f"请以主要负责人名义完成当日手写签名（签署人：**{signer_name}**）。"),
        {
            "tag": "button",
            "text": {"tag": "plain_text", "content": "🖊 手写签名"},
            "type": "primary",
            "url": sign_url,
        },
    ]
    if reuse_available:
        body.append(
            _btn(
                "✔ 用上次签名",
                {
                    "act": "sign_reuse", "date": report_date,
                },
                module=MODULE_REPORT,
                type_="default",
            )
        )
    return _card(f"企业安全承诺签署 · {report_date}", body, template="purple")
