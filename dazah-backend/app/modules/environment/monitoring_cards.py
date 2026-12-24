"""监测异常飞书卡片。正文固定写出时间、数值、标准和近期水平。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.modules.environment.monitoring_analysis import RuleHit
from app.modules.environment.monitoring_factors import FACTORS, flag_label
from app.modules.environment.monitoring_standards import DISCHARGE_LIMITS

MODULE = "environment_monitoring"
INVESTIGATION_LIMIT = 1000
SHANGHAI = ZoneInfo("Asia/Shanghai")


def notification_markdown(hit: RuleHit) -> str:
    factor = FACTORS.get(hit.factor_code)
    unit = factor.unit if factor is not None else ""
    unit_text = f" {unit}" if unit and unit != "无量纲" else ""
    lines = [
        f"时间：{_when(hit.at)}",
        f"站点：{hit.station_name}",
        f"项目：{hit.factor_name}（{hit.factor_code}）",
    ]
    if hit.value is not None:
        lines.append(f"当前值：{_fmt(hit.value)}{unit_text}")
    if hit.flag:
        lines.append(f"数据标记：{flag_label(hit.flag) or hit.flag}")
    lines.append(f"判定：{hit.rule_text}")
    if hit.baseline is not None:
        lines.append(f"近期水平：{_fmt(hit.baseline)}{unit_text}")
    limit = DISCHARGE_LIMITS.get(hit.factor_code)
    if limit is None:
        lines.append("标准：未设定")
    else:
        detail = f"（{limit.detail}）" if limit.detail else ""
        lines.append(f"标准：{limit.text}{unit_text}{detail}")
    return "\n".join(lines)


def investigation_card(
    notification_id: str,
    markdown: str,
    *,
    submitted: str = "",
    submitter: str = "",
    title: str = "监测异常调查",
    module: str = MODULE,
    action_prefix: str = "env_investigate",
) -> dict[str, Any]:
    elements: list[dict[str, Any]] = [{"tag": "markdown", "content": markdown}]
    if submitted:
        who = f"{_plain_markdown(submitter)}：" if submitter else ""
        elements.extend(
            [
                {"tag": "hr"},
                {
                    "tag": "markdown",
                    "content": (
                        f"**已提交调查说明**\n{who}{_plain_markdown(submitted)}"
                    ),
                },
            ]
        )
        template = "green"
    else:
        elements.append(
            {
                "tag": "form",
                "name": "investigation_form",
                "elements": [
                    {
                        "tag": "input",
                        "name": "investigation",
                        "required": True,
                        "label": _plain("调查说明"),
                        "label_position": "top",
                        "placeholder": _plain("填写现场核查结果"),
                        "max_length": INVESTIGATION_LIMIT,
                        "width": "fill",
                        "input_type": "multiline_text",
                        "rows": 6,
                        "auto_resize": True,
                        "max_rows": 10,
                    },
                    {
                        "tag": "button",
                        "type": "primary",
                        "name": f"{action_prefix}|{notification_id}",
                        "text": _plain("提交调查说明"),
                        "form_action_type": "submit",
                        "value": {
                            "module": module,
                            "act": "investigate",
                            "id": notification_id,
                        },
                    },
                ],
            }
        )
        template = "orange"
    return {
        "config": {"wide_screen_mode": True, "update_multi": True},
        "header": {
            "template": template,
            "title": _plain(title),
        },
        "elements": elements,
    }


def _plain(text: str) -> dict[str, str]:
    return {"tag": "plain_text", "content": text}


def _plain_markdown(text: str) -> str:
    escaped = text.replace("\\", "\\\\")
    for char in ("`", "*", "_", "~", "[", "]", "(", ")", "#", ">"):
        escaped = escaped.replace(char, f"\\{char}")
    return escaped


def _when(at: datetime) -> str:
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return at.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")
