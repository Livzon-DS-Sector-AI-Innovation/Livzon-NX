"""Remove display decorations from stored energy field names."""

import re
from collections.abc import Callable

import sqlalchemy as sa
from openpyxl.utils.cell import get_column_letter
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "f39aaf719c20"
down_revision = "e81d0c32a741"
branch_labels = None
depends_on = None

PREFIX = re.compile(r"^\s*(?:开发验证[\s·•:：\-–—]*)+")
SUFFIX = re.compile(r"(?:\s*(?:〔[A-Z]+列〕|[（(]原表数值单位[）)]))+$")


def original(label: str) -> str:
    return SUFFIX.sub("", PREFIX.sub("", label).strip()) or label


def meter_names(data: dict[str, object]) -> bool:
    name = data.get("name")
    if not isinstance(name, str):
        return False
    cleaned = original(name)
    if cleaned == name:
        return False
    suffix = SUFFIX.search(name.strip())
    if suffix and "列〕" in suffix.group():
        data["source_label_repeated"] = True
    data["name"] = cleaned
    return True


def workbook_fields(data: dict[str, object]) -> bool:
    fields = data.get("fields")
    if not isinstance(fields, dict):
        return False
    changed = False
    for field in fields.values():
        label = field.get("label") if isinstance(field, dict) else None
        if isinstance(label, str) and (cleaned := original(label)) != label:
            field["label"] = cleaned
            changed = True
    return changed


def import_headers(data: dict[str, object]) -> bool:
    sheets = data.get("sheets")
    if not isinstance(sheets, list):
        return False
    changed = False
    for sheet in sheets:
        headers = sheet.get("headers") if isinstance(sheet, dict) else None
        if isinstance(headers, list):
            cleaned = [
                original(label) if isinstance(label, str) else label
                for label in headers
            ]
            if cleaned != headers:
                sheet["headers"] = cleaned
                changed = True
    return changed


def clean_rows(
    table_name: str,
    field_name: str,
    clean: Callable[[dict[str, object]], bool],
    *,
    rollback: bool = False,
) -> None:
    # 能耗表并非所有环境都有（如 dev 未部署过能耗模块），
    # 数据修补按表存在性跳过，避免阻塞迁移链。
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    if not inspector.has_table(table_name, schema="energy"):
        return
    table = sa.table(
        table_name,
        sa.column("id", sa.Uuid()),
        sa.column(field_name, JSONB),
        schema="energy",
    )
    field = table.c[field_name]
    field_text = sa.cast(field, sa.Text)
    has_decoration = sa.or_(
        *(
            field_text.contains(marker)
            for marker in ("开发验证", "列〕", "原表数值单位")
        )
    )
    for row_id, data in connection.execute(
        sa.select(table.c.id, field).where(
            field.has_key("source_label_repeated") if rollback else has_decoration
        )
    ):
        if isinstance(data, dict) and clean(data):
            connection.execute(
                table.update().where(table.c.id == row_id).values({field_name: data})
            )


def upgrade() -> None:
    clean_rows("meter_points", "definition", meter_names)
    clean_rows("workbook_edits", "definition", workbook_fields)
    clean_rows("import_batches", "payload", import_headers)


def downgrade() -> None:
    # Older code carries the duplicate discriminator in the meter's display name.
    # Normalized field names are valid on both versions.
    def restore_duplicate(data: dict[str, object]) -> bool:
        repeated = data.pop("source_label_repeated")
        source_column, name = data.get("source_column"), data.get("name")
        if repeated and isinstance(source_column, int) and isinstance(name, str):
            data["name"] = f"{name}〔{get_column_letter(source_column)}列〕"
        return True

    clean_rows("meter_points", "definition", restore_duplicate, rollback=True)
