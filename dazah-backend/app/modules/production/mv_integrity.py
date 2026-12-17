"""Edit MV review settings using the existing workbook permission boundary."""

import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.production import fa450_feishu as workbook
from app.modules.production.models import ProductionFeishuReadRecord
from app.modules.production.mv_fermentation_detail import read_mv_fermentation_details
from app.modules.production.mv_integrity_models import (
    MvIntegrityUpdate,
    MvSourceLinkUpdate,
)


async def update_mv_integrity(
    db: AsyncSession,
    layout: workbook.FermentationWorkbookLayout,
    body: MvIntegrityUpdate | MvSourceLinkUpdate,
) -> workbook.Fa450WorkbookSnapshot:
    await workbook._lock(db, layout.setting_key)
    stored = await workbook._setting(db, layout.setting_key)
    if stored is None:
        raise AppException(422, "请先同步 MV 飞书原表")
    config = workbook._Connection.model_validate_json(stored.value)
    resource = await workbook._resource(db, stored.id, config, layout.setting_key)
    if (
        resource is None
        or resource.active_mirror_version != body.version
        or config.integrity_revision != body.revision
    ):
        raise AppException(409, "原表或核对设置已更新，请刷新后重试")

    if isinstance(body, MvIntegrityUpdate):
        for section, rule in body.rules.sheets.items():
            if section not in layout.sheets:
                raise AppException(422, "核对规则包含未知工作表")
            _, end, _, _, batch_column, _ = layout.sheets[section]
            if any(
                not re.fullmatch(r"[A-Z]{1,2}", column)
                or (len(column), column) > (len(end), end)
                or column == batch_column
                for column in rule.columns
            ) or len(rule.columns) != len(set(rule.columns)):
                raise AppException(422, "必填字段包含无效或重复的列")
        config.integrity_rules = body.rules
    else:
        source = workbook.normalize_batch(body.source_batch)
        if body.system_batch is None:
            config.links.pop(source, None)
        else:
            plan = await read_mv_fermentation_details(db)
            target = workbook.normalize_batch(body.system_batch)
            groups = {
                workbook.normalize_batch(group.batch_no): {
                    workbook.normalize_batch(member.batch_no)
                    for member in group.members
                }
                | {workbook.normalize_batch(group.batch_no)}
                for group in plan.batches
            }
            if not target or target not in groups:
                raise AppException(422, "请选择仍在批次列表中的批号")
            matches = {
                name for name, candidates in groups.items() if source in candidates
            }
            if len(matches) == 1 or (matches and target not in matches):
                raise AppException(422, "原表批号已有匹配，请从匹配的系统批次中核对")
            table = ProductionFeishuReadRecord
            exists = await db.scalar(
                select(table.id)
                .where(
                    table.resource_id == resource.id,
                    table.mirror_version == body.version,
                    table.search_text == source,
                    table.is_deleted.is_(False),
                )
                .limit(1)
            )
            if not exists:
                raise AppException(422, "最新原表中没有该批号，请刷新同步")
            config.links[source] = target

    config.integrity_revision += 1
    stored.value = config.model_dump_json()
    stored.updated_at = datetime.now(UTC)
    await db.commit()
    return await workbook.read_snapshot(db, layout=layout)
