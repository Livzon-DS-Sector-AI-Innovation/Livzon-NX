"""Regulatory Tracker repository layer."""

import hashlib
import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import and_, func, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.modules.regulatory_tracker.models import (
    DataChannel,
    DataSource,
    RegulatoryDocument,
    RegulatoryTrackerNotificationDispatch,
    RegulatoryTrackerNotificationRecord,
    RegulatoryTrackerNotificationSetting,
    SyncJob,
    SyncJobPage,
)
from app.modules.regulatory_tracker.summary_text import has_summary_content


@dataclass(slots=True, frozen=True)
class DocumentUpsertResult:
    """Result of repository-level document upsert."""

    document: RegulatoryDocument
    action: str


@dataclass(slots=True, frozen=True)
class DocumentContentVersion:
    stored_hash: str | None
    source_document_id: str
    fingerprint: str


_CLEARED_ANALYSIS = {
    "ai_summary": None,
    "ai_key_points": None,
    "ai_relevance_score": None,
    "ai_analyzed_at": None,
    "ai_analysis_status": None,
}

_CONTENT_HASH_FIELDS = (
    "title", "publish_date", "status_text", "classification", "source_site_code",
    "source_site_name", "source_url", "version_text", "effective_date", "summary_text",
    "filter_status", "filter_reason", "original_url", "raw_data",
)

_SOURCE_VERSION_FIELDS = (
    "title", "publish_date", "status_text", "classification", "source_site_code",
    "source_url", "version_text", "effective_date", "original_url",
)
_DETAIL_FIELDS = (
    "detail_title", "detail_excerpt", "detail_content", "detail_paragraphs",
)
_LEGACY_CONTENT_HASH = r"^[a-f0-9]{64}$"


def _source_revision(data: dict[str, Any], *, include_details: bool = True) -> str:
    fields = {key: data.get(key) for key in _SOURCE_VERSION_FIELDS}
    raw_data = dict(data.get("raw_data") or {})
    raw_data.pop("list_page_url", None)
    if data.get("source_site_code") == "ema":
        # EMA redirects and general URLs change independently of the publication.
        fields.pop("source_url")
        fields.pop("original_url")
        raw_data.pop("general_url", None)
    if not include_details:
        for key in _DETAIL_FIELDS:
            raw_data.pop(key, None)
    fields["raw_data"] = raw_data
    return f"source-v1:{_hash_document_fields(fields)}"


async def lock_ingestion(db: AsyncSession) -> None:
    """Serialize source bootstrap and document deduplication across sync runs."""
    await db.execute(
        select(func.pg_advisory_xact_lock(
            func.hashtextextended("regulatory_tracker.ingestion", 0),
        ))
    )


async def list_recent_accepted_document_ids(
    db: AsyncSession,
    *,
    threshold: date,
) -> list[uuid.UUID]:
    """返回 *threshold* 起（含）已接受且未删除的文档 id，按 capture_date 倒序。

    供 10:00 定时推送任务使用：capture_date 在夜间抓取时会刷新为当天，
    因此新增与更新的文档都会落在窗口内。
    """
    result = await db.execute(
        select(RegulatoryDocument.id)
        .where(
            RegulatoryDocument.is_deleted == False,  # noqa: E712
            RegulatoryDocument.filter_status == "accepted",
            RegulatoryDocument.capture_date >= threshold,
        )
        .order_by(RegulatoryDocument.capture_date.desc())
    )
    return list(result.scalars().all())


# ============ DataSource ============


async def get_data_source_by_code(db: AsyncSession, code: str) -> DataSource | None:
    """根据编码获取数据源"""
    result = await db.execute(
        select(DataSource).where(
            DataSource.code == code,
            DataSource.is_deleted == False,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


async def get_data_source_by_id(
    db: AsyncSession, source_id: uuid.UUID
) -> DataSource | None:
    """根据ID获取数据源"""
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == source_id,
            DataSource.is_deleted == False,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


async def create_data_source(db: AsyncSession, data: dict[str, Any]) -> DataSource:
    """创建数据源。"""
    source = DataSource(**data)
    db.add(source)
    await db.flush()
    return source


# ============ DataChannel ============


async def get_channel_by_code(
    db: AsyncSession, source_id: uuid.UUID, code: str
) -> DataChannel | None:
    """根据编码获取栏目"""
    result = await db.execute(
        select(DataChannel).where(
            DataChannel.source_id == source_id,
            DataChannel.code == code,
            DataChannel.is_deleted == False,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


async def get_channel_by_id(
    db: AsyncSession, channel_id: uuid.UUID
) -> DataChannel | None:
    """根据ID获取栏目"""
    result = await db.execute(
        select(DataChannel).where(
            DataChannel.id == channel_id,
            DataChannel.is_deleted == False,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


async def create_data_channel(db: AsyncSession, data: dict[str, Any]) -> DataChannel:
    """创建栏目。"""
    channel = DataChannel(**data)
    db.add(channel)
    await db.flush()
    return channel


# ============ RegulatoryDocument ============


async def get_document_by_document_id(
    db: AsyncSession,
    source_id: uuid.UUID,
    channel_id: uuid.UUID,
    document_id: str,
) -> RegulatoryDocument | None:
    """根据 document_id 查询文档（去重键）"""
    result = await db.execute(
        select(RegulatoryDocument).where(
            RegulatoryDocument.source_id == source_id,
            RegulatoryDocument.channel_id == channel_id,
            RegulatoryDocument.document_id == document_id,
            RegulatoryDocument.is_deleted == False,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


async def list_documents_for_summary_backfill(
    db: AsyncSession,
    *,
    site_codes: Sequence[str],
    after: tuple[date | None, datetime, uuid.UUID] | None,
    limit: int,
) -> Sequence[RegulatoryDocument]:
    """Read the next page in publication order, with a unique tie-breaker."""
    doc = RegulatoryDocument
    query = select(doc).where(~doc.is_deleted, doc.source_site_code.in_(site_codes))
    if after is not None:
        publish_date, created_at, document_id = after
        older = tuple_(doc.created_at, doc.id) < (created_at, document_id)
        same_date = and_(doc.publish_date == publish_date, older)
        if publish_date is None:
            query = query.where(same_date)
        else:
            query = query.where(or_(
                doc.publish_date < publish_date, same_date, doc.publish_date.is_(None),
            ))

    query = query.order_by(
        doc.publish_date.desc().nullslast(), doc.created_at.desc(), doc.id.desc(),
    ).limit(limit)
    return (await db.scalars(query)).all()


async def create_document(db: AsyncSession, data: dict[str, Any]) -> RegulatoryDocument:
    """创建新文档"""
    doc = RegulatoryDocument(**data)
    db.add(doc)
    await db.flush()
    return doc


async def update_document(
    db: AsyncSession,
    doc_id: uuid.UUID,
    data: dict[str, Any],
    *,
    content_version: DocumentContentVersion | None = None,
    analysis_state: tuple[str | None, datetime | None] | None = None,
    reset_analysis: bool = False,
) -> RegulatoryDocument | None:
    """Apply version-dependent writes against the current row under a row lock."""
    query = select(RegulatoryDocument).where(RegulatoryDocument.id == doc_id)
    if content_version is not None or analysis_state is not None:
        query = (
            query.where(~RegulatoryDocument.is_deleted)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    result = await db.execute(query)
    doc = result.scalar_one_or_none()
    if not doc:
        return None
    if content_version is not None and document_content_version(doc) != content_version:
        return None
    if analysis_state is not None and (
        doc.ai_analysis_status, doc.ai_analyzed_at,
    ) != analysis_state:
        return None
    if reset_analysis:
        data = {**data, **_CLEARED_ANALYSIS}
    for key, value in data.items():
        if hasattr(doc, key):
            setattr(doc, key, value)
    await db.flush()
    return await get_document_by_id(db, doc_id)


async def count_documents(
    db: AsyncSession, source_id: uuid.UUID, channel_id: uuid.UUID
) -> int:
    """统计文档数量"""
    result = await db.execute(
        select(func.count(RegulatoryDocument.id)).where(
            RegulatoryDocument.source_id == source_id,
            RegulatoryDocument.channel_id == channel_id,
            RegulatoryDocument.is_deleted == False,  # noqa: E712
        )
    )
    return result.scalar() or 0


async def get_document_by_unique_fields(
    db: AsyncSession,
    *,
    source_site_code: str | None,
    title: str,
    publish_date: date | None,
    source_url: str | None,
) -> RegulatoryDocument | None:
    """根据业务唯一键查询文档。"""
    _, _, _, source_url = _document_business_key(
        source_site_code, title, publish_date, source_url,
    )
    query = select(RegulatoryDocument).where(
        RegulatoryDocument.source_site_code == source_site_code,
        RegulatoryDocument.title == title,
        RegulatoryDocument.publish_date == publish_date,
        RegulatoryDocument.is_deleted == False,  # noqa: E712
    )

    # EMA 列表里的 document URL 存在短期变化，不能再把 URL 作为唯一键的一部分，
    # 否则相同标题和发布日期会被重复写入多条记录。
    if source_site_code != "ema":
        query = query.where(RegulatoryDocument.source_url == source_url)

    result = await db.execute(
        query.order_by(
            RegulatoryDocument.capture_date.desc().nullslast(),
            RegulatoryDocument.created_at.desc(),
            RegulatoryDocument.id.desc(),
        ).limit(1).execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def get_document_by_source_channel_document_id(
    db: AsyncSession,
    *,
    source_id: uuid.UUID | None,
    channel_id: uuid.UUID | None,
    document_id: str | None,
) -> RegulatoryDocument | None:
    """按数据库唯一键 (source_id, channel_id, document_id) 查询文档。

    upsert 的业务键 miss 时兜底使用：EMA 等更新型报告发布/更新日期会变，
    业务键（含 publish_date）查不到既有记录，但唯一键字段稳定，可避免
    重复插入触发 uq_reg_docs_src_ch_doc 约束冲突。

    注意：**不按 is_deleted 过滤**——软删除行仍占用唯一约束，
    必须返回它以便 upsert 复活，否则插入仍会撞约束。
    """
    if source_id is None or channel_id is None or not document_id:
        return None
    result = await db.execute(
        select(RegulatoryDocument).where(
            RegulatoryDocument.source_id == source_id,
            RegulatoryDocument.channel_id == channel_id,
            RegulatoryDocument.document_id == document_id,
        ).execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


_BusinessKey = tuple[str | None, str, date | None, str | None]


def _document_business_key(
    site_code: str | None,
    title: str,
    publish_date: date | None,
    source_url: str | None,
) -> _BusinessKey:
    return site_code, title, publish_date, None if site_code == "ema" else source_url


async def list_crawl_document_matches(
    db: AsyncSession,
    documents: Sequence[dict[str, Any]],
    *,
    target_ids: tuple[uuid.UUID, uuid.UUID] | None,
) -> dict[int, RegulatoryDocument]:
    """Batch the summary lookup, matching business identity before the database key."""
    if not documents:
        return {}
    business_keys = [
        _document_business_key(
            doc["source_site_code"], doc["title"], doc["publish_date"],
            doc["source_url"],
        )
        for doc in documents
    ]
    candidates = and_(
        RegulatoryDocument.source_site_code == documents[0]["source_site_code"],
        RegulatoryDocument.title.in_({key[1] for key in business_keys}),
        ~RegulatoryDocument.is_deleted,
    )
    if target_ids is not None:
        source_id, channel_id = target_ids
        document_ids = {doc["document_id"] for doc in documents}
        candidates = or_(candidates, and_(
            RegulatoryDocument.source_id == source_id,
            RegulatoryDocument.channel_id == channel_id,
            RegulatoryDocument.document_id.in_(document_ids),
        ))

    rows = await db.scalars(select(RegulatoryDocument).where(candidates).order_by(
        RegulatoryDocument.capture_date.desc().nullslast(),
        RegulatoryDocument.created_at.desc(),
        RegulatoryDocument.id.desc(),
    ))
    business: dict[_BusinessKey, RegulatoryDocument] = {}
    stable: dict[str, RegulatoryDocument] = {}
    for row in rows:
        if not row.is_deleted:
            key = _document_business_key(
                row.source_site_code, row.title, row.publish_date, row.source_url,
            )
            business.setdefault(key, row)
        if (row.source_id, row.channel_id) == target_ids:
            stable[row.document_id] = row

    matches: dict[int, RegulatoryDocument] = {}
    for index, key in enumerate(business_keys):
        match = business.get(key) or stable.get(documents[index]["document_id"])
        if match is not None:
            matches[index] = match
    return matches


def _stale_observation(existing: RegulatoryDocument, data: dict[str, Any]) -> bool:
    observed_at = data.get("last_checked_at")
    return (
        observed_at is not None
        and existing.last_checked_at is not None
        and observed_at <= existing.last_checked_at
    )


def _crawl_changes(
    existing: RegulatoryDocument, data: dict[str, Any],
) -> tuple[dict[str, Any], str | None]:
    previous = document_content_fields(existing)
    changes = {
        key: data[key]
        for key in ("document_id", "capture_date", *_CONTENT_HASH_FIELDS)
        if key in data and getattr(existing, key) != data[key]
    }
    current = {**previous, **changes}
    if "raw_data" in changes and _source_revision(
        previous, include_details=False,
    ) == _source_revision(current, include_details=False):
        # A sparse refresh of the same listing can retain previously read details.
        previous_raw = previous["raw_data"] or {}
        raw_data = dict(current["raw_data"] or {})
        for key in _DETAIL_FIELDS:
            if not raw_data.get(key) and (value := previous_raw.get(key)):
                raw_data[key] = value
        current["raw_data"] = raw_data
        if raw_data == previous_raw:
            changes.pop("raw_data")
        else:
            changes["raw_data"] = raw_data
    version = _source_revision(current)
    return changes, version if version != _source_revision(previous) else None


def can_skip_crawl_summary(existing: RegulatoryDocument, data: dict[str, Any]) -> bool:
    if _stale_observation(existing, data):
        return True
    if not has_summary_content(existing.summary_text):
        return False
    _, new_version = _crawl_changes(existing, data)
    return new_version is None


async def upsert_document_by_unique_fields(
    db: AsyncSession,
    data: dict[str, Any],
) -> DocumentUpsertResult:
    """按业务唯一键执行文档 upsert。"""
    existing = await get_document_by_unique_fields(
        db,
        source_site_code=data.get("source_site_code"),
        title=data.get("title", ""),
        publish_date=data.get("publish_date"),
        source_url=data.get("source_url"),
    )

    # 业务键 miss 时按数据库唯一键兜底找回（EMA 更新型报告 publish_date 会变，
    # 但 source/channel/document_id 稳定），避免重复插入触发唯一约束冲突
    if existing is None:
        existing = await get_document_by_source_channel_document_id(
            db,
            source_id=data.get("source_id"),
            channel_id=data.get("channel_id"),
            document_id=data.get("document_id"),
        )

    if existing is None:
        document = await create_document(
            db,
            {
                **data,
                "content_hash": _source_revision(data),
            },
        )
        return DocumentUpsertResult(document=document, action="inserted")

    if _stale_observation(existing, data):
        return DocumentUpsertResult(document=existing, action="unchanged")

    changes, version = _crawl_changes(existing, data)
    if version is not None:
        changes["content_hash"] = version
    elif not has_summary_content(changes.get("summary_text")) or has_summary_content(
        existing.summary_text,
    ):
        # Equivalent snapshots can only fill a missing or placeholder summary.
        if existing.summary_text:
            changes.pop("summary_text", None)

    content_changed = version is not None or "summary_text" in changes
    if content_changed:
        changes.update(_CLEARED_ANALYSIS)

    if existing.is_new:
        changes["is_new"] = False
    if existing.is_deleted:
        # 兜底查回的是软删行（仍然占用唯一约束），复活并保留本次内容
        changes["is_deleted"] = False
    if (observed_at := data.get("last_checked_at")) is not None:
        changes["last_checked_at"] = observed_at

    if changes:
        updated_doc = await update_document(db, existing.id, changes)
        if updated_doc is None:
            raise RuntimeError(f"文档更新失败: {existing.id}")
        return DocumentUpsertResult(
            document=updated_doc,
            action="updated" if content_changed else "unchanged",
        )

    return DocumentUpsertResult(document=existing, action="unchanged")


def document_content_fields(document: RegulatoryDocument) -> dict[str, Any]:
    return {field: getattr(document, field) for field in _CONTENT_HASH_FIELDS}


def document_content_version(document: RegulatoryDocument) -> DocumentContentVersion:
    """Include stored input fields so legacy rows with a null hash can be compared."""
    return DocumentContentVersion(
        stored_hash=document.content_hash,
        source_document_id=document.document_id,
        fingerprint=build_document_content_hash(document_content_fields(document)),
    )


def build_document_content_hash(data: dict[str, Any]) -> str:
    """为文档内容生成稳定哈希。"""
    fields = {field: data.get(field) for field in _CONTENT_HASH_FIELDS}
    return _hash_document_fields(fields)


def _hash_document_fields(data: dict[str, Any]) -> str:
    serialized = json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
        default=_serialize_hash_value,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _serialize_hash_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


# ============ SyncJob ============


async def create_sync_job(db: AsyncSession, data: dict[str, Any]) -> SyncJob:
    """创建同步任务"""
    job = SyncJob(**data)
    db.add(job)
    await db.flush()
    return job


async def get_sync_job_by_id(db: AsyncSession, job_id: uuid.UUID) -> SyncJob | None:
    """根据ID获取同步任务"""
    result = await db.execute(select(SyncJob).where(SyncJob.id == job_id))
    return result.scalar_one_or_none()


async def update_sync_job(
    db: AsyncSession, job_id: uuid.UUID, data: dict[str, Any]
) -> SyncJob | None:
    """更新同步任务"""
    job = await get_sync_job_by_id(db, job_id)
    if not job:
        return None
    for key, value in data.items():
        if hasattr(job, key):
            setattr(job, key, value)
    await db.flush()
    return await get_sync_job_by_id(db, job_id)


# ============ SyncJobPage ============


async def create_sync_job_page(db: AsyncSession, data: dict[str, Any]) -> SyncJobPage:
    """创建同步任务分页记录"""
    page = SyncJobPage(**data)
    db.add(page)
    await db.flush()
    return page


async def update_sync_job_page(
    db: AsyncSession, page_id: uuid.UUID, data: dict[str, Any]
) -> SyncJobPage | None:
    """更新同步任务分页记录"""
    result = await db.execute(select(SyncJobPage).where(SyncJobPage.id == page_id))
    page = result.scalar_one_or_none()
    if not page:
        return None
    for key, value in data.items():
        if hasattr(page, key):
            setattr(page, key, value)
    await db.flush()
    result = await db.execute(select(SyncJobPage).where(SyncJobPage.id == page_id))
    return result.scalar_one_or_none()


# ============ API 查询方法 ============


async def get_summary_stats(db: AsyncSession) -> dict[str, Any]:
    """获取统计摘要数据"""
    from datetime import date

    # 总文档数
    total_result = await db.execute(
        select(func.count(RegulatoryDocument.id)).where(
            RegulatoryDocument.is_deleted == False  # noqa: E712
        )
    )
    total_count = total_result.scalar() or 0

    # 今日新增数
    today = date.today()
    today_start = datetime.combine(today, datetime.min.time())
    today_new_result = await db.execute(
        select(func.count(RegulatoryDocument.id)).where(
            RegulatoryDocument.is_deleted == False,  # noqa: E712
            RegulatoryDocument.first_found_at >= today_start,
        )
    )
    today_new_count = today_new_result.scalar() or 0

    # 未读新增数
    unread_result = await db.execute(
        select(func.count(RegulatoryDocument.id)).where(
            RegulatoryDocument.is_deleted == False,  # noqa: E712
            RegulatoryDocument.is_new == True,  # noqa: E712
        )
    )
    unread_new_count = unread_result.scalar() or 0

    # 最近同步任务
    last_sync_result = await db.execute(
        select(SyncJob)
        .where(SyncJob.finished_at.isnot(None))
        .order_by(SyncJob.finished_at.desc())
        .limit(1)
    )
    last_sync = last_sync_result.scalar_one_or_none()

    return {
        "totalCount": total_count,
        "todayNewCount": today_new_count,
        "unreadNewCount": unread_new_count,
        "lastSyncTime": last_sync.finished_at.isoformat()
        if last_sync and last_sync.finished_at
        else None,
        "lastSyncStatus": last_sync.status if last_sync else None,
    }


async def get_documents_with_filters(
    db: AsyncSession,
    keyword: str | None = None,
    source_site: str | None = None,
    publish_date_from: date | None = None,
    publish_date_to: date | None = None,
    capture_date_from: date | None = None,
    capture_date_to: date | None = None,
    status_text: str | None = None,
    classification: str | None = None,
    is_new: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[RegulatoryDocument], int]:
    """带筛选条件的文档列表查询"""
    query = select(RegulatoryDocument).where(
        RegulatoryDocument.is_deleted == False  # noqa: E712
    )
    count_query = select(func.count(RegulatoryDocument.id)).where(
        RegulatoryDocument.is_deleted == False  # noqa: E712
    )

    # 应用筛选条件
    if keyword:
        keyword_filter = (
            RegulatoryDocument.title.ilike(f"%{keyword}%")
            | RegulatoryDocument.version_text.ilike(f"%{keyword}%")
            | RegulatoryDocument.summary_text.ilike(f"%{keyword}%")
        )
        query = query.where(keyword_filter)
        count_query = count_query.where(keyword_filter)

    if source_site:
        site_filter = RegulatoryDocument.source_site_name == source_site
        query = query.where(site_filter)
        count_query = count_query.where(site_filter)

    if publish_date_from:
        date_filter = RegulatoryDocument.publish_date >= publish_date_from
        query = query.where(date_filter)
        count_query = count_query.where(date_filter)

    if publish_date_to:
        date_filter = RegulatoryDocument.publish_date <= publish_date_to
        query = query.where(date_filter)
        count_query = count_query.where(date_filter)

    if capture_date_from:
        capture_filter = RegulatoryDocument.capture_date >= capture_date_from
        query = query.where(capture_filter)
        count_query = count_query.where(capture_filter)

    if capture_date_to:
        capture_filter = RegulatoryDocument.capture_date <= capture_date_to
        query = query.where(capture_filter)
        count_query = count_query.where(capture_filter)

    if status_text:
        status_filter = RegulatoryDocument.status_text == status_text
        query = query.where(status_filter)
        count_query = count_query.where(status_filter)

    if classification:
        class_filter = RegulatoryDocument.classification.ilike(f"%{classification}%")
        query = query.where(class_filter)
        count_query = count_query.where(class_filter)

    if is_new is not None:
        new_filter = RegulatoryDocument.is_new == is_new
        query = query.where(new_filter)
        count_query = count_query.where(new_filter)

    # 获取总数
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # 分页
    offset = (page - 1) * page_size
    query = (
        query.order_by(
            RegulatoryDocument.publish_date.desc().nullslast(),
            RegulatoryDocument.capture_date.desc().nullslast(),
            RegulatoryDocument.created_at.desc(),
        )
        .offset(offset)
        .limit(page_size)
    )

    result = await db.execute(query)
    documents = list(result.scalars().all())

    return documents, total


async def get_document_by_id(
    db: AsyncSession, doc_id: uuid.UUID, *, populate_existing: bool = False,
) -> RegulatoryDocument | None:
    """根据 ID 获取文档"""
    result = await db.execute(
        select(RegulatoryDocument).where(
            RegulatoryDocument.id == doc_id,
            RegulatoryDocument.is_deleted == False,  # noqa: E712
        ).execution_options(populate_existing=populate_existing)
    )
    return result.scalar_one_or_none()


async def list_documents_by_ids(
    db: AsyncSession,
    document_ids: list[uuid.UUID],
) -> list[RegulatoryDocument]:
    """按 ID 列表查询法规文档。"""
    if not document_ids:
        return []

    result = await db.execute(
        select(RegulatoryDocument).where(
            RegulatoryDocument.id.in_(document_ids),
            RegulatoryDocument.is_deleted == False,  # noqa: E712
        )
    )
    documents = list(result.scalars().all())
    documents_by_id = {document.id: document for document in documents}
    return [
        documents_by_id[doc_id] for doc_id in document_ids if doc_id in documents_by_id
    ]


async def get_notification_setting(
    db: AsyncSession, *, for_update: bool = False,
) -> RegulatoryTrackerNotificationSetting | None:
    """获取法规跟踪推送配置。"""
    query = (
        select(RegulatoryTrackerNotificationSetting)
        .where(RegulatoryTrackerNotificationSetting.is_deleted == False)  # noqa: E712
        .order_by(RegulatoryTrackerNotificationSetting.updated_at.desc())
        .limit(1)
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def save_notification_setting(
    db: AsyncSession,
    *,
    setting: RegulatoryTrackerNotificationSetting | None,
    is_enabled: bool,
    recent_days: int,
    recipient_open_id: str | None,
    recipient_name: str | None,
    recipient_department: str | None,
    schedule_time: str = "10:00",
    header_template: str | None = None,
    footer_template: str | None = None,
) -> RegulatoryTrackerNotificationSetting:
    """创建或更新法规跟踪推送配置。"""
    if setting is None:
        setting = RegulatoryTrackerNotificationSetting(
            is_enabled=is_enabled,
            recent_days=recent_days,
            recipient_open_id=recipient_open_id,
            recipient_name=recipient_name,
            recipient_department=recipient_department,
            schedule_time=schedule_time,
            header_template=header_template,
            footer_template=footer_template,
        )
        db.add(setting)
        await db.flush()
        return setting

    setting.is_enabled = is_enabled
    setting.recent_days = recent_days
    setting.recipient_open_id = recipient_open_id
    setting.recipient_name = recipient_name
    setting.recipient_department = recipient_department
    setting.schedule_time = schedule_time
    setting.header_template = header_template
    setting.footer_template = footer_template
    await db.flush()
    return setting


async def list_notification_versions(
    db: AsyncSession,
    *,
    recipient_open_id: str,
    versions: list[tuple[uuid.UUID, str]],
    confirmed_only: bool,
) -> set[tuple[uuid.UUID, str]]:
    if not versions:
        return set()

    record = RegulatoryTrackerNotificationRecord
    query = select(record.document_id, record.content_hash).where(
        record.recipient_open_id == recipient_open_id,
        tuple_(record.document_id, record.content_hash).in_(versions),
        record.released_at.is_(None),
    )
    if confirmed_only:
        query = query.where(record.notified_at.is_not(None))
    result = await db.execute(query)
    return {(document_id, content_hash) for document_id, content_hash in result}


async def list_notification_covered_document_ids(
    db: AsyncSession,
    *,
    recipient_open_id: str,
    documents: Sequence[RegulatoryDocument],
    confirmed_only: bool,
) -> set[uuid.UUID]:
    """Resolve active receipt coverage using the current key or verified legacy data."""
    exact = await list_notification_versions(
        db,
        recipient_open_id=recipient_open_id,
        versions=[(document.id, document.content_hash or "") for document in documents],
        confirmed_only=confirmed_only,
    )
    covered = {document_id for document_id, _ in exact}
    legacy = {
        document.id: document_content_fields(document)
        for document in documents
        if document.id not in covered
        and re.fullmatch(_LEGACY_CONTENT_HASH, document.content_hash or "")
    }
    if not legacy:
        return covered

    record = RegulatoryTrackerNotificationRecord
    query = select(record.document_id, record.content_hash, record.summary_text).where(
        record.recipient_open_id == recipient_open_id,
        record.document_id.in_(legacy),
        record.content_hash.op("~")(_LEGACY_CONTENT_HASH),
        record.released_at.is_(None),
    )
    if confirmed_only:
        query = query.where(record.notified_at.is_not(None))

    # The card may show a truncated or AI summary. It proves equivalence
    # only when its stored text reproduces the complete historical digest.
    for document_id, content_hash, summary in await db.execute(query):
        if document_id in covered:
            continue
        data = {**legacy[document_id], "summary_text": summary}
        if build_document_content_hash(data) == content_hash:
            covered.add(document_id)
    return covered


async def list_pending_notification_dispatch_ids(db: AsyncSession) -> list[uuid.UUID]:
    dispatch = RegulatoryTrackerNotificationDispatch
    result = await db.scalars(
        select(dispatch.id)
        .where(
            dispatch.message_id.is_(None),
            dispatch.review_reason.is_(None),
            dispatch.is_deleted.is_(False),
        )
        .order_by(dispatch.created_at, dispatch.id)
    )
    return list(result.all())


async def get_notification_dispatch_for_update(
    db: AsyncSession, dispatch_id: uuid.UUID,
) -> RegulatoryTrackerNotificationDispatch | None:
    dispatch = RegulatoryTrackerNotificationDispatch
    result = await db.execute(
        select(dispatch)
        .where(dispatch.id == dispatch_id, dispatch.is_deleted.is_(False))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def mark_notification_records_sent(
    db: AsyncSession, dispatch_id: uuid.UUID, confirmed_at: datetime,
) -> int:
    record = RegulatoryTrackerNotificationRecord
    result = await db.execute(
        update(record)
        .where(
            record.dispatch_id == dispatch_id, record.notified_at.is_(None),
            record.released_at.is_(None),
        )
        .values(notified_at=confirmed_at)
        .returning(record.id),
    )
    return len(result.scalars().all())


async def release_notification_records(
    db: AsyncSession, dispatch_id: uuid.UUID, released_at: datetime,
) -> int:
    record = RegulatoryTrackerNotificationRecord
    result = await db.execute(
        update(record)
        .where(
            record.dispatch_id == dispatch_id, record.notified_at.is_(None),
            record.released_at.is_(None),
        )
        .values(released_at=released_at)
        .returning(record.id),
    )
    return len(result.scalars().all())


async def list_notification_dispatch_reviews(
    db: AsyncSession, *, cutoff: datetime, reviewed: bool, page: int, page_size: int,
) -> tuple[list[tuple[RegulatoryTrackerNotificationDispatch, str | None, int]], int]:
    dispatch = RegulatoryTrackerNotificationDispatch
    record = RegulatoryTrackerNotificationRecord
    filters: list[ColumnElement[bool]] = [
        dispatch.is_deleted.is_(False), dispatch.review_reason.is_not(None),
    ]
    if reviewed:
        filters.append(dispatch.reviewed_at.is_not(None))
        order_time = dispatch.reviewed_at
    else:
        filters.extend((dispatch.reviewed_at.is_(None), dispatch.created_at <= cutoff))
        order_time = dispatch.created_at
    total = await db.scalar(select(func.count()).select_from(dispatch).where(*filters))
    result = await db.execute(
        select(dispatch, func.min(record.recipient_name), func.count(record.id))
        .outerjoin(record, record.dispatch_id == dispatch.id)
        .where(*filters)
        .group_by(dispatch.id)
        .order_by(order_time.desc(), dispatch.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size),
    )
    return [(item, recipient, count) for item, recipient, count in result], total or 0


async def create_notification_records(
    db: AsyncSession,
    records: list[RegulatoryTrackerNotificationRecord],
) -> None:
    """批量创建法规推送记录。"""
    if not records:
        return

    db.add_all(records)
    await db.flush()


async def get_sync_jobs_list(
    db: AsyncSession,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[SyncJob], int]:
    """获取同步任务列表"""
    # 获取总数
    count_result = await db.execute(select(func.count(SyncJob.id)))
    total = count_result.scalar() or 0

    # 分页查询
    offset = (page - 1) * page_size
    result = await db.execute(
        select(SyncJob)
        .order_by(SyncJob.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    jobs = list(result.scalars().all())

    return jobs, total
