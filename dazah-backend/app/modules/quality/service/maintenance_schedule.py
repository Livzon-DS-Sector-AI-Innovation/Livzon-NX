"""维护保养记录「完成即生成下一期任务」。

业务口径（2026-09 与用户确认）：记录填写「维护日期」即视为本期完成——
- 自动把原记录「是否完成」置为「是」（已是「是」则不动）；
- 自动新建一条下一期任务记录：复制 设备名称/设备编号/维护内容/通知人/
  维保类型；是否完成=「否」、维护日期留空（尚未维护）、生成日期=当天、
  下次维保时间 = 原记录维护日期 + 周期表「周期（月）」；
  维护人/复核人留空，待下一期实际维护时再填写；
- 链的粒度是「设备编号 + 维护内容」：同一编号可并存多条不同维护内容、
  不同周期的任务链，互不影响；
- 防重复：同编号同维护内容下，已存在「下次维保时间 == 预期日期」的记录，
  或已存在未完成且计划不早于预期日期的任务时，跳过该链的生成。

周期匹配：以 QC检测仪器维护保养周期表镜像为准，按「仪器编号 + 维护内容」
（编号与内容均归一化空白）建索引；记录无维护内容且该编号在周期表只有一行
时按编号兜底命中。无维护内容的记录匹配不到周期，不会生成下一期。
展示用 enrich（不回写飞书）：「下次维保时间」为空的行按维护日期+周期补算，
仅在列表/档案展示，飞书侧仍以真实值为准。
"""

from __future__ import annotations

import calendar
import json
import logging
import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.quality.repository import inspection_items_mirror as repo
from app.modules.quality.service.instruments_dashboard import (
    _cell_text,
    _load_page,
    parse_feishu_date,
)
from app.platform.integrations.feishu.bitable import BitableClient
from app.platform.integrations.feishu.client import FeishuApiError

logger = logging.getLogger(__name__)

_TZ_SH = timezone(timedelta(hours=8))

ENTITY = "qc_instr_maintenance"
# 生成下一期任务时从原记录复制的字段。维护人/复核人不复制：下一期尚未
# 维护，留待实际执行时填写；通知人保留（下一期仍通知同一人）。
# User 字段按原始 id 数组原样回写
_SPAWN_COPY_FIELDS = (
    "设备名称",
    "设备编号",
    "维护内容",
    "通知人",
    "维保类型",
)


def _to_int(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _norm_text(value: Any) -> str:
    """归一化文本用于匹配：去首尾与内部全部空白。"""
    return "".join(_cell_text(value).split())


def add_months(base: date, months: int) -> date:
    """基准日期加 N 个月（日值超过目标月天数时取月末）。"""
    month_index = base.year * 12 + (base.month - 1) + months
    year = month_index // 12
    month = month_index % 12 + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def next_maintenance_date(base: date, months: float) -> date:
    """维护日期 + 周期。

    整数月走月历加法（月末日钳制）；不足 1 个月的小数周期（如周期表里的
    0.5 = 每半月）按 30 天/月 折算成天数，避免 int 截断成 0 退化成同一天。
    """
    if months < 1:
        return base + timedelta(days=max(1, round(30 * months)))
    return add_months(base, int(months))


def _today() -> date:
    return datetime.now(tz=_TZ_SH).date()


def _to_ms(target: date) -> int:
    """日期 -> 飞书 DateTime 字段的毫秒时间戳（东八区当天零点）。"""
    stamp = datetime(target.year, target.month, target.day, tzinfo=_TZ_SH)
    return int(stamp.timestamp() * 1000)


def _parse_row_date(row: dict[str, Any], *keys: str) -> date | None:
    for key in keys:
        try:
            parsed = parse_feishu_date(row.get(key))
        except (ValueError, OverflowError, OSError):
            continue
        if parsed is not None and parsed.year >= 2000:
            return parsed
    return None


class _CycleIndex:
    """周期表索引：精确 (编号, 维护内容) 命中 + 编号单行兜底。"""

    def __init__(self) -> None:
        self.exact: dict[tuple[str, str], dict[str, Any]] = {}
        self.by_code: dict[str, list[dict[str, Any]]] = {}
        self.conflicting: set[tuple[str, str]] = set()

    def add(self, codes: set[str], content: str, info: dict[str, Any]) -> None:
        for code in codes:
            key = (code, content)
            if key in self.exact and self.exact[key] != info:
                # 同编号+同内容存在多套不同周期：按内容精确判定会产生歧义
                self.conflicting.add(key)
            else:
                self.exact.setdefault(key, info)
            bucket = self.by_code.setdefault(code, [])
            if info not in bucket:
                bucket.append(info)

    def lookup(self, code: str, content: str) -> dict[str, Any] | None:
        if not code:
            return None
        if not content:
            # 记录未填维护内容：该编号在周期表有内容的计划唯一时兜底命中
            # （空内容计划不参与匹配，避免生成无意义的空任务）
            bucket = self.by_code.get(code) or []
            with_content = [item for item in bucket if item.get("维护内容")]
            if len(with_content) == 1:
                return with_content[0]
            return None
        key = (code, content)
        if key in self.conflicting:
            return None
        return self.exact.get(key)


async def _load_cycle_index(db: AsyncSession) -> _CycleIndex:
    """周期表按（仪器编号、维护内容）建索引；一格多编号顿号分词。"""
    page = await _load_page(db, "qc_instr_plans")
    index = _CycleIndex()
    for row in page.get("items") or []:
        months = _to_int(row.get("周期（月）"))
        if months is None or not math.isfinite(months) or months <= 0:
            continue
        info = {
            "months": months,
            "category": _cell_text(row.get("仪器类别")),
            "cycle_text": _cell_text(row.get("维护周期")),
            "维护内容": _norm_text(row.get("维护内容")),
        }
        raw_codes = _cell_text(row.get("仪器编号"))
        codes = {
            token.strip()
            for token in raw_codes.replace("、", ",").split(",")
            if token.strip()
        }
        index.add(codes, _norm_text(row.get("维护内容")), info)
    return index


def _record_code(fields: dict[str, Any]) -> str:
    return _cell_text(fields.get("设备编号")).strip()


def _record_content(fields: dict[str, Any]) -> str:
    return _norm_text(fields.get("维护内容"))


def _copy_value(value: Any) -> Any:
    """把回读形态的字段值转成可写入形态。

    文本列回读是富文本段 [{text,type}]，写入需纯字符串；人员列回读带
    name/avatar 等多余键，写入只需 [{id}]；其余（单选字符串/数字）原样。
    """
    if not isinstance(value, list) or not value:
        return value
    if not all(isinstance(item, dict) for item in value):
        return value
    if all(item.get("id") for item in value):
        return [{"id": str(item["id"])} for item in value]
    return "".join(str(item.get("text") or "") for item in value)


async def enrich_maintenance_schedule(
    db: AsyncSession, items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """展示用：就地填充「下次维保时间」为空的行（按维护日期+周期），不回写飞书。

    剩余天数公式列现已恢复有效，展示直接用公式值，不再补算。
    """
    cycle_index = await _load_cycle_index(db)
    if not cycle_index.exact and not cycle_index.by_code:
        return items
    for item in items:
        if _cell_text(item.get("下次维保时间")):
            continue
        info = cycle_index.lookup(
            _record_code(item), _record_content(item)
        )
        if info is None:
            continue
        base = _parse_row_date(item, "维护日期", "生成日期")
        if base is None:
            continue
        item["下次维保时间"] = next_maintenance_date(base, info["months"]).isoformat()
    return items


def _find_successor(
    records: list[dict[str, Any]], source_id: str, content: str, expected: date
) -> dict[str, Any] | None:
    for record in records:
        fields = record["fields"]
        if record["record_id"] == source_id or _record_content(fields) != content:
            continue
        due = _parse_row_date(fields, "下次维保时间")
        if due == expected or (
            due is not None
            and due > expected
            and _cell_text(fields.get("是否完成")) == "否"
        ):
            return record
    return None


async def _list_device_records(
    client: BitableClient, table_id: str, code: str
) -> list[dict[str, Any]]:
    filter_str = f"CurrentValue.[设备编号] = {json.dumps(code, ensure_ascii=False)}"
    records: list[dict[str, Any]] = []
    seen_tokens: set[str] = set()
    seen_ids: set[str] = set()
    page_token: str | None = None
    total: int | None = None
    while True:
        try:
            page = await client.search_records_page(
                table_id,
                filter_str=filter_str,
                page_token=page_token,
                user_id_type="open_id",
            )
        except Exception as exc:
            logger.warning(
                "Maintenance successor lookup failed: %s", type(exc).__name__
            )
            raise AppException(
                message="维保任务查找失败，请稍后重试", status_code=502
            ) from None
        if total is None:
            total = page["total"]
        if total is None or total != page["total"]:
            break
        for record in page["items"]:
            record_id = record.get("record_id")
            fields = record.get("fields")
            if (
                not isinstance(record_id, str)
                or not record_id
                or record_id in seen_ids
                or not isinstance(fields, dict)
                or _record_code(fields) != code
            ):
                raise AppException(message="飞书返回的维保记录不完整", status_code=502)
            seen_ids.add(record_id)
            records.append(record)
        if len(records) > total:
            break
        if not page["has_more"]:
            if len(records) == total:
                return records
            break
        page_token = page["page_token"]
        if not page_token or page_token in seen_tokens or len(records) >= total:
            break
        seen_tokens.add(page_token)
    raise AppException(message="维保任务查找结果不完整", status_code=502)


def _source_key(client: BitableClient, table_id: str) -> str:
    return sha256(json.dumps([client.app_token, table_id]).encode()).hexdigest()


async def _ensure_source_completed(
    client: BitableClient, table_id: str, record_id: str, fields: dict[str, Any]
) -> None:
    if _cell_text(fields.get("是否完成")) == "是":
        return
    updated = await client.update_record(
        table_id, record_id, {"是否完成": "是"}, user_id_type="open_id", retry=False
    )
    if updated.get("record_id", record_id) != record_id:
        raise AppException(message="飞书完成回执与原维保记录不符", status_code=502)
    fields["是否完成"] = "是"
    logger.info("维保记录已自动置为完成 record=%s", record_id)


@dataclass(frozen=True)
class _Successor:
    record: dict[str, Any]
    outcome: Literal["created", "recovered", "existing"]


async def _create_successor(
    client: BitableClient,
    table_id: str,
    source_key: str,
    source_id: str,
    chain: tuple[str, str],
    expected: date,
    fields: dict[str, Any],
    records_by_code: dict[str, list[dict[str, Any]]],
    uncertain_chains: set[tuple[str, str]],
) -> _Successor:
    code, content = chain
    identity = [
        "maintenance-successor",
        source_key,
        code,
        content,
        expected.isoformat(),
    ]
    digest = sha256(json.dumps(identity).encode()).digest()
    client_token = str(uuid.UUID(bytes=digest[:16], version=4))
    try:
        receipt = await client.create_record(
            table_id,
            fields,
            user_id_type="open_id",
            retry=False,
            client_token=client_token,
        )
    except FeishuApiError as exc:
        if exc.code not in {1255006, 1255040, 1254608}:
            raise AppException(
                message=f"飞书拒绝维保任务新建（{exc.code}）", status_code=502
            ) from None
    except Exception as exc:
        logger.warning(
            "Maintenance successor receipt unavailable: %s", type(exc).__name__
        )
    else:
        record_id = receipt.get("record_id")
        if isinstance(record_id, str) and record_id.strip():
            received_fields = receipt.get("fields")
            record = {
                **receipt,
                "fields": {
                    **fields,
                    **(received_fields if isinstance(received_fields, dict) else {}),
                },
            }
            if (
                _record_code(record["fields"]) == code
                and _record_content(record["fields"]) == content
                and _parse_row_date(record["fields"], "下次维保时间") == expected
            ):
                records_by_code[code].append(record)
                return _Successor(record=record, outcome="created")

    # A slower read may already see the row accepted before the reply was lost.
    records_by_code.pop(code, None)
    uncertain_chains.add(chain)
    records = await _list_device_records(client, table_id, code)
    records_by_code[code] = records
    successor = _find_successor(records, source_id, content, expected)
    if successor is not None:
        uncertain_chains.remove(chain)
        return _Successor(record=successor, outcome="recovered")
    raise AppException(
        message="飞书尚未确认下一期维保任务，请核对原记录", status_code=502
    )


async def _spawn_next_for_fields(
    db: AsyncSession,
    client: BitableClient,
    table_id: str,
    source_key: str,
    source_id: str,
    fields: dict[str, Any],
    records_by_code: dict[str, list[dict[str, Any]]],
    uncertain_chains: set[tuple[str, str]],
) -> _Successor | None:
    done_date = _parse_row_date(fields, "维护日期")
    if done_date is None:
        return None
    await _ensure_source_completed(client, table_id, source_id, fields)
    code, content = _record_code(fields), _record_content(fields)
    if not code:
        return None
    info = (await _load_cycle_index(db)).lookup(code, content)
    if info is None:
        return None

    new_fields = {
        key: _copy_value(value)
        for key in _SPAWN_COPY_FIELDS
        if (value := fields.get(key)) not in (None, "", [])
    }
    if not content:
        content = str(info["维护内容"])
        new_fields["维护内容"] = content
    chain = (code, content)
    if chain in uncertain_chains:
        return None
    expected = next_maintenance_date(done_date, info["months"])
    if code not in records_by_code:
        records_by_code[code] = await _list_device_records(client, table_id, code)
    for candidate in records_by_code[code]:
        if candidate["record_id"] == source_id:
            candidate["fields"]["是否完成"] = "是"
    successor = _find_successor(records_by_code[code], source_id, content, expected)
    if successor is not None:
        return _Successor(record=successor, outcome="existing")

    new_fields.update(
        {
            "生成日期": _to_ms(_today()),
            "是否完成": "否",
            "下次维保时间": _to_ms(expected),
        }
    )
    return await _create_successor(
        client,
        table_id,
        source_key,
        source_id,
        chain,
        expected,
        new_fields,
        records_by_code,
        uncertain_chains,
    )


async def spawn_next_for_fields(
    db: AsyncSession,
    client: BitableClient,
    table_id: str,
    record_id: str,
    fields: dict[str, Any],
) -> tuple[str, int] | None:
    """Handle one saved row under the same lock as scheduled reconciliation."""
    source_key = _source_key(client, table_id)
    await repo.lock_maintenance_generation(db, source_key)
    successor = await _spawn_next_for_fields(
        db, client, table_id, source_key, record_id, fields, {}, set()
    )
    if successor is None or successor.outcome == "existing":
        return None
    record = successor.record
    due = _parse_row_date(record["fields"], "下次维保时间")
    return (record["record_id"], _to_ms(due)) if due is not None else None


async def maybe_spawn_next_maintenance(
    db: AsyncSession,
    client: BitableClient,
    table_id: str,
    records: list[dict[str, Any]],
) -> int:
    """Reconcile completed rows and include confirmed successors in this mirror pass."""
    candidates = [
        row
        for row in records
        if isinstance(row.get("record_id"), str)
        and row["record_id"]
        and isinstance(row.get("fields"), dict)
        and _parse_row_date(row["fields"], "维护日期")
    ]
    if not candidates:
        return 0
    source_key = _source_key(client, table_id)
    await repo.lock_maintenance_generation(db, source_key)
    records_by_code: dict[str, list[dict[str, Any]]] = {}
    uncertain_chains: set[tuple[str, str]] = set()
    snapshot_ids = {record.get("record_id") for record in records}
    spawned = 0
    for row in candidates:
        record_id = row["record_id"]
        try:
            successor = await _spawn_next_for_fields(
                db,
                client,
                table_id,
                source_key,
                record_id,
                row["fields"],
                records_by_code,
                uncertain_chains,
            )
        except AppException as exc:
            logger.warning("维保补期未完成 record=%s: %s", record_id, exc.detail)
            continue
        except Exception as exc:
            logger.warning(
                "维保补期失败 record=%s error_type=%s", record_id, type(exc).__name__
            )
            continue
        if successor is not None:
            successor_id = successor.record["record_id"]
            if successor_id not in snapshot_ids:
                records.append(successor.record)
                snapshot_ids.add(successor_id)
            spawned += int(successor.outcome == "created")
    return spawned
