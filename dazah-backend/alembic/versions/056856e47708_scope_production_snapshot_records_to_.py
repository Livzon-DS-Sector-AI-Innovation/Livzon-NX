"""Scope production snapshot records to their Feishu source.

Revision ID: 056856e47708
Revises: 7e4db8c2a901
"""

import sqlalchemy as sa

from alembic import op

revision = "056856e47708"
down_revision = "7e4db8c2a901"
branch_labels = None
depends_on = None

_SCHEMA = "production"
_TARGETS = {
    "ceramic_clean": ("ceramic_membrane_cleans", "ix_ceramic_membrane_cleans_frid"),
    "ceramic_equip": ("ceramic_equipment_logs", "ix_ceramic_equipment_logs_frid"),
    "ceramic_feed": ("ceramic_feeds", "ix_ceramic_feeds_frid"),
    "ceramic_ops": ("ceramic_membrane_ops", "ix_ceramic_membrane_ops_frid"),
    "ceramic_sep": (
        "ceramic_material_separations",
        "ix_ceramic_material_separations_frid",
    ),
    "centrifuge1": ("centrifuge1", "ix_cf1_frid"),
    "centrifuge2": ("centrifuge2", "ix_cf2_frid"),
    "conc1": ("conc1", "ix_c1_frid"),
    "conc2": ("conc2", "ix_c2_frid"),
    "decolor1": ("decolor1", "ix_d1_frid"),
    "dry": ("dry", "ix_dry_frid"),
    "filter1": ("filter1", "ix_f1_frid"),
    "filter2": ("filter2", "ix_f2_frid"),
    "pack": ("pack", "ix_pack_frid"),
    "recrystallize": ("recrystallize", "ix_rx_frid"),
}


def upgrade() -> None:
    op.add_column(
        "production_feishu_configs",
        sa.Column("legacy_snapshot_source_key", sa.String(64)),
        schema=_SCHEMA,
    )
    # Freeze the sole configured source as an attribution candidate. Legacy rows
    # are individually assigned only when their IDs are observed in that source.
    targets = ", ".join(f"'{target}'" for target in _TARGETS)
    op.execute(f"""
        WITH sources AS (
            SELECT DISTINCT sync_target, app_id, bitable_app_token, table_id
            FROM {_SCHEMA}.production_feishu_configs
            WHERE sync_target IN ({targets})
        ), candidates AS (
            SELECT *, count(*) OVER (PARTITION BY sync_target) AS source_count
            FROM sources
        )
        UPDATE {_SCHEMA}.production_feishu_configs AS config
        SET legacy_snapshot_source_key = encode(sha256(convert_to(
            octet_length(convert_to(candidate.app_id, 'UTF8'))::text
            || ':' || candidate.app_id
            || octet_length(convert_to(candidate.bitable_app_token, 'UTF8'))::text
            || ':' || candidate.bitable_app_token
            || octet_length(convert_to(candidate.table_id, 'UTF8'))::text
            || ':' || candidate.table_id,
            'UTF8'
        )), 'hex')
        FROM candidates AS candidate
        WHERE config.sync_target = candidate.sync_target AND candidate.source_count = 1
          AND candidate.app_id <> '' AND candidate.bitable_app_token <> ''
          AND candidate.table_id <> ''
    """)

    for table, old_index in _TARGETS.values():
        op.add_column(
            table, sa.Column("feishu_source_key", sa.String(64)), schema=_SCHEMA
        )
        op.create_index(
            f"uq_{table}_feishu_source_record",
            table,
            ["feishu_source_key", "feishu_record_id"],
            unique=True,
            schema=_SCHEMA,
            postgresql_nulls_not_distinct=True,
            postgresql_where=sa.text("feishu_record_id IS NOT NULL"),
        )
        op.drop_constraint(
            f"{table}_feishu_record_id_key", table, type_="unique", schema=_SCHEMA
        )
        op.drop_index(old_index, table_name=table, schema=_SCHEMA)


def downgrade() -> None:
    for table, _ in _TARGETS.values():
        op.execute(f"""
            DO $$ BEGIN
                IF EXISTS (
                    SELECT 1 FROM {_SCHEMA}.{table} WHERE feishu_record_id IS NOT NULL
                    GROUP BY feishu_record_id HAVING count(*) > 1
                ) THEN
                    RAISE EXCEPTION 'Cannot restore global Feishu IDs for {table}: '
                                    'multiple sources have the same record ID';
                END IF;
            END $$
        """)
    for table, old_index in _TARGETS.values():
        op.create_unique_constraint(
            f"{table}_feishu_record_id_key",
            table,
            ["feishu_record_id"],
            schema=_SCHEMA,
        )
        op.create_index(
            old_index, table, ["feishu_record_id"], unique=True, schema=_SCHEMA
        )
        op.drop_index(
            f"uq_{table}_feishu_source_record", table_name=table, schema=_SCHEMA
        )
        op.drop_column(table, "feishu_source_key", schema=_SCHEMA)
    op.drop_column(
        "production_feishu_configs", "legacy_snapshot_source_key", schema=_SCHEMA
    )
