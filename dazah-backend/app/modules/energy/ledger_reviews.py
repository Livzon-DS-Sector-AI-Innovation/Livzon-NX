"""Apply historical review overlays to calculations and reports."""

import hashlib
from datetime import date
from typing import TYPE_CHECKING

from pydantic import JsonValue
from sqlalchemy import select

from app.modules.energy.ledger_models import EnergyLedgerRevision
from app.modules.energy.ledger_schemas import (
    MeterDefinition,
    RuleDefinition,
    UsageReview,
    UsageReviewPeriod,
    UsageRow,
)
from app.modules.energy.ledger_source_policy import canonical_sheet

if TYPE_CHECKING:
    from app.modules.energy.ledger_service import EnergyLedgerService

REVIEW_KIND = "usage_review"

# Backwards-compatible name for callers that imported the period model here.
ReviewPeriod = UsageReviewPeriod


def matches_review(
    key: str, definition: MeterDefinition | RuleDefinition, review: UsageReview
) -> bool:
    if definition.source_sheet:
        return (
            canonical_sheet(definition.source_sheet) == canonical_sheet(review.dataset)
            and definition.source_column == review.column
        )
    # Compatibility with existing extracted configurations without source metadata.
    suffix = (
        "xlsx_"
        + hashlib.sha256(review.dataset.encode()).hexdigest()[:10]
        + "_"
        + str(review.column)
    )
    return key.split(":", 1)[-1] == suffix or key.endswith("_" + suffix)


def pending_metrics(
    day: date,
    definitions: dict[str, MeterDefinition | RuleDefinition],
    reviews: list[UsageReview],
) -> dict[str, list[dict[str, JsonValue]]]:
    # Most historical reviews do not cover this day. Resolve their periods
    # once before matching definitions, retaining the original evidence order.
    active = [
        (review, evidence)
        for review in reviews
        if (evidence := review.evidence_on(day))
    ]
    if not active:
        return {}
    pending: dict[str, list[dict[str, JsonValue]]] = {}
    for key, definition in definitions.items():
        for review, items in active:
            if matches_review(key, definition, review):
                pending.setdefault(key, []).extend(items)
    if not pending:
        return {}
    # Fixed point handles arbitrary configuration ordering and shared dependencies.
    for _ in range(len(definitions)):
        changed = False
        for key, definition in definitions.items():
            if not isinstance(definition, RuleDefinition):
                continue
            evidence = list(pending.get(key, []))
            for term in definition.terms:
                for item in pending.get(term.metric_key, []):
                    if item not in evidence:
                        evidence.append(item)
            if evidence and evidence != pending.get(key):
                pending[key] = evidence
                changed = True
        if not changed:
            break
    return pending


def apply_usage_review(row: UsageRow, evidence: list[dict[str, JsonValue]]) -> UsageRow:
    if not evidence:
        return row
    return row.model_copy(
        update={
            "effective_value": None,
            "status": "pending_review",
            "provenance": review_provenance(row.provenance, evidence),
        }
    )


def review_provenance(
    provenance: dict[str, JsonValue], evidence: list[dict[str, JsonValue]]
) -> dict[str, JsonValue]:
    items: list[JsonValue] = list(evidence)
    return {**provenance, "review": items}


async def load_usage_review_records(
    service: "EnergyLedgerService",
) -> list[EnergyLedgerRevision]:
    """Return the latest review revision for each source field."""
    records = (
        await service.db.scalars(
            select(EnergyLedgerRevision)
            .where(
                EnergyLedgerRevision.entity_kind == REVIEW_KIND,
                EnergyLedgerRevision.is_deleted.is_(False),
            )
            .order_by(
                EnergyLedgerRevision.created_at.desc(),
                EnergyLedgerRevision.version.desc(),
            )
        )
    ).all()
    latest: dict[str, EnergyLedgerRevision] = {}
    for record in records:
        latest.setdefault(str(record.entity_id), record)
    return list(latest.values())


async def load_usage_reviews(service: "EnergyLedgerService") -> list[UsageReview]:
    return [
        UsageReview.model_validate(record.payload)
        for record in await load_usage_review_records(service)
    ]
