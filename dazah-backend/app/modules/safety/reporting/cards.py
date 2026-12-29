from typing import Any
from uuid import UUID

from app.modules.safety.models import HazardDispatch

from .workflow import Workflow

MODULE = "hazard_reporting"
Element = dict[str, Any]


def plain(text: str) -> Element:
    return {"tag": "plain_text", "content": text}


def field(key: str, label: str, default: str = "", *, required: bool = True) -> Element:
    return {
        "tag": "input",
        "name": key,
        "label": plain(label),
        "placeholder": plain(label),
        "default_value": default,
        "required": required,
        "max_length": 1000,
    }


def select(key: str, label: str, options: list[str]) -> Element:
    return {
        "tag": "select_static",
        "name": key,
        "placeholder": plain(label),
        "required": True,
        "options": [{"text": plain(o), "value": o} for o in options],
    }


def callback(delivery: HazardDispatch, action: str) -> list[Element]:
    return [
        {
            "type": "callback",
            "value": {"module": MODULE, "action": action, "dispatch": str(delivery.id)},
        }
    ]


def task_form(w: Workflow, d: HazardDispatch) -> Element:
    fields: list[Element]
    if d.node == "start":
        fields = [
            select(
                "workshop", "隐患所在车间", [shop.name for shop in w.flow.workshops]
            ),
            field("place", "具体位置"),
            field("description", "隐患描述"),
            select("level", "隐患等级", ["一般", "重大"]),
        ]
    elif d.node == "01.06":
        reason_label = (
            "未通过原因（选择不符合要求时必填，将反馈给上报人）"
            if w.flow.notify_on_rejection
            else "核查备注（选填）"
        )
        fields = [
            select("decision", "核查结论", ["符合要求", "不符合要求"]),
            field("reason", reason_label, required=False),
        ]
    elif d.node == "02.06":
        fields = [
            {
                "tag": "multi_select_person",
                "name": "workers",
                "placeholder": plain("选择整改人员（可跨部门多选）"),
                "required": True,
            },
            {
                "tag": "date_picker",
                "name": "due",
                "placeholder": plain("预计整改日期（选填）"),
            },
        ]
    elif d.node == "04.09":
        fields = [
            select("decision", "复核结论", ["符合要求", "退回补充", "不符合要求"]),
            field("reason", "退回时必填缺少的材料或重做要求", required=False),
        ]
    elif d.node in ("05.16", "05.21"):
        fields = [field("amount", "核定金额（元，可为 0）")]
    else:
        old = next(
            (a for a in reversed(w.state.activity) if a.measures and d.node == "05.07"),
            None,
        )
        fields = [
            field("measures", "整改措施", old.measures if old else ""),
            field("control", "整改期间控制措施", old.control if old else ""),
        ]
    fields.append(
        {
            "tag": "button",
            "name": f"hazard_submit_{d.id.hex}",
            "type": "primary",
            "text": plain("确认提交"),
            "form_action_type": "submit",
            "behaviors": callback(d, "submit"),
            "confirm": {
                "title": plain("确认提交？"),
                "text": plain("请核对本次填写的内容。"),
            },
        }
    )
    return {"tag": "form", "name": "reporting", "elements": fields}


def photos(w: Workflow, d: HazardDispatch) -> dict[str, list[UUID]]:
    result: dict[str, list[UUID]] = {}
    if d.task and d.node != "start":
        result["现场照片"] = w.state.before
        if d.node in ("04.09", "05.07", "05.11"):
            result["整改照片"] = next(
                (a.photos for a in reversed(w.state.activity) if a.measures), []
            )
    return result


def build_card(w: Workflow, d: HazardDispatch, images: dict[UUID, str]) -> Element:
    s = w.state
    lines = [d.content] if d.content else []
    if d.node != "start":
        lines.extend(
            [
                f"{w.row.workshop} · {s.place} · {s.level}隐患",
                s.description,
                f"上报编号  {str(w.row.id)[:8]}",
            ]
        )
    if d.node in {"06.06", "06.12"}:
        lines.append(f"复核通过，核定奖励 {s.amount} 元。实际发放以付款记录为准。")
    if d.node in ("03.06", "05.07", "05.11", "04.09"):
        lines.append(f"第 {s.round_no} 轮整改  预计完成 {s.due or '未指定'}")
    if d.node in ("05.07", "05.11"):
        reason = next(
            a.remark
            for a in reversed(s.activity)
            if a.action in ("不符合要求", "退回补充")
        )
        lines.append(f"退回原因  {reason}")
    if d.node == "04.09":
        receipt = next(a for a in reversed(s.activity) if a.measures)
        lines.extend(
            [f"整改措施  {receipt.measures}", f"整改期间控制措施  {receipt.control}"]
        )
    if d.node in ("03.06", "05.07", "05.11", "start"):
        lines.append("现场照片选填。" if d.node == "start" else "本轮整改照片必填。")
        lines.append("请先引用回复这张卡片发送图片，收到回执后再提交。")
    elements: list[Element] = [{"tag": "div", "text": plain("\n".join(lines))}]
    for label, ids in photos(w, d).items():
        if ids:
            elements.append({"tag": "div", "text": plain(label)})
            elements.extend(
                {"tag": "img", "img_key": images[i], "alt": plain(label)} for i in ids
            )
    if d.task:
        elements.append(task_form(w, d))
        if d.node in ("03.06", "05.07", "05.11"):
            elements.append(
                {
                    "tag": "button",
                    "text": plain("查看进度"),
                    "behaviors": callback(d, "progress"),
                }
            )
    return {
        "schema": "2.0",
        "config": {"enable_forward": False, "update_multi": True},
        "header": {
            "template": "orange" if w.row.mode == "测试" else "blue",
            "title": plain(("【测试】" if w.row.mode == "测试" else "") + d.title),
        },
        "body": {"elements": elements},
    }
