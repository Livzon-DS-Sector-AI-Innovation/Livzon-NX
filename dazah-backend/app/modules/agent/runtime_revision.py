"""Replace a pending preview without dispatching or granting a business operation."""

import re
from copy import deepcopy
from typing import Annotated
from uuid import UUID

from dazah_agent_runtime.workflow import ProposedWrite, RecoverableAgentError
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.platform.identity.models import User

from .runtime_business import (
    load_business_confirmation,
    prepare_business_write,
    write_tool,
)
from .runtime_models import RuntimeInteraction, RuntimeRun
from .runtime_purchase import (
    PurchaseEvidenceError,
    ReplenishmentIn,
    preview,
    purchase_evidence,
)
from .runtime_store import (
    current_interaction,
    page_sharing_read_only,
    pause,
    payload_hash,
    record,
    utcnow,
)
from .service import AgentService

FieldPath = Annotated[
    str, Field(pattern=r"^[a-z][a-z_]*(?:\.[0-9]+\.[a-z][a-z_]*)?$", max_length=80)
]
FieldText = Annotated[str, Field(max_length=3000)]


class ConfirmationRevision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    revision: int = Field(ge=1)
    payload_hash: str = Field(pattern="^[a-f0-9]{64}$")
    changes: dict[FieldPath, FieldText] = Field(min_length=1, max_length=50)


def editable_fields(run: RuntimeRun, current: RuntimeInteraction) -> dict[str, str]:
    if (
        run.status != "waiting_confirmation"
        or current.decision is not None
        or run.impersonated
        or page_sharing_read_only(run)
        or current.expires_at <= utcnow()
        or current.payload.get("dispatch_started")
    ):
        return {}
    if current.kind == "purchase" and run.replenishment:
        if not get_settings().agent_procurement_write_enabled:
            return {}
        return {"unit_price": str(run.replenishment["unit_price"])}
    operation = current.payload.get("operation")
    args = current.payload.get("arguments")
    if (
        current.kind != "business_write"
        or not isinstance(operation, str)
        or not isinstance(args, dict)
        or not (spec := write_tool(operation))
        or spec.capability_version != current.payload.get("operation_version")
        or spec.runtime_preview
        or spec.pilot_department
    ):
        return {}
    fields: dict[str, str] = {}
    for path in spec.runtime_editable:
        name, _, column = path.partition(".*.")
        if name not in spec.input_model.model_fields:
            continue
        value = args.get(name)
        if column and isinstance(value, list):
            for index, row in enumerate(value):
                if isinstance(row, dict) and isinstance(row.get(column), str):
                    fields[f"{name}.{index}.{column}"] = str(row[column])
        elif not column and (value is None or type(value) in (int, str)):
            fields[name] = "" if value is None else str(value)
    return fields


def apply_changes(
    arguments: dict[str, JsonValue],
    changes: dict[str, str],
) -> dict[str, JsonValue]:
    updated = deepcopy(arguments)
    for path, raw in changes.items():
        value = raw.strip()
        if "." not in path:
            if (
                value
                and path.endswith("_date")
                and not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
                    value,
                )
            ):
                raise HTTPException(422, "日期格式无效")
            if path == "year" and not re.fullmatch(r"[0-9]{4}", value):
                raise HTTPException(422, "年份无效")
            updated[path] = value or None
            continue
        name, index, column = path.split(".")
        rows = updated.get(name)
        if not isinstance(rows, list) or int(index) >= len(rows):
            raise HTTPException(409, "明细已变化")
        row = rows[int(index)]
        if not isinstance(row, dict) or column not in row:
            raise HTTPException(409, "明细已变化")
        row[column] = value
    return updated


async def revise_confirmation(
    db: AsyncSession,
    run: RuntimeRun,
    user: User,
    interaction_id: UUID,
    revision: ConfirmationRevision,
    key: str,
) -> None:
    # The API holds the same run row lock as confirm/cancel for this entire transaction.
    current = await current_interaction(db, run)
    if (
        current is None
        or run.status != "waiting_confirmation"
        or current.decision
        or current.expires_at <= utcnow()
    ):
        raise HTTPException(409, "确认已处理或过期")
    if run.impersonated or page_sharing_read_only(run):
        raise HTTPException(403, "当前任务不能修改参数")
    fingerprint = payload_hash([key, revision.model_dump(mode="json")])
    if current.id != interaction_id:
        if current.revision == revision.revision + 1:
            previous = await db.get(RuntimeInteraction, interaction_id)
            if (
                previous
                and previous.run_id == run.id
                and previous.decision == "revised"
                and previous.decision_key == fingerprint
            ):
                return
        raise HTTPException(409, "确认内容已更新")
    if (
        current.revision != revision.revision
        or current.payload.get("payload_hash") != revision.payload_hash
    ):
        raise HTTPException(409, "确认内容已更新")
    fields = editable_fields(run, current)
    if not fields or not revision.changes.keys() <= fields.keys():
        raise HTTPException(403, "包含不能修改的字段")
    changes = {
        path: value.strip()
        for path, value in revision.changes.items()
        if value.strip() != fields[path]
    }
    if not changes:
        raise HTTPException(422, "请修改参数后再预览")
    for path, value in changes.items():
        if path.split(".")[-1] in {"quantity", "unit_price"} and not re.fullmatch(
            r"[0-9]{1,14}(?:\.[0-9]{1,4})?",
            value,
        ):
            raise HTTPException(422, "数量或单价格式无效")

    service = AgentService(get_settings())
    expires = current.expires_at
    try:
        if current.kind == "purchase":
            request = ReplenishmentIn.model_validate(
                {**(run.replenishment or {}), **changes}
            )
            facts = await purchase_evidence(db, service, run, request)
            if facts["quantity"] == "0.0000":
                raise HTTPException(409, "补货依据已变化，请重新核对")
            updated: dict[str, JsonValue] = {
                "payload_hash": payload_hash(
                    {**facts, "grant_version": user.grant_version}
                ),
                "summary": preview(facts),
                "effect": current.payload.get("effect"),
            }
            run.replenishment = request.model_dump(mode="json")
        else:
            old, original, spec = await load_business_confirmation(
                db,
                service,
                run,
                current,
                user,
            )
            if (
                spec.name != current.payload.get("operation")
                or original.params != current.payload.get("arguments")
                or original.execution_context.get("source") != "runtime"
                or original.execution_context.get("page_key")
                != current.payload.get("page_key")
                or original.subject.source != "web"
            ):
                raise HTTPException(409, "原始确认已变化")
            proposal = ProposedWrite(
                operation=spec.name,
                page_key=original.execution_context.get("page_key"),
                arguments=apply_changes(original.params, changes),
            )
            updated, pending = await prepare_business_write(
                db, service, run, user, proposal
            )
            if pending is None or updated["page_key"] != current.payload.get(
                "page_key"
            ):
                raise HTTPException(403, "不能变更操作范围")
            if updated["arguments"] == original.params:
                raise HTTPException(422, "参数未变化")
            expires = min(expires, old.expires_at, pending.expires_at)
            pending.expires_at = expires
            await service.repo.cancel_confirmation(db, old, user_id=user.id)
    except ValidationError as exc:
        raise HTTPException(422, "请核对修改的参数") from exc
    except PurchaseEvidenceError as exc:
        raise HTTPException(409, "补货依据需重新核对") from exc
    except RecoverableAgentError as exc:
        if exc.code == "tool_parameters_invalid":
            raise HTTPException(422, "请核对修改的参数") from exc
        if exc.code == "business_confirmation_invalid":
            raise HTTPException(409, "确认已失效") from exc
        if exc.code == "purchase_evidence_unavailable":
            raise HTTPException(503, "暂时无法核对库存") from exc
        raise HTTPException(403, "无法修改当前操作") from exc

    if expires <= utcnow():
        raise HTTPException(409, "确认已过期")
    current.decision = "revised"
    current.decision_key = fingerprint
    updated["revised_fields"] = [name for name in sorted(changes)]
    run.version += 1
    record(
        db,
        run,
        "confirmation_revised",
        {
            "interaction_id": str(current.id),
            "revision": current.revision,
            "fields": [name for name in sorted(changes)],
        },
        actor_id=user.id,
    )
    await pause(db, run, current.kind, updated, expires_at=expires)
