from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import ProgrammingError

from app.core import schema_guard


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [False, True])
async def test_prefetch_validates_source_and_still_checks_database(
    monkeypatch, tmp_path, changed
):
    versions = tmp_path / "alembic" / "versions"
    versions.mkdir(parents=True)
    (tmp_path / "alembic.ini").write_text(
        "[alembic]\nversion_locations = alembic/versions"
    )
    script = versions / "one.py"
    script.write_text("head-1")
    monkeypatch.setattr(schema_guard, "_ROOT", tmp_path)
    monkeypatch.setattr(schema_guard, "_prefetched", None)
    read_heads = MagicMock(side_effect=lambda: {script.read_text()})
    monkeypatch.setattr(schema_guard, "expected_alembic_heads", read_heads)
    schema_guard.prefetch_development_heads()
    if changed:
        script.write_text("head-2")
    result = MagicMock()
    result.scalars.return_value.all.return_value = ["head-1"]
    session = AsyncMock()
    session.execute.return_value = result
    if changed:
        with pytest.raises(RuntimeError, match="alembic upgrade head"):
            await schema_guard.assert_database_schema_current(session)
    else:
        await schema_guard.assert_database_schema_current(session)
    assert read_heads.call_count == 1 + int(changed)
    session.execute.assert_awaited_once()
    assert schema_guard._prefetched is None


@pytest.mark.asyncio
async def test_schema_guard_accepts_current_database(monkeypatch) -> None:
    monkeypatch.setattr(schema_guard, "expected_alembic_heads", lambda: {"head-2"})
    result = MagicMock()
    result.scalars.return_value.all.return_value = ["head-2"]
    session = AsyncMock()
    session.execute.return_value = result

    await schema_guard.assert_database_schema_current(session)


@pytest.mark.asyncio
async def test_schema_guard_explains_required_migration(monkeypatch) -> None:
    monkeypatch.setattr(schema_guard, "expected_alembic_heads", lambda: {"head-2"})
    result = MagicMock()
    result.scalars.return_value.all.return_value = ["head-1"]
    session = AsyncMock()
    session.execute.return_value = result

    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        await schema_guard.assert_database_schema_current(session)


@pytest.mark.asyncio
async def test_schema_guard_explains_uninitialized_database() -> None:
    session = AsyncMock()
    session.execute.side_effect = ProgrammingError("statement", {}, Exception())

    with pytest.raises(RuntimeError, match="Alembic 初始化"):
        await schema_guard.assert_database_schema_current(session)
