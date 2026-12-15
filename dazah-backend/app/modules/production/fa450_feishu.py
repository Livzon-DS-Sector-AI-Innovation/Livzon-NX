"""Read-only FA 450 fermentation workbook snapshots and reviewed batch links."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.core.models import ModuleSetting, SourceSyncPolicy
from app.core.secrets import decrypt_secret, encrypt_secret
from app.modules.production import feishu_links as links
from app.modules.production import fermentation_board_service as board
from app.modules.production.fa_stage_access import FA_PRODUCT_NAME
from app.modules.production.fermentation_models import FermentationRecord
from app.modules.production.models import (
    ProductionFeishuReadRecord as MirrorRow,
)
from app.modules.production.models import (
    ProductionFeishuReadResource as MirrorResource,
)
from app.modules.production.models import (
    ProductionFeishuReadSourceRoot as MirrorRoot,
)
from app.modules.production.mv_integrity_models import MvIntegrityRules
from app.modules.production.sync_keys import workbook_key
from app.modules.production.workbook_runs import (
    WorkbookRun,
    WorkbookSchedule,
    recent_runs,
    record_run,
)
from app.platform.integrations.feishu.client import FeishuClient
from app.shared import sync_control as control
from app.shared.feishu_sync_status import FeishuSyncSource, SyncChange

_SETTING = "fa450_workbook"
_META_ROW = "_workbook"
_HEADERS = json.loads(
    Path(__file__).with_name("fa450_headers.json").read_text(encoding="utf-8")
)
_LAYOUT_HEADERS: dict[SheetKey, tuple[str, str, int, int, str, str]] = {
    "summary": ("FA发酵数据汇总", "BF", 3, 2, "O", "发酵罐批"),
    "analysis": ("FA涨幅含量分析", "AQ", 1, 1, "B", "罐批号"),
    "volume": ("发酵罐流量计体积统计", "L", 1, 1, "A", "批号"),
    "materials": ("进罐方式及小料信息统计", "P", 2, 1, "A", "罐批"),
    "handoff": ("苯丙产量交接明细", "L", 3, 2, "B", "罐批"),
}
SheetKey = Literal[
    "summary",
    "analysis",
    "volume",
    "materials",
    "handoff",
    "sterilization",
    "air",
    "speed",
    "oxygen",
    "ph",
    "sugar",
    "reducingSugar",
    "biomass",
    "glycerol",
    "soybeanOil",
    "sugarFeed",
]


@dataclass(frozen=True)
class FermentationWorkbookLayout:
    setting_key: str
    title: str
    sheets: dict[SheetKey, tuple[str, str, int, int, str, str]]
    headers: dict[SheetKey, dict[str, str]]
    numeric_batch_prefix: str = ""
    managed_sync: bool = False
    batch_pattern: str | None = None
    optional_sheets: frozenset[SheetKey] = frozenset()


def fa450_layout() -> FermentationWorkbookLayout:
    return FermentationWorkbookLayout(
        _SETTING, "450发酵实绩", _LAYOUT_HEADERS, _HEADERS, managed_sync=True
    )


def _source_address(value: str) -> tuple[str, str, str]:
    source = links.parse_link(value)
    # These imports bind to a whole workbook, independent of the open tab.
    return source.url.split("?")[0], source.kind, source.token


class Fa450Connection(BaseModel):
    url: str = Field(max_length=1024)
    app_id: str = Field(pattern=r"^cli_[A-Za-z0-9]+$", max_length=128)
    app_secret: SecretStr | None = None

    @field_validator("url")
    @classmethod
    def canonical_url(cls, value: str) -> str:
        return _source_address(value)[0]


class _Connection(BaseModel):
    url: str
    app_id: str
    encrypted_secret: str = Field(repr=False)
    auto_sync: bool = False
    workbook_token: str | None = None
    integrity_rules: MvIntegrityRules = Field(default_factory=MvIntegrityRules)
    integrity_revision: int = 0
    links: dict[str, str] = Field(default_factory=dict)


class Fa450BatchLink(BaseModel):
    system_batch: str = Field(min_length=1, max_length=64)
    source_batch: str | None = Field(default=None, min_length=1, max_length=128)


class Fa450SourceRow(BaseModel):
    section: SheetKey
    row: int
    batch: str
    values: dict[str, str]
    formulas: dict[str, str]


class Fa450SheetMeta(BaseModel):
    section: SheetKey
    title: str
    url: str
    headers: list[dict[str, str]]


class Fa450Version(BaseModel):
    version: UUID
    synced_at: datetime


class Fa450WorkbookSnapshot(BaseModel):
    integrity_rules: MvIntegrityRules | None = None
    integrity_revision: int | None = None
    first_seen_batches: dict[str, datetime] | None = None
    batch_updated_at: dict[str, datetime] | None = None
    auto_sync: bool = False
    sync_runs: list[WorkbookRun] = Field(default_factory=list)
    url: str = ""
    app_id: str = ""
    synced_at: datetime | None = None
    version: UUID | None = None
    versions: list[Fa450Version] = Field(default_factory=list)
    sheets: list[Fa450SheetMeta] = Field(default_factory=list)
    rows: list[Fa450SourceRow] = Field(default_factory=list)
    links: dict[str, str] = Field(default_factory=dict)


def normalize_batch(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().upper()


def _column(index: int) -> str:
    value = ""
    while index >= 0:
        index, remainder = divmod(index, 26)
        value = chr(ord("A") + remainder) + value
        index -= 1
    return value


def _cells(row: list[object]) -> dict[str, str]:
    return {
        _column(index): str(value)
        for index, value in enumerate(row)
        if isinstance(value, (str, int, float, bool)) and str(value).strip()
    }


def _title(value: str) -> str:
    return re.sub(r"^\d{4}(?=FA)", "", re.sub(r"\s", "", value).upper())


def _batch_value(value: str) -> bool:
    return (
        0 < len(value) <= 128
        and bool(re.search(r"\d", value))
        and not re.match(r"合计|总计|小计|平均|交接产量|总量|.*\d月放罐", value)
    )


def _batch_key(value: str, layout: FermentationWorkbookLayout) -> str:
    batch = normalize_batch(value)
    if layout.numeric_batch_prefix and re.fullmatch(r"[0-9]{5}", batch):
        return layout.numeric_batch_prefix + batch
    return batch


def _layout_batch_value(value: str, layout: FermentationWorkbookLayout) -> bool:
    if layout.batch_pattern is not None:
        return re.fullmatch(layout.batch_pattern, value) is not None
    return _batch_value(value)


# The FA online workbook labels units that the original Excel omits.
# Keep aliases tied to their exact cells: a different unit must fail validation.
_FA_HEADER_ALIASES = {
    ("summary", "L2"): "种子糖(KL)",
    ("summary", "AB2"): "总耗糖(正放)KL",
    ("analysis", "AO1"): "单产KG",
    ("analysis", "AP1"): "停糖周期H",
    ("analysis", "AQ1"): "放罐周期H",
}


def _header_text(value: object) -> object:
    if isinstance(value, list) and all(
        isinstance(part, dict)
        and part.get("type", "text") == "text"
        and isinstance(part.get("text"), str)
        for part in value
    ):
        return "".join(part["text"] for part in value)
    return value


def _header_key(text: str) -> str:
    return re.sub(r"[\s\u200b\ufeff]+", "", text).casefold()


def project_sheet(
    section: SheetKey,
    formatted: list[list[object]],
    raw: list[list[object]],
    layout: FermentationWorkbookLayout | None = None,
) -> tuple[list[dict[str, str]], list[Fa450SourceRow]]:
    definition = layout or fa450_layout()
    title, _, header_rows, batch_row, batch_col, batch_header = definition.sheets[
        section
    ]
    fa = definition.setting_key == _SETTING
    headers = [
        _cells([_header_text(value) for value in row] if fa else row)
        for row in formatted[:header_rows]
    ]
    while len(headers) < header_rows:
        headers.append({})
    actual_batch_header = headers[batch_row - 1].get(batch_col, "").strip()
    batch_headers = {batch_header} if batch_header else {"", "批号"}
    if fa:
        actual_batch_header = _header_key(actual_batch_header)
        batch_headers = {_header_key(name) for name in batch_headers}
    if actual_batch_header not in batch_headers:
        raise AppException(422, f"「{title}」的批号列与模板不一致")
    for address, expected in definition.headers[section].items():
        match = re.fullmatch(r"([A-Z]+)([0-9]+)", address)
        if match is None:
            raise AppException(500, f"「{title}」的模板表头地址配置无效")
        column, number = match.groups()
        label = headers[int(number) - 1].get(column, "")
        accepted = [expected]
        if fa:
            alias = _FA_HEADER_ALIASES.get((section, address))
            if alias:
                accepted.append(alias)
            # Excel merges AZ2:BB2, Feishu merges AY2:BB2. The four
            # AY3:BB3 subheaders below are still checked individually.
            if section == "summary" and address == "AZ2" and not label:
                label = headers[1].get("AY", "")
        if _header_key(label) not in {_header_key(name) for name in accepted}:
            choices = "」或「".join(accepted)
            raise AppException(422, f"「{title}」{address} 表头变更，应为「{choices}」")
    rows = []
    for index, values in enumerate(formatted[header_rows:], header_rows):
        cells = _cells(values)
        batch = _batch_key(cells.get(batch_col, ""), definition)
        if not _layout_batch_value(batch, definition):
            continue
        formulas = {
            col: value
            for col, value in _cells(raw[index] if index < len(raw) else []).items()
            if value.startswith("=")
        }
        rows.append(
            Fa450SourceRow(
                section=section,
                row=index + 1,
                batch=batch,
                values=cells,
                formulas=formulas,
            )
        )
    return headers, rows


async def _lock(db: AsyncSession, key: str | None = None) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"production.{key or _SETTING}"},
    )


async def _setting(db: AsyncSession, key: str | None = None) -> ModuleSetting | None:
    setting: ModuleSetting | None = await db.scalar(
        select(ModuleSetting).where(
            ModuleSetting.module == "production",
            ModuleSetting.key == (key or _SETTING),
            ModuleSetting.is_deleted.is_(False),
        )
    )
    return setting


class Fa450ConnectionCheck(BaseModel):
    kind: Literal["base", "sheets"]
    matched: int


def _prepare_connection(
    body: Fa450Connection, previous: _Connection | None
) -> _Connection:
    secret = body.app_secret.get_secret_value().strip() if body.app_secret else ""
    if secret:
        if len(secret) > 512:
            raise AppException(422, "App Secret 格式有误")
        encrypted = encrypt_secret(secret)
    elif previous is not None and previous.app_id == body.app_id:
        encrypted = previous.encrypted_secret
    else:
        raise AppException(422, "首次设置或更换飞书应用时，请填写 App Secret")
    same_source = previous if previous and previous.url == body.url else None
    return _Connection(
        url=body.url,
        app_id=body.app_id,
        encrypted_secret=encrypted,
        auto_sync=bool(
            same_source
            and previous
            and previous.app_id == body.app_id
            and previous.auto_sync
        ),
        workbook_token=same_source.workbook_token if same_source else None,
        links=same_source.links if same_source else {},
        integrity_rules=previous.integrity_rules if previous else MvIntegrityRules(),
        integrity_revision=previous.integrity_revision if previous else 0,
    )


async def probe_connection(
    db: AsyncSession, body: Fa450Connection
) -> Fa450ConnectionCheck:
    stored = await _setting(db)
    previous = _Connection.model_validate_json(stored.value) if stored else None
    config = _prepare_connection(body, previous)
    source, sheets, _ = await _read_workbook(config, fa450_layout(), headers_only=True)
    return Fa450ConnectionCheck(
        kind="base" if source.kind == "base" else "sheets", matched=len(sheets)
    )


async def save_connection(
    db: AsyncSession,
    body: Fa450Connection,
    layout: FermentationWorkbookLayout | None = None,
    *,
    sync: bool = False,
) -> Fa450WorkbookSnapshot:
    definition = layout or fa450_layout()
    key = workbook_key(definition.setting_key)
    if not sync:
        return await _save_connection(db, body, layout)
    async with control.executing(key, control.MANUAL) as log:
        if log is None:
            raise AppException(409, "当前数据源正在同步")
        result = await _save_connection(db, body, layout, sync=True)
        log.rows = len(result.rows)
        return result


async def _save_connection(
    db: AsyncSession,
    body: Fa450Connection,
    layout: FermentationWorkbookLayout | None = None,
    *,
    sync: bool = False,
) -> Fa450WorkbookSnapshot:
    definition = layout or fa450_layout()
    await _lock(db, definition.setting_key)
    stored = await _setting(db, definition.setting_key)
    previous = _Connection.model_validate_json(stored.value) if stored else None
    config = _prepare_connection(body, previous)
    started = datetime.now(UTC)
    fetched = (
        await _read_for_sync(db, definition, config, stored, previous, started)
        if sync
        else None
    )
    if stored is None:
        stored = ModuleSetting(
            module="production",
            key=definition.setting_key,
            value=config.model_dump_json(),
        )
        db.add(stored)
        await db.flush()
    else:
        stored.value = config.model_dump_json()
        stored.updated_at = func.now()
    key = workbook_key(definition.setting_key)
    control.log_change(db, key, "保存发酵原表设置")
    if previous and (previous.url != config.url or previous.app_id != config.app_id):
        policy = await db.get(SourceSyncPolicy, key)
        if policy:
            policy.enabled = False
            policy.next_due = None
            policy.changed_at = datetime.now(UTC)
    if fetched is not None:
        # Changing the URL format can still resolve to the same workbook.
        if previous and previous.workbook_token == fetched[0]:
            config.workbook_token = previous.workbook_token
            config.links = previous.links
        return await _publish(db, definition, stored, config, fetched, started)
    await db.commit()
    return await read_snapshot(db, layout=definition)


async def _resource(
    db: AsyncSession,
    setting_id: UUID,
    config: _Connection,
    key: str | None = None,
) -> MirrorResource | None:
    resource: MirrorResource | None = await db.scalar(
        select(MirrorResource)
        .join(MirrorRoot, MirrorRoot.id == MirrorResource.source_root_id)
        .where(
            MirrorRoot.config_id == setting_id,
            MirrorRoot.root_token == config.workbook_token,
            MirrorRoot.is_deleted.is_(False),
            MirrorResource.table_id == (key or _SETTING),
            MirrorResource.is_deleted.is_(False),
        )
    )
    return resource


async def _sheet_range(
    client: FeishuClient,
    token: str,
    sheet_id: str,
    end: str,
    render_mode: str,
    header_rows: int | None = None,
) -> tuple[list[list[object]], int | None]:
    area = f"A1:{end}{header_rows}" if header_rows else f"A:{end}"
    payload = await links.read(
        client,
        f"/sheets/v2/spreadsheets/{token}/values/{sheet_id}!{area}",
        "工作表内容",
        params={
            "valueRenderOption": render_mode,
            "dateTimeRenderOption": "FormattedString",
        },
    )
    value_range = payload.get("valueRange", {})
    values = value_range.get("values")
    if not isinstance(values, list) or any(not isinstance(row, list) for row in values):
        raise AppException(502, "飞书返回的工作表区域无效")
    revision = value_range.get("revision", payload.get("revision"))
    return values, revision if type(revision) is int else None


def _base_column_map(
    names: list[str], layout: FermentationWorkbookLayout, key: SheetKey
) -> dict[str, str]:
    title, end, _, _, batch_col, batch_name = layout.sheets[key]
    batch_name = batch_name or "批号"
    labels: dict[str, set[str]] = {}
    # Group titles spanning multiple columns are not individual fields.
    leaves: dict[str, tuple[int, str]] = {}
    for address, label in layout.headers[key].items():
        col = address.rstrip("0123456789")
        row = int(address[len(col) :])
        if _title(label) and (col not in leaves or row > leaves[col][0]):
            leaves[col] = (row, _title(label))
    for col, (_, normalized) in leaves.items():
        labels.setdefault(normalized, set()).add(col)
    last = (len(end), end)
    mapping: dict[str, str] = {}
    for name in names:
        choices = labels.get(_title(name), set())
        prefix = re.fullmatch(r"([A-Z]{1,2})(?:\s*[·：:]\s*.+)?", name)
        if _title(name) == _title(batch_name):
            col = batch_col
        elif len(choices) == 1:
            col = next(iter(choices))
        elif prefix and (len(prefix[1]), prefix[1]) <= last:
            col = prefix[1]
        elif choices:
            raise AppException(
                422, f"「{title}」有同名模板列，请在多维表格字段名前加原表列号和冒号。"
            )
        else:
            continue
        if col in mapping.values():
            raise AppException(
                422, f"「{title}」的多个字段对应同一列 {col}，请核对字段名。"
            )
        mapping[name] = col
    if batch_col not in mapping.values() or len(mapping) < 2:
        raise AppException(
            422,
            f"「{title}」需包含「{batch_name}」和至少一个可识别的模板字段。同名列请用原表列号区分。",
        )
    return mapping


def _base_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, float, int)):
        return str(value)
    if isinstance(value, list) and all(
        isinstance(v, dict) and isinstance(v.get("text"), str) for v in value
    ):
        return "".join(v["text"] for v in value)
    if isinstance(value, dict) and "value" in value:
        inner = value["value"]
        if isinstance(inner, list) and len(inner) == 1:
            return _base_value(inner[0])
        return _base_value(inner)
    raise AppException(
        422, "多维表格中有无法转为文本或数值的模板字段，请核对字段类型。"
    )


async def _base_workbook(
    client: FeishuClient,
    source: links.Source,
    layout: FermentationWorkbookLayout,
    tabs: list[tuple[str, str]],
    *,
    headers_only: bool,
) -> tuple[links.Source, list[Fa450SheetMeta], list[Fa450SourceRow]]:
    sheets: list[Fa450SheetMeta] = []
    rows: list[Fa450SourceRow] = []
    host = urlsplit(source.url).hostname
    for key, (expected, _, _, _, batch_column, _) in layout.sheets.items():
        matches = [
            (title, sid) for title, sid in tabs if _title(title) == _title(expected)
        ]
        if not matches:
            if layout.optional_sheets and key not in layout.optional_sheets:
                raise AppException(422, f"请在飞书原表保留「{expected}」数据表")
            continue
        if len(matches) != 1:
            raise AppException(
                422, f"多维表格中有多个「{expected}」，请保留唯一同名数据表。"
            )
        title, sid = matches[0]
        root = f"/bitable/v1/apps/{source.token}/tables/{sid}"
        fields = await links.pages(client, root + "/fields", "多维表格字段")
        mapping = _base_column_map(
            [str(field["field_name"]) for field in fields if field.get("field_name")],
            layout,
            key,
        )
        records = (
            []
            if headers_only
            else await links.pages(client, root + "/records", "多维表格记录")
        )
        for index, record in enumerate(records, 1):
            cells = record.get("fields")
            if not isinstance(cells, dict):
                raise AppException(502, "多维表格记录格式异常，未覆盖原有数据。")
            values = {
                col: text
                for name, col in mapping.items()
                if (text := _base_value(cells.get(name))).strip()
            }
            batch = _batch_key(values.get(batch_column, ""), layout)
            if not _layout_batch_value(batch, layout):
                if values and not batch:
                    raise AppException(
                        422, f"「{title}」第 {index} 条记录缺少批号，请补充后再同步。"
                    )
                continue
            rows.append(
                Fa450SourceRow(
                    section=key, row=index, batch=batch, values=values, formulas={}
                )
            )
        sheets.append(
            Fa450SheetMeta(
                section=key,
                title=title,
                url=f"https://{host}/base/{source.token}?table={sid}",
                headers=[{v: k for k, v in mapping.items()}],
            )
        )
    if not sheets:
        names = "、".join(x[0] for x in layout.sheets.values())
        raise AppException(
            422, f"已识别多维表格，未找到匹配的数据表。请按模板命名，如「{names}」。"
        )
    if not headers_only and not rows:
        raise AppException(422, "多维表格中未读取到有效批号，未覆盖原有数据。")
    return source, sheets, rows


async def _fetch_workbook(
    config: _Connection,
    layout: FermentationWorkbookLayout,
) -> tuple[str, list[Fa450SheetMeta], list[Fa450SourceRow]]:
    source, sheets, rows = await _read_workbook(config, layout, headers_only=False)
    return source.token, sheets, rows


async def _read_workbook(
    config: _Connection,
    layout: FermentationWorkbookLayout,
    *,
    headers_only: bool,
) -> tuple[links.Source, list[Fa450SheetMeta], list[Fa450SourceRow]]:
    client = FeishuClient(config.app_id, decrypt_secret(config.encrypted_secret))
    stage = "知识库节点"
    try:
        async with asyncio.timeout(115):
            source = await links.resolve(client, links.parse_link(config.url))
            token = source.token
            stage = "工作表列表"
            tabs = await links.discover(client, source)
            if source.kind == "base":
                stage = "多维表格记录"
                return await _base_workbook(
                    client, source, layout, tabs, headers_only=headers_only
                )
            by_title: dict[str, list[tuple[str, str]]] = {}
            for title, sheet_id in tabs:
                by_title.setdefault(_title(title), []).append((title, sheet_id))
            targets = []
            for key, (title, end, *_) in layout.sheets.items():
                matches = by_title.get(_title(title), [])
                if not matches and key in layout.optional_sheets:
                    continue
                if len(matches) != 1:
                    raise AppException(422, f"请在飞书原表保留唯一的「{title}」工作表")
                targets.append((key, *matches[0], end))

            async def read_one(
                key: SheetKey, title: str, sheet_id: str, end: str
            ) -> tuple[Fa450SheetMeta, list[Fa450SourceRow]]:
                formatted, value_revision = await _sheet_range(
                    client,
                    token,
                    sheet_id,
                    end,
                    "FormattedValue",
                    header_rows=layout.sheets[key][2] if headers_only else None,
                )
                if headers_only:
                    formatted = formatted[: layout.sheets[key][2]]
                    raw: list[list[object]] = []
                    formula_revision = None
                else:
                    raw, formula_revision = await _sheet_range(
                        client, token, sheet_id, end, "Formula"
                    )
                if (
                    value_revision is not None
                    and formula_revision is not None
                    and value_revision != formula_revision
                ):
                    raise AppException(409, f"「{title}」读取期间已改动，请重新同步")
                headers, rows = project_sheet(key, formatted, raw, layout)
                url = f"https://{urlsplit(config.url).hostname}/sheets/{token}?sheet={sheet_id}"
                return Fa450SheetMeta(
                    section=key, title=title, url=url, headers=headers
                ), rows

            stage = "工作表内容"
            result = await asyncio.gather(*(read_one(*target) for target in targets))
            return (
                source,
                [sheet for sheet, _ in result],
                [row for _, rows in result for row in rows],
            )
    except (TimeoutError, httpx.TimeoutException):
        raise AppException(504, f"读取飞书{stage}超时，请重试") from None
    except (httpx.HTTPError, RuntimeError, ValueError, AttributeError, TypeError):
        raise AppException(
            502, "无法读取飞书原表，请核对链接和应用的表格查看权限"
        ) from None


async def set_workbook_schedule(
    db: AsyncSession, layout: FermentationWorkbookLayout, body: WorkbookSchedule
) -> Fa450WorkbookSnapshot:
    await _lock(db, layout.setting_key)
    stored = await _setting(db, layout.setting_key)
    if not layout.managed_sync or not stored:
        raise AppException(422, "请先完成一次原表同步")
    config = _Connection.model_validate_json(stored.value)
    resource = await _resource(db, stored.id, config, layout.setting_key)
    if not resource or resource.active_mirror_version != body.version:
        raise AppException(409, "原表版本已变化，请刷新后再设置自动同步")
    await control.change(
        db,
        workbook_key(layout.setting_key),
        FeishuSyncSource(
            category="发酵实绩",
            code="",
            name=layout.title,
            cadence="",
            state="configured",
            minutes=10,
            automatic=config.auto_sync,
        ),
        SyncChange(enabled=body.auto_sync),
    )
    config.auto_sync = body.auto_sync
    stored.value = config.model_dump_json()
    stored.updated_at = datetime.now(UTC)
    await db.commit()
    return await read_snapshot(db, layout=layout)


async def _read_for_sync(
    db: AsyncSession,
    layout: FermentationWorkbookLayout,
    config: _Connection,
    stored: ModuleSetting | None,
    previous: _Connection | None,
    started: datetime,
    *,
    scheduled: bool = False,
) -> tuple[str, list[Fa450SheetMeta], list[Fa450SourceRow]]:
    try:
        result = await _fetch_workbook(config, layout)
        if scheduled and (not result[2] or result[0] != config.workbook_token):
            raise AppException(409, "原表来源已变化或记录为空，请人工核对后同步")
        if (
            layout.batch_pattern is not None or layout.setting_key == _SETTING
        ) and not result[2]:
            raise AppException(
                422, f"{layout.title}原表未读取到有效批号，请核对工作表与批号。"
            )
        return result
    except Exception as exc:
        # The fetch precedes all source and mirror writes. Only persist a safe
        # diagnostic against the last working resource, never candidate credentials.
        if layout.managed_sync and stored and previous and previous.workbook_token:
            resource = await _resource(db, stored.id, previous, layout.setting_key)
            if resource and resource.active_mirror_version:
                record_run(
                    db,
                    resource.id,
                    resource.active_mirror_version,
                    started,
                    scheduled=scheduled,
                    error=exc.message
                    if isinstance(exc, AppException)
                    else "读取原表失败，请稍后重试",
                )
                await db.commit()
        raise


async def run_scheduled_workbook(
    db: AsyncSession, layout: FermentationWorkbookLayout
) -> None:
    if not layout.managed_sync:
        return
    await _lock(db, layout.setting_key)
    stored = await _setting(db, layout.setting_key)
    if stored is None:
        return
    config = _Connection.model_validate_json(stored.value)
    if not config.auto_sync or not config.workbook_token:
        return
    resource = await _resource(db, stored.id, config, layout.setting_key)
    if not resource or not resource.active_mirror_version:
        return
    started = datetime.now(UTC)
    runs = await recent_runs(db, resource.id)
    if runs and (started - runs[0].started_at).total_seconds() < 60:
        return
    async with control.executing(
        workbook_key(layout.setting_key), control.DEFAULT
    ) as log:
        if log is None:
            return
        fetched = await _read_for_sync(
            db, layout, config, stored, config, started, scheduled=True
        )
        result = await _publish(
            db, layout, stored, config, fetched, started, scheduled=True
        )
        log.rows = len(result.rows)


async def sync_workbook(
    db: AsyncSession, layout: FermentationWorkbookLayout | None = None
) -> Fa450WorkbookSnapshot:
    definition = layout or fa450_layout()
    async with control.executing(
        workbook_key(definition.setting_key), control.MANUAL
    ) as log:
        if log is None:
            raise AppException(409, "该原表正在同步")
        result = await refresh_source(db, definition, scheduled=False)
        log.rows = len(result.rows)
        return result


async def refresh_source(
    db: AsyncSession, definition: FermentationWorkbookLayout, *, scheduled: bool
) -> Fa450WorkbookSnapshot:
    await _lock(db, definition.setting_key)
    stored = await _setting(db, definition.setting_key)
    if stored is None:
        raise AppException(422, f"请先保存{definition.title}的飞书原表和应用配置")
    config = _Connection.model_validate_json(stored.value)
    started = datetime.now(UTC)
    fetched = await _read_for_sync(
        db, definition, config, stored, config, started, scheduled=scheduled
    )
    return await _publish(
        db, definition, stored, config, fetched, started, scheduled=scheduled
    )


async def _publish(
    db: AsyncSession,
    definition: FermentationWorkbookLayout,
    stored: ModuleSetting,
    config: _Connection,
    fetched: tuple[str, list[Fa450SheetMeta], list[Fa450SourceRow]],
    started: datetime,
    *,
    scheduled: bool = False,
) -> Fa450WorkbookSnapshot:
    token, sheets, rows = fetched
    if config.workbook_token and config.workbook_token != token:
        config.links = {}
        config.integrity_revision += 1
        config.auto_sync = False
        policy = await db.get(SourceSyncPolicy, workbook_key(definition.setting_key))
        if policy:
            policy.enabled = False
            policy.next_due = None
            policy.changed_at = datetime.now(UTC)
    config.workbook_token = token
    resource = await _resource(db, stored.id, config, definition.setting_key)
    if resource is None:
        root = MirrorRoot(
            config_id=stored.id,
            name=definition.title,
            source_type="sheets",
            source_url=config.url,
            root_token=token,
        )
        db.add(root)
        await db.flush()
        resource = MirrorResource(
            source_root_id=root.id,
            app_token=token,
            table_id=definition.setting_key,
            title=definition.title,
        )
        db.add(resource)
        await db.flush()

    raw_sheets = [sheet.model_dump(mode="json") for sheet in sheets]
    digest = hashlib.sha256()
    for sheet in raw_sheets:
        digest.update(json.dumps(sheet, ensure_ascii=False, sort_keys=True).encode())
    for row in rows:
        digest.update(row.model_dump_json().encode())
    checksum = digest.hexdigest()
    active_meta = await db.scalar(
        select(MirrorRow).where(
            MirrorRow.resource_id == resource.id,
            MirrorRow.mirror_version == resource.active_mirror_version,
            MirrorRow.record_id == _META_ROW,
        )
    )
    now = datetime.now(UTC)
    changed = not active_meta or active_meta.raw_fields.get("digest") != checksum
    if changed:
        version = uuid4()
        db.add(
            MirrorRow(
                resource_id=resource.id,
                record_id=_META_ROW,
                mirror_version=version,
                raw_fields={"digest": checksum, "sheets": raw_sheets},
                synced_at=now,
            )
        )
        db.add_all(
            [
                MirrorRow(
                    resource_id=resource.id,
                    record_id=f"{row.section}:{row.row}",
                    mirror_version=version,
                    raw_fields=row.model_dump(mode="json"),
                    search_text=row.batch,
                    synced_at=now,
                )
                for row in rows
            ]
        )
        resource.active_mirror_version = version
    if definition.managed_sync and resource.active_mirror_version:
        record_run(
            db,
            resource.id,
            resource.active_mirror_version,
            started,
            scheduled=scheduled,
            count=len(rows),
            changed=changed,
        )
    resource.last_complete_sync_at = now
    resource.sync_status = "complete"
    stored.value = config.model_dump_json()
    stored.updated_at = now
    await db.commit()
    return await read_snapshot(db, layout=definition)


async def read_snapshot(
    db: AsyncSession,
    version: UUID | None = None,
    layout: FermentationWorkbookLayout | None = None,
) -> Fa450WorkbookSnapshot:
    definition = layout or fa450_layout()
    stored = await _setting(db, definition.setting_key)
    if stored is None:
        if version is not None:
            raise NotFoundException("飞书同步版本")
        return Fa450WorkbookSnapshot()
    config = _Connection.model_validate_json(stored.value)
    payload = Fa450WorkbookSnapshot(
        url=config.url, app_id=config.app_id, links=config.links
    )
    resource = await _resource(db, stored.id, config, definition.setting_key)
    if resource is None:
        if version is not None:
            raise NotFoundException("飞书同步版本")
        return payload

    versions = (
        await db.scalars(
            select(MirrorRow)
            .where(
                MirrorRow.resource_id == resource.id,
                MirrorRow.record_id == _META_ROW,
                MirrorRow.is_deleted.is_(False),
            )
            .order_by(MirrorRow.synced_at.desc())
        )
    ).all()
    policy = await db.get(SourceSyncPolicy, workbook_key(definition.setting_key))
    selected = version or resource.active_mirror_version
    meta = next((meta for meta in versions if meta.mirror_version == selected), None)
    if meta is None:
        raise NotFoundException("飞书同步版本")
    rows = (
        await db.scalars(
            select(MirrorRow).where(
                MirrorRow.resource_id == resource.id,
                MirrorRow.mirror_version == selected,
                MirrorRow.record_id != _META_ROW,
                MirrorRow.is_deleted.is_(False),
            )
        )
    ).all()
    first_seen = None
    updated_at = None
    if (
        definition.managed_sync
        and definition.setting_key != _SETTING
        and version is None
        and rows
    ):
        # Compare stored versions by batch, ignoring sheet-row movement.
        times = await db.execute(
            text("""
                WITH versions AS (
                    SELECT mirror_version, synced_at,
                           row_number() OVER (ORDER BY synced_at, mirror_version) AS seq
                    FROM production.feishu_read_records
                    WHERE resource_id = :resource
                        AND record_id = :meta AND NOT is_deleted
                ),
                batches AS (
                    SELECT r.search_text AS batch, v.seq, v.synced_at,
                           md5(string_agg((r.raw_fields - 'row')::text, chr(31)
                               ORDER BY (r.raw_fields - 'row')::text)) AS digest
                    FROM production.feishu_read_records r
                    JOIN versions v ON v.mirror_version = r.mirror_version
                    WHERE r.resource_id = :resource AND NOT r.is_deleted
                        AND r.search_text IN (
                            SELECT search_text FROM production.feishu_read_records
                            WHERE resource_id = :resource AND mirror_version = :selected
                                AND record_id <> :meta AND NOT is_deleted
                        )
                    GROUP BY r.search_text, v.seq, v.synced_at
                ),
                changes AS (
                    SELECT batch, seq, synced_at, digest,
                           lag(seq) OVER batch_timeline AS prev_seq,
                           lag(digest) OVER batch_timeline AS prev_digest
                    FROM batches
                    WINDOW batch_timeline AS (PARTITION BY batch ORDER BY seq)
                )
                SELECT batch, min(synced_at) AS first_seen,
                       max(synced_at) FILTER (
                          WHERE prev_digest IS DISTINCT FROM digest
                              OR prev_seq <> seq - 1
                       ) AS updated_at
                FROM changes GROUP BY batch
            """),
            {"resource": resource.id, "meta": _META_ROW, "selected": selected},
        )
        seen = times.all()
        first_seen = {row.batch: row.first_seen for row in seen}
        updated_at = {row.batch: row.updated_at for row in seen}
    return payload.model_copy(
        update={
            "version": selected,
            "integrity_rules": config.integrity_rules
            if definition.managed_sync and definition.setting_key != _SETTING
            else None,
            "integrity_revision": config.integrity_revision
            if definition.managed_sync and definition.setting_key != _SETTING
            else None,
            "first_seen_batches": first_seen,
            "batch_updated_at": updated_at,
            "auto_sync": policy.enabled
            if policy
            else config.auto_sync
            if definition.managed_sync
            else False,
            "sync_runs": await recent_runs(db, resource.id)
            if definition.managed_sync
            else [],
            "synced_at": resource.last_complete_sync_at
            if not version
            else meta.synced_at,
            "versions": [
                Fa450Version(version=m.mirror_version, synced_at=m.synced_at)
                for m in versions
            ],
            "sheets": [
                Fa450SheetMeta.model_validate(sheet)
                for sheet in meta.raw_fields["sheets"]
            ],
            "rows": sorted(
                (Fa450SourceRow.model_validate(row.raw_fields) for row in rows),
                key=lambda row: (row.section, row.row),
            ),
        }
    )


async def save_batch_link(
    db: AsyncSession, body: Fa450BatchLink
) -> Fa450WorkbookSnapshot:
    await _lock(db)
    stored = await _setting(db)
    if stored is None:
        raise NotFoundException("450 飞书配置")
    config = _Connection.model_validate_json(stored.value)
    system = normalize_batch(body.system_batch)
    source = (
        normalize_batch(body.source_batch) if body.source_batch is not None else None
    )
    if source is None:
        config.links.pop(system, None)
    else:
        resource = await _resource(db, stored.id, config)
        if resource is None:
            raise NotFoundException("450 飞书同步记录")
        available = await db.scalar(
            select(MirrorRow.id)
            .where(
                MirrorRow.resource_id == resource.id,
                MirrorRow.mirror_version == resource.active_mirror_version,
                MirrorRow.search_text == source,
                MirrorRow.is_deleted.is_(False),
            )
            .limit(1)
        )
        if available is None:
            raise NotFoundException("飞书罐批")
        observed = await db.scalar(
            select(FermentationRecord.id)
            .where(
                FermentationRecord.product_name == FA_PRODUCT_NAME,
                func.upper(func.trim(FermentationRecord.batch_no)) == system,
                FermentationRecord.is_deleted.is_(False),
            )
            .limit(1)
        )
        if observed is None:
            archive = await board.load_latest_archive(db, "FA")
            tanks = board.collect_dump_tanks(archive.rows, "FA") if archive else {}
            actuals = await board.list_batch_actuals(db, product_code="FA")
            if not any(
                normalize_batch(actual.batch_no) == system
                and tanks.get(actual.batch_no) in {"302A", "303A", "304A"}
                for actual in actuals
            ):
                raise NotFoundException("103 车间系统批次")
        if any(
            value == source and key != system for key, value in config.links.items()
        ):
            raise AppException(409, "该飞书罐批已关联到另一个系统批次")
        if any(
            key == source and value != source and key != system
            for key, value in config.links.items()
        ):
            raise AppException(409, "该飞书罐批已用作另一条对照的系统批号")
        config.links[system] = source
    stored.value = config.model_dump_json()
    stored.updated_at = datetime.now(UTC)
    await db.commit()
    return await read_snapshot(db)
