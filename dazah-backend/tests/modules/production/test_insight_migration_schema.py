from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB

from app.modules.production.insight_models import ProductionInsight


async def test_deployed_insight_schema_enforces_scoped_versions(db_session):
    table = ProductionInsight.__table__
    scope = {"schema": table.schema, "table_name": table.name}

    def check(connection):
        inspector = inspect(connection)
        columns = {col["name"]: col for col in inspector.get_columns(**scope)}
        assert set(columns) == set(table.columns.keys())
        assert isinstance(columns["snapshot"]["type"], JSONB)
        assert {name for name, col in columns.items() if col["nullable"]} == {
            "created_by",
            "updated_by",
        }
        checks = {row["name"] for row in inspector.get_check_constraints(**scope)}
        assert {
            "ck_insight_revision",
            "ck_insight_state",
            "ck_insight_source",
        } <= checks
        indexes = {row["name"]: row for row in inspector.get_indexes(**scope)}
        unique = indexes["ux_insight_scope_digest"]
        assert unique["unique"]
        assert unique["column_names"] == ["workshop", "product", "stage", "digest"]
        assert "is_deleted" in unique["dialect_options"]["postgresql_where"]
        assert indexes["ix_insight_scope_state"]["column_names"] == [
            "workshop",
            "product",
            "stage",
            "state",
            "updated_at",
        ]
        for fk in inspector.get_foreign_keys(**scope):
            assert (fk["referred_schema"], fk["referred_table"]) == (
                "identity",
                "users",
            )

    connection = await db_session.connection()
    await connection.run_sync(check)


async def test_personal_dialogue_tables_match_orm_and_owner_constraints(db_session):
    from app.modules.production.insight_models import FaInquiryThread, FaInquiryTurn

    def check(connection):
        inspector = inspect(connection)
        for model, payload, rule in (
            (FaInquiryThread, "sources", "ck_fa_inquiry_revision"),
            (FaInquiryTurn, "answer", "ck_fa_inquiry_sequence"),
        ):
            table = model.__table__
            scope = {"schema": table.schema, "table_name": table.name}
            columns = {col["name"]: col for col in inspector.get_columns(**scope)}
            assert set(columns) == set(table.columns.keys())
            assert isinstance(columns[payload]["type"], JSONB)
            assert {name for name, col in columns.items() if col["nullable"]} == {
                "created_by",
                "updated_by",
            }
            assert rule in {r["name"] for r in inspector.get_check_constraints(**scope)}
            keys = {
                key["constrained_columns"][0]: key["referred_table"]
                for key in inspector.get_foreign_keys(**scope)
            }
            if model is FaInquiryThread:
                assert keys["owner_id"] == "users"
                assert any(
                    r["column_names"] == ["owner_id", "updated_at"]
                    and "is_deleted" in r["dialect_options"]["postgresql_where"]
                    for r in inspector.get_indexes(**scope)
                )
            else:
                assert keys["thread_id"] == "fa_inquiry_threads"
                assert any(
                    r["column_names"] == ["thread_id", "sequence"]
                    for r in inspector.get_unique_constraints(**scope)
                )

    await (await db_session.connection()).run_sync(check)
