"""迁移后只读核对新表，无需降级或修改现场配置。"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from app.modules.production.models import YieldCardEvent


def test_yield_history_migration_in_chain():
    config = Config()
    config.set_main_option(
        "script_location", str(Path(__file__).resolve().parents[3] / "alembic")
    )
    scripts = ScriptDirectory.from_config(config)
    migration = scripts.get_revision("9c4e7a2d61bf")
    assert migration and migration.down_revision == "8b3c2ea5d714"
    assert any(rev.revision == migration.revision for rev in scripts.walk_revisions())


async def test_yield_card_schema_matches_orm(db_session):
    table = YieldCardEvent.__table__

    def verify(conn):
        inspector = inspect(conn)

        def get(method):
            return method(table.name, schema=table.schema)

        columns = {c["name"]: c for c in get(inspector.get_columns)}
        assert set(columns) == set(table.c.keys())
        for col in table.columns:
            actual = columns[col.name]
            assert actual["nullable"] == col.nullable
            assert col.type.compile(dialect=conn.dialect) == actual["type"].compile(
                dialect=conn.dialect
            )
            assert bool(actual["default"]) == (col.server_default is not None)
        assert get(inspector.get_pk_constraint)["constrained_columns"] == ["id"]
        indices = {i["name"]: i["column_names"] for i in get(inspector.get_indexes)}
        for index in table.indexes:
            assert indices[index.name] == [col.name for col in index.columns]
        assert {
            (tuple(f["constrained_columns"]), f["referred_schema"], f["referred_table"])
            for f in get(inspector.get_foreign_keys)
        } == {
            (("created_by",), "identity", "users"),
            (("updated_by",), "identity", "users"),
        }

    await (await db_session.connection()).run_sync(verify)
