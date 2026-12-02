"""Primary sync flow for regulatory tracker site registry ingestion."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.crawler.site_registry import (
    SITE_REGISTRY,
    create_site_adapter,
    get_site_registry_entry,
)
from app.modules.regulatory_tracker.crawler.types import (
    BaseRegulationCrawlerAdapter,
    CrawledRegulationRecord,
    EmptyRegulationCrawlerAdapter,
    SiteListingError,
)
from app.modules.regulatory_tracker.schemas.manual_sync import (
    TrackerSiteSyncOutcome,
    TrackerSyncOutcome,
)
from app.modules.regulatory_tracker.services import filter_service
from app.modules.regulatory_tracker.services.content_summary_service import (
    generate_short_summary,
)
from app.modules.regulatory_tracker.services.site_listing_coordination import (
    fetch_site_observation,
)
from app.modules.regulatory_tracker.services.site_target_service import (
    build_site_target_summary,
    ensure_default_site_targets,
    find_existing_site_target,
)

logger = logging.getLogger(__name__)

# 站点级并发与硬超时：一站卡死不再拖垮整轮抓取（用户确认：5 分钟保险上限）
SITE_SYNC_CONCURRENCY = 4
SITE_SYNC_TIMEOUT_SECONDS = 300

SITE_NAME_CN_MAP: dict[str, str] = {
    "U.S. Food and Drug Administration": "美国食品药品监督管理局",
    "European Medicines Agency": "欧洲药品管理局",
    "International Council for Harmonisation": "国际人用药品注册技术协调会",
    "European Directorate for the Quality of Medicines & HealthCare": (
        "欧洲药品质量管理局"
    ),
    "EUR-Lex": "欧盟法规数据库",
    "World Health Organization": "世界卫生组织",
}


def _empty_totals() -> dict[str, int]:
    return {
        "checked": 0,
        "accepted": 0,
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "rejected": 0,
    }


@dataclass(slots=True)
class _PreparedSite:
    code: str
    name: str
    totals: dict[str, int] = field(default_factory=_empty_totals)
    rejection_reasons: dict[str, int] = field(default_factory=dict)
    documents: list[dict[str, Any]] = field(default_factory=list)
    status: TrackerSiteSyncOutcome = "completed"
    error: str | None = None


class TrackerSyncService:
    """Run the registry-based ingestion flow for crawler adapters."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        recent_days: int | None = 2,
        reference_date: date | None = None,
    ) -> None:
        self.db = db
        self.recent_days = recent_days
        self.reference_date = reference_date

    async def run_all_sites(self) -> dict[str, Any]:
        """Prepare sites concurrently and write using the caller's transaction."""
        semaphore = asyncio.Semaphore(SITE_SYNC_CONCURRENCY)

        async def prepare_one(site_code: str) -> _PreparedSite:
            async with semaphore:
                return await self._prepare_site(site_code)

        async with asyncio.TaskGroup() as group:
            site_tasks = [
                group.create_task(prepare_one(site_code)) for site_code in SITE_REGISTRY
            ]

        # Only the parent coroutine writes. The lock starts after all remote
        # preparation and protects both bootstrap and deduplication.
        await repo.lock_ingestion(self.db)
        bootstrap = await ensure_default_site_targets(self.db)
        totals = _empty_totals()
        site_results = []
        changed_document_ids: list[str] = []
        for task in site_tasks:
            batch = task.result()
            source, channel = bootstrap.site_targets[batch.code]
            result = await self._write_site(batch, source.id, channel.id)
            site_results.append(result)
            for key in totals:
                totals[key] += result["totals"][key]
            changed_document_ids.extend(result["changed_document_ids"])

        outcomes = {site["status"] for site in site_results}
        status, error = self._summarize_outcomes(outcomes)
        return {
            "status": status,
            "error": error,
            "totals": totals,
            "sites": site_results,
            "changed_document_ids": changed_document_ids,
            "bootstrap": build_site_target_summary(bootstrap),
        }

    @staticmethod
    def _summarize_outcomes(
        outcomes: set[TrackerSiteSyncOutcome],
    ) -> tuple[TrackerSyncOutcome, str | None]:
        if "partial" in outcomes or {"completed", "failed"} <= outcomes:
            return "partial", None
        if "completed" in outcomes:
            return "completed", None
        if "failed" in outcomes:
            return "failed", "所有已接入的法规站点均未能完成同步"
        return "failed", "没有已接入的法规站点"

    async def run_site(
        self,
        site_code: str,
        *,
        source_id: UUID,
        channel_id: UUID,
        adapter: BaseRegulationCrawlerAdapter | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Prepare and persist one site for the operator backfill scripts."""
        batch = await self._prepare_site(
            site_code, target_ids=(source_id, channel_id), adapter=adapter,
            timeout_seconds=timeout_seconds,
        )
        if batch.documents:
            await repo.lock_ingestion(self.db)
        return await self._write_site(batch, source_id, channel_id)

    async def _prepare_site(
        self, site_code: str, *, target_ids: tuple[UUID, UUID] | None = None,
        adapter: BaseRegulationCrawlerAdapter | None = None,
        timeout_seconds: int | None = None,
    ) -> _PreparedSite:
        site_name = get_site_registry_entry(site_code).site_name
        batch = _PreparedSite(site_code, site_name)
        site_timeout = (
            SITE_SYNC_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        )
        try:
            async with asyncio.timeout(site_timeout):
                if adapter is None:
                    adapter = create_site_adapter(site_code)
                if isinstance(adapter, EmptyRegulationCrawlerAdapter):
                    return _PreparedSite(site_code, site_name, status="skipped")
                observation = await fetch_site_observation(
                    site_code, adapter, timeout_seconds=site_timeout,
                )
                if observation.partial_failure:
                    batch.status = "partial"
                    batch.error = observation.partial_failure.partial_message
                    logger.warning(
                        "Regulatory site %s listing incomplete: %s",
                        site_code, observation.partial_failure,
                    )
                accepted_records = []
                for record in observation.records:
                    batch.totals["checked"] += 1
                    accepted, reason = filter_service.filter_record(
                        record,
                        recent_days=self.recent_days,
                        reference_date=self.reference_date,
                    )
                    if not accepted:
                        batch.totals["rejected"] += 1
                        batch.rejection_reasons[reason] = (
                            batch.rejection_reasons.get(reason, 0) + 1
                        )
                        continue
                    accepted_records.append(record)
                    batch.documents.append(self._build_document_payload(
                        record=record,
                        site_code=site_code,
                        site_name=site_name,
                        filter_reason=reason,
                        observed_at=observation.observed_at,
                    ))
                    batch.totals["accepted"] += 1
                reusable = await self._summary_reuse(batch, target_ids)
                for index, (record, payload) in enumerate(zip(
                    accepted_records, batch.documents, strict=True,
                )):
                    summary_text = None
                    raw_data = payload["raw_data"]
                    if index not in reusable:
                        summary_text = await generate_short_summary(
                            title=record.title,
                            raw_data=dict(raw_data),
                            existing_summary=record.summary,
                        )
                    # Use only this observation for the fallback. If a saved
                    # match changes before the write, no old summary is copied.
                    payload["summary_text"] = summary_text or self._derive_summary_text(
                        record, raw_data, site_name,
                    )
        except TimeoutError:
            logger.warning("同步站点抓取超时: %s", site_code)
            return _PreparedSite(
                site_code, site_name, status="failed",
                error=f"站点抓取超时（{site_timeout}s）",
            )
        except SiteListingError as exc:
            return _PreparedSite(site_code, site_name, status="failed", error=str(exc))
        except Exception as exc:
            logger.error("抓取站点失败: %s (%s)", site_code, type(exc).__name__)
            return _PreparedSite(
                site_code, site_name, status="failed", error="站点抓取失败",
            )
        return batch

    async def _summary_reuse(
        self, batch: _PreparedSite, target_ids: tuple[UUID, UUID] | None,
    ) -> set[int]:
        bind = self.db.bind
        if not batch.documents or bind is None:
            return set()
        if isinstance(bind, AsyncConnection):
            bind = bind.engine
        try:
            # Each site reads through a separate, short-lived session and
            # releases its connection before requesting a generated summary.
            async with AsyncSession(bind) as lookup:
                if target_ids is None:
                    source, channel = await find_existing_site_target(
                        lookup, batch.code,
                    )
                    if source is not None and channel is not None:
                        target_ids = (source.id, channel.id)
                matches = await repo.list_crawl_document_matches(
                    lookup, batch.documents, target_ids=target_ids,
                )
                return {
                    index for index, document in matches.items()
                    if repo.can_skip_crawl_summary(document, batch.documents[index])
                }
        except SQLAlchemyError as exc:
            logger.warning(
                "法规站点 %s 摘要预查失败: %s", batch.code, type(exc).__name__,
            )
            return set()

    async def _write_site(
        self, batch: _PreparedSite, source_id: UUID, channel_id: UUID,
    ) -> dict[str, Any]:
        totals = batch.totals.copy()
        changed_document_ids: list[str] = []
        status = batch.status
        error = batch.error
        rejection_reasons = batch.rejection_reasons
        if batch.documents:
            try:
                async with self.db.begin_nested():
                    async with asyncio.timeout(SITE_SYNC_TIMEOUT_SECONDS):
                        for payload in batch.documents:
                            result = await repo.upsert_document_by_unique_fields(
                                self.db,
                                {
                                    **payload,
                                    "source_id": source_id,
                                    "channel_id": channel_id,
                                },
                            )
                            totals[result.action] += 1
                            if result.action in {"inserted", "updated"}:
                                changed_document_ids.append(str(result.document.id))
            except Exception as exc:
                logger.error("法规站点 %s 入库失败: %s", batch.code, type(exc).__name__)
                totals = _empty_totals()
                rejection_reasons = {}
                changed_document_ids.clear()
                status = "failed"
                error = (
                    "站点入库超时" if isinstance(exc, TimeoutError) else "站点入库失败"
                )
        return {
            "site_code": batch.code,
            "site_name": batch.name,
            "status": status,
            "totals": totals,
            "rejection_reasons": rejection_reasons,
            "changed_document_ids": changed_document_ids,
            "error": error,
        }

    def _build_document_payload(
        self,
        *,
        record: CrawledRegulationRecord,
        site_code: str,
        site_name: str,
        filter_reason: str,
        observed_at: datetime,
    ) -> dict[str, Any]:
        capture_date = self.reference_date or observed_at.date()
        raw_data = self._to_json_compatible(record.raw_data or {})
        version_text = self._derive_version_text(record, raw_data)
        effective_date = self._derive_effective_date(record, raw_data)
        payload = {
            "document_id": record.document_id
            or self._build_fallback_document_id(record),
            "title": record.title,
            "publish_date": record.publish_date,
            "status_text": self._pick_text(raw_data, "status_text", "status"),
            "classification": self._pick_text(raw_data, "classification"),
            "source_site_code": site_code,
            "source_site_name": site_name,
            "source_url": record.original_url,
            "version_text": version_text,
            "effective_date": effective_date,
            "capture_date": capture_date,
            "filter_status": "accepted",
            "filter_reason": filter_reason,
            "original_url": record.original_url,
            "is_new": True,
            "first_found_at": observed_at,
            "last_checked_at": observed_at,
            "raw_data": raw_data,
        }
        return payload

    @staticmethod
    def _build_fallback_document_id(record: CrawledRegulationRecord) -> str:
        identity = "|".join(
            [
                record.source_site,
                record.title,
                record.publish_date.isoformat() if record.publish_date else "",
                record.original_url,
            ]
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    @staticmethod
    def _pick_text(raw_data: Mapping[str, Any], *keys: str) -> str | None:
        for key in keys:
            value = raw_data.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    @staticmethod
    def _contains_cjk(text: str | None) -> bool:
        if not text:
            return False
        return bool(re.search(r"[\u4e00-\u9fff]", text))

    @classmethod
    def _localize_site_name(cls, site_name: str) -> str:
        return SITE_NAME_CN_MAP.get(site_name, site_name)

    @classmethod
    def _localize_classification(cls, classification: str | None) -> str | None:
        if not classification:
            return None

        normalized = classification.strip()
        replacements = (
            ("Scientific guideline", "技术指导原则"),
            ("ICH guideline news", "ICH 指导原则动态"),
            ("Generic Drugs", "仿制药"),
            ("Human", "人用药"),
            ("Veterinary", "兽药"),
            ("quality", "质量"),
            ("Quality", "质量"),
            ("guideline", "指导原则"),
            ("Guideline", "指导原则"),
            ("guidance", "指导文件"),
            ("Guidance", "指导文件"),
            ("good manufacturing practice", "药品生产质量管理规范"),
            ("Good Manufacturing Practice", "药品生产质量管理规范"),
            ("good distribution practice", "药品经营质量管理规范"),
            ("Good Distribution Practice", "药品经营质量管理规范"),
            ("regulatory", "法规"),
            ("Regulatory", "法规"),
        )
        for source, target in replacements:
            normalized = normalized.replace(source, target)

        normalized = re.sub(r"\s*;\s*", "、", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip(" 、")
        return normalized or None

    @staticmethod
    def _to_json_compatible(value: Any) -> Any:
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        if isinstance(value, Mapping):
            return {
                str(key): TrackerSyncService._to_json_compatible(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [TrackerSyncService._to_json_compatible(item) for item in value]
        if isinstance(value, tuple):
            return [TrackerSyncService._to_json_compatible(item) for item in value]
        if isinstance(value, set):
            return [
                TrackerSyncService._to_json_compatible(item)
                for item in sorted(value, key=str)
            ]
        return value

    @staticmethod
    def _build_text_blob(
        record: CrawledRegulationRecord, raw_data: Mapping[str, Any]
    ) -> str:
        parts: list[str] = []
        if record.title:
            parts.append(record.title)
        if record.summary:
            parts.append(record.summary)

        for key in (
            "detail_excerpt",
            "detail_content",
            "content_text",
            "body_text",
            "contentSummary",
            "summary",
            "detail_title",
            "list_text",
        ):
            value = raw_data.get(key)
            if isinstance(value, str) and value:
                parts.append(value)
            elif isinstance(value, list):
                parts.extend(item for item in value if isinstance(item, str) and item)

        normalized_record = raw_data.get("normalized_record")
        if isinstance(normalized_record, Mapping):
            nested_raw = normalized_record.get("raw_data")
            if isinstance(nested_raw, Mapping):
                for value in nested_raw.values():
                    if isinstance(value, str) and value:
                        parts.append(value)

        return "\n".join(parts)

    @classmethod
    def _derive_version_text(
        cls,
        record: CrawledRegulationRecord,
        raw_data: Mapping[str, Any],
    ) -> str | None:
        if record.version:
            return record.version

        text = cls._build_text_blob(record, raw_data)
        patterns = (
            r"(药监[\u4e00-\u9fa5A-Za-z]*〔\d{4}〕\d+号)",
            r"(公告[（(]\d{4}年?第\d+号[）)])",
            r"(〔\d{4}〕\d+号)",
            r"(（[^）]*(?:年版|修订版|试行|征求意见稿)[^）]*）)",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(1)
        return None

    @classmethod
    def _derive_effective_date(
        cls,
        record: CrawledRegulationRecord,
        raw_data: Mapping[str, Any],
    ) -> date | None:
        if record.effective_date is not None:
            return record.effective_date

        text = cls._build_text_blob(record, raw_data)
        patterns = (
            r"(?:生效日期|施行日期)[:：]?\s*(\d{4}[年/-]\d{1,2}[月/-]\d{1,2}日?)",
            r"自\s*(\d{4}[年/-]\d{1,2}[月/-]\d{1,2}日?)\s*起?(?:施行|执行|实施)",
        )
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                parsed = cls._parse_date_like_text(match.group(1))
                if parsed is not None:
                    return parsed

        if "自发布之日起" in text and record.publish_date is not None:
            return record.publish_date
        return None

    @classmethod
    def _derive_summary_text(
        cls,
        record: CrawledRegulationRecord,
        raw_data: Mapping[str, Any],
        site_name: str,
    ) -> str | None:
        if record.summary and cls._contains_cjk(record.summary):
            return record.summary

        excerpt = raw_data.get("detail_excerpt")
        if isinstance(excerpt, str) and excerpt:
            summary = cls._summarize_excerpt(excerpt, record.title)
            if summary and cls._contains_cjk(summary):
                return summary

        detail_content = raw_data.get("detail_content")
        if isinstance(detail_content, str) and detail_content:
            summary = cls._summarize_excerpt(detail_content, record.title)
            if summary and cls._contains_cjk(summary):
                return summary

        detail_paragraphs = raw_data.get("detail_paragraphs")
        if isinstance(detail_paragraphs, list):
            paragraph_text = "；".join(
                item.strip()
                for item in detail_paragraphs
                if isinstance(item, str) and item.strip()
            )
            if paragraph_text:
                summary = cls._summarize_excerpt(paragraph_text, record.title)
                if summary and cls._contains_cjk(summary):
                    return summary

        classification = cls._localize_classification(
            cls._pick_text(raw_data, "classification")
        )
        localized_site_name = cls._localize_site_name(site_name)
        publish_part = (
            f"，发布日期为{record.publish_date.isoformat()}"
            if record.publish_date
            else ""
        )
        classification_part = (
            f"{classification}相关" if classification else "法规/指导原则"
        )
        return (
            f"{localized_site_name}发布的{classification_part}文件《{record.title}》"
            f"{publish_part}，系统已完成抓取整理。"
        )

    @staticmethod
    def _summarize_excerpt(excerpt: str, title: str) -> str | None:
        text = re.sub(r"\s+", " ", excerpt).strip()
        if not text:
            return None

        if title and title in text:
            text = text[text.index(title) + len(title) :].strip()

        text = re.sub(
            r"^.*?发布时间[:：]\s*\d{4}[-年/]\d{1,2}[-月/]\d{1,2}日?", "", text
        )
        text = re.sub(r"^各[\u4e00-\u9fa5、，,]{2,80}[:：]?", "", text).strip(
            " ：:;，,"
        )
        text = re.sub(r"^为贯彻落实[^，。；]*[，,]", "", text).strip()
        text = re.sub(r"^现(?:将|印发|发布)", "", text).strip(" ，。；")
        if not text:
            return None

        sentences = re.split(r"[。；!！?？]", text)
        normalized = [
            sentence.strip(" ，,;；")
            for sentence in sentences
            if sentence.strip(" ，,;；")
        ]
        if not normalized:
            return None

        return "；".join(normalized[:2])[:100]

    @staticmethod
    def _parse_date_like_text(value: str | None) -> date | None:
        if not value:
            return None
        match = re.search(r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?", value)
        if not match:
            return None
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
