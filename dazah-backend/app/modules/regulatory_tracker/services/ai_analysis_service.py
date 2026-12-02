"""AI 分析服务 - 使用 LLM 分析法规文档。"""

import asyncio
import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
    llm_client,
)
from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.models.regulatory_document import RegulatoryDocument
from app.modules.regulatory_tracker.services.model_request_coordination import (
    coordinate_model_request,
)

logger = logging.getLogger(__name__)


def _build_analysis_source_text(document: RegulatoryDocument) -> str:
    raw_data = document.raw_data or {}

    candidates: list[str] = [
        document.summary_text or "",
        raw_data.get("contentSummary", "") or "",
        raw_data.get("summary", "") or "",
        raw_data.get("detail_excerpt", "") or "",
        raw_data.get("detail_content", "") or "",
    ]

    detail_paragraphs = raw_data.get("detail_paragraphs")
    if isinstance(detail_paragraphs, list):
        candidates.extend(
            item for item in detail_paragraphs if isinstance(item, str) and item.strip()
        )

    merged = " ".join(
        part.strip() for part in candidates if isinstance(part, str) and part.strip()
    )
    return merged[:1200] if merged else ""


def build_analysis_prompt(document: RegulatoryDocument) -> list[dict[str, Any]]:
    """构建文档分析 prompt。"""
    title = document.title or ""
    classification = document.classification or "未知"
    status_text = document.status_text or "未知"
    content_summary = _build_analysis_source_text(document)

    prompt = f"""你是一个制药法规分析专家。请分析以下法规文档并提供结构化分析结果。

## 文档信息
- 标题: {title}
- 分类: {classification}
- 状态: {status_text}
- 内容摘要: {content_summary[:500] if content_summary else "无"}

## 分析任务
请提供以下分析：

1. **摘要 (summary)**: 用 2-3 句话概括该法规的核心内容和目的
2. **关键要点 (key_points)**: 提取 3-5 个关键要点，每个要点一句话
3. **相关性评分 (relevance_score)**: 评估该法规对制药企业的重要性，评分 0-1
   - 1.0: 强制性法规，直接影响生产运营
   - 0.7-0.9: 重要指导原则，强烈建议遵循
   - 0.4-0.6: 参考性文件，有一定价值
   - 0.1-0.3: 一般性通知，影响较小
   - 0.0: 无关或重复文件

## 输出格式
请以 JSON 格式返回：
{{
  "summary": "法规摘要",
  "key_points": ["要点1", "要点2", "要点3"],
  "relevance_score": 0.85
}}

无论原文是中文还是英文，`summary` 和 `key_points` 都必须使用中文输出。
请只返回 JSON，不要其他内容。"""

    return [
        {
            "role": "system",
            "content": "你是专业的制药法规分析师，擅长分析药品监管文件。",
        },
        {"role": "user", "content": prompt},
    ]


class _DocumentAnalysis(BaseModel):
    summary: Annotated[str, StringConstraints(
        strict=True, strip_whitespace=True, min_length=1, max_length=4000,
    )]
    key_points: list[Annotated[str, StringConstraints(
        strict=True, strip_whitespace=True, min_length=1, max_length=1000,
    )]] = Field(min_length=1, max_length=20, strict=True)
    relevance_score: float = Field(ge=0, le=1, strict=True)


@dataclass(slots=True, frozen=True)
class AnalysisInput:
    document_id: uuid.UUID
    content_version: repo.DocumentContentVersion
    analysis_state: tuple[str | None, datetime | None]
    messages: list[dict[str, Any]]


def capture_analysis_input(document: RegulatoryDocument) -> AnalysisInput:
    return AnalysisInput(
        document_id=document.id,
        content_version=repo.document_content_version(document),
        analysis_state=(document.ai_analysis_status, document.ai_analyzed_at),
        messages=build_analysis_prompt(document),
    )


async def _request_analysis(candidate: AnalysisInput) -> dict[str, Any]:
    update_data: dict[str, Any] = {"ai_analysis_status": "failed"}
    failure: str | None = None
    try:
        raw = await llm_client.chat_json(
            candidate.messages,
            expected_keys=["summary", "key_points", "relevance_score"],
        )
        result = _DocumentAnalysis.model_validate(raw)
    except LLMConfigError:
        failure = "missing configuration"
    except LLMRateLimitError:
        failure = "rate limit"
    except (LLMOutputError, ValidationError):
        failure = "invalid output"
    except TimeoutError:
        failure = "timeout"
    except LLMProviderError as exc:
        failure = "timeout" if exc.status_code == 504 else "provider failure"
    else:
        update_data = {
            "ai_analysis_status": "completed",
            "ai_summary": result.summary,
            "ai_key_points": result.key_points,
            "ai_relevance_score": result.relevance_score,
        }

    if failure:
        logger.warning(
            "Regulatory analysis for %s failed: %s", candidate.document_id, failure,
        )
    return update_data


async def _read_analysis_state(
    db: AsyncSession, candidate: AnalysisInput,
) -> tuple[str | None, datetime | None] | None:
    document = await repo.get_document_by_id(
        db, candidate.document_id, populate_existing=True,
    )
    if (
        document is None
        or repo.document_content_version(document) != candidate.content_version
    ):
        return None
    return document.ai_analysis_status, document.ai_analyzed_at


async def _run_analysis_and_persist(
    db: AsyncSession, candidate: AnalysisInput,
) -> Literal["analyzed", "failed", "skipped"]:
    try:
        current_state = await _read_analysis_state(db, candidate)
        await db.commit()
        if current_state != candidate.analysis_state:
            return "skipped"

        update_data = await _request_analysis(candidate)
        update_data["ai_analyzed_at"] = datetime.now(UTC)
        updated = await repo.update_document(
            db,
            candidate.document_id,
            update_data,
            content_version=candidate.content_version,
            analysis_state=candidate.analysis_state,
        )
        await db.commit()
    except (Exception, asyncio.CancelledError):
        await db.rollback()
        raise

    if updated is None:
        logger.info("Skipped outdated analysis for %s", candidate.document_id)
        return "skipped"
    return "analyzed" if update_data["ai_analysis_status"] == "completed" else "failed"


async def _analyze(
    db: AsyncSession,
    candidate: AnalysisInput,
    *,
    accept_shared_completion: bool = False,
) -> Literal["analyzed", "failed", "skipped"]:
    status, analyzed_at = candidate.analysis_state
    request = json.dumps({
        "document": str(candidate.document_id),
        "version": asdict(candidate.content_version),
        "status": status,
        "analyzed_at": analyzed_at.astimezone(UTC).isoformat() if analyzed_at else None,
        "messages": candidate.messages,
    }, sort_keys=True)
    shared = await coordinate_model_request(
        "analysis", request.encode("utf-8"),
        lambda: _run_analysis_and_persist(db, candidate),
    )
    if shared.executed:
        if shared.value == "analyzed":
            return "analyzed"
        if shared.value == "failed":
            return "failed"

    if accept_shared_completion and shared.value in {"analyzed", "skipped"}:
        current_state = await _read_analysis_state(db, candidate)
        await db.commit()
        if (
            current_state is not None and current_state != candidate.analysis_state
            and current_state[0] == "completed"
        ):
            return "analyzed"
    return "skipped"


async def analyze_document_snapshot(db: AsyncSession, candidate: AnalysisInput) -> bool:
    """Persist a manual analysis only while its inputs still match the document."""
    await db.commit()
    return await _analyze(db, candidate, accept_shared_completion=True) == "analyzed"


async def _analyze_documents(
    db: AsyncSession, documents: Sequence[RegulatoryDocument], *,
    skip_completed: bool = False,
) -> dict[str, int]:
    stats = {"analyzed": 0, "failed": 0, "skipped": 0}
    candidates: list[AnalysisInput] = []
    for document in documents:
        if (
            skip_completed and document.ai_analysis_status == "completed"
            and (document.ai_summary or "").strip()
        ):
            stats["skipped"] += 1
            continue
        candidates.append(capture_analysis_input(document))

    # End the read transaction before any model request. Only terminal
    # results are persisted, so cancellation leaves the document retryable.
    await db.commit()
    for candidate in candidates:
        stats[await _analyze(db, candidate)] += 1
    logger.info("法规文档批量分析完成: %s", stats)
    return stats


async def analyze_new_documents(
    db: AsyncSession,
    channel_id: str | None = None,
    limit: int = 10,
) -> dict[str, int]:
    """Analyze unseen documents and recover pending rows left by the old writer."""
    stmt = select(RegulatoryDocument).where(
        ~RegulatoryDocument.is_deleted,
        or_(
            RegulatoryDocument.ai_analysis_status.is_(None),
            RegulatoryDocument.ai_analysis_status == "pending",
        ),
    )
    if channel_id:
        stmt = stmt.where(RegulatoryDocument.channel_id == channel_id)

    stmt = stmt.order_by(RegulatoryDocument.first_found_at.desc()).limit(limit)
    return await _analyze_documents(db, (await db.scalars(stmt)).all())


async def analyze_documents_by_ids(
    db: AsyncSession,
    document_ids: list[uuid.UUID],
) -> dict[str, int]:
    """Analyze specified documents while preserving completed analysis."""
    if not document_ids:
        return {"analyzed": 0, "failed": 0, "skipped": 0}

    stmt = (
        select(RegulatoryDocument)
        .where(RegulatoryDocument.id.in_(document_ids), ~RegulatoryDocument.is_deleted)
        .order_by(RegulatoryDocument.first_found_at.desc())
    )
    documents = (await db.scalars(stmt)).all()
    return await _analyze_documents(db, documents, skip_completed=True)
