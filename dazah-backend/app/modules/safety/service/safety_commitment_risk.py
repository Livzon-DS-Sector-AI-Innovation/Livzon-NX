"""安全承诺日报 AI 风险研判（应急〔2018〕74号 承诺公告制度）。

仅基于当日车间填报聚合的企业状态（enterprise_status）调用平台统一
llm_client 生成辅助研判结果；不关联特殊作业报备、隐患台账、危化品
超储、事故等其他数据源。

边界：AI 输出仅作辅助展示（risk_assessment JSONB），不替代权限判断、
数据库约束与人工确认；识别失败返回 (None, 人话原因)，不影响日报主流程。
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import llm_client
from app.core.llm.exceptions import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.safety.models import SafetyCommitmentReport
from app.modules.safety.schemas.safety_commitment import RISK_LEVELS

logger = logging.getLogger(__name__)

_EXPECTED_KEYS = ["risk_level", "summary", "key_risks", "suggestions"]

# 输出条数上限：避免极端输出撑爆落库
_MAX_ITEMS_IN_LIST = 20

_PROMPT_TEMPLATE = """你是化工企业的安全管理助手。
请仅根据以下当日企业状态（各车间填报汇总的人工填报数据），按照
《危险化学品企业安全风险研判与承诺公告制度》（应急〔2018〕74号）的
要求，输出当日安全风险研判结果。不要引入其他系统或台账的数据，
也不要假设存在未提供的审批、报备或隐患记录。

报告日期：{report_date}

## 当日企业状态（车间填报汇总）
{enterprise_status}

## 输出要求
仅输出 JSON 对象，字段如下：
- risk_level：当日综合风险等级，只能是 {risk_levels} 之一
- summary：150 字以内的当日风险综合研判结论
- key_risks：主要风险点列表（每条一句话，最多 5 条；无则空数组）
- suggestions：管控建议列表（每条一句话，最多 5 条；无则空数组）
"""


def _build_prompt(
    enterprise_status: dict[str, Any], report_date: Any
) -> str:
    return _PROMPT_TEMPLATE.format(
        report_date=str(report_date),
        enterprise_status=json.dumps(enterprise_status, ensure_ascii=False),
        risk_levels="/".join(RISK_LEVELS),
    )


def _validate_assessment(raw: dict[str, Any]) -> dict[str, Any]:
    """校验并规整 AI 输出；不合法字段抛 ValueError。"""
    risk_level = str(raw.get("risk_level") or "").strip()
    if risk_level not in RISK_LEVELS:
        raise ValueError(f"AI 输出风险等级无效：{risk_level!r}")
    summary = str(raw.get("summary") or "").strip()
    if not summary:
        raise ValueError("AI 未输出研判结论")

    def _clean_list(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()][
            :_MAX_ITEMS_IN_LIST
        ]

    return {
        "risk_level": risk_level,
        "summary": summary,
        "key_risks": _clean_list(raw.get("key_risks")),
        "suggestions": _clean_list(raw.get("suggestions")),
    }


async def generate_risk_assessment(
    db: AsyncSession, report: SafetyCommitmentReport
) -> tuple[SafetyCommitmentReport | None, str | None]:
    """为日报生成 AI 风险研判，返回（已更新日报, 失败原因）。

    只以当日企业状态填报为依据；识别失败只返回原因，不影响日报主流程。
    """
    prompt = _build_prompt(
        report.enterprise_status or {}, report.report_date
    )
    try:
        raw = await llm_client.chat_json(
            [{"role": "user", "content": prompt}],
            expected_keys=_EXPECTED_KEYS,
        )
    except LLMConfigError:
        return None, "平台未配置 AI 模型，无法自动研判"
    except LLMRateLimitError:
        return None, "AI 模型限流，请稍后重试研判"
    except LLMOutputError:
        return None, "AI 研判结果格式无效，请重试"
    except LLMProviderError:
        return None, "AI 模型服务暂不可用，请稍后重试研判"
    except ValueError as exc:
        return None, str(exc)

    try:
        assessment = _validate_assessment(raw)
    except ValueError as exc:
        return None, str(exc)

    report.risk_assessment = {
        **assessment,
        "generated_at": datetime.now(UTC).isoformat(),
        "edited": False,
    }
    await db.flush()
    logger.info(
        "安全承诺日报 AI 研判完成: date=%s risk_level=%s",
        report.report_date,
        assessment["risk_level"],
    )
    return report, None
