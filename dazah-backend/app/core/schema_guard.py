"""Fail fast when the database schema is behind the application code."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

_ROOT = Path(__file__).resolve().parents[2]
_prefetched: tuple[dict[Path, bytes], set[str]] | None = None


def _migration_sources() -> dict[Path, bytes]:
    paths = [_ROOT / "alembic.ini", *(_ROOT / "alembic" / "versions").rglob("*.py")]
    with ThreadPoolExecutor(max_workers=12) as pool:
        return dict(zip(paths, pool.map(Path.read_bytes, paths), strict=True))


def prefetch_development_heads() -> None:
    """Overlap the mounted revision scan with one dev worker's API import."""
    global _prefetched
    config = Config(str(_ROOT / "alembic.ini"))
    if config.get_main_option("version_locations") != "alembic/versions":
        return
    sources = _migration_sources()
    _prefetched = sources, expected_alembic_heads()


def _startup_heads() -> set[str]:
    global _prefetched
    prepared, _prefetched = _prefetched, None
    if prepared is not None and prepared[0] == _migration_sources():
        return prepared[1]
    return expected_alembic_heads()


def expected_alembic_heads() -> set[str]:
    config = Config(str(_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_ROOT / "alembic"))
    return set(ScriptDirectory.from_config(config).get_heads())


async def assert_database_schema_current(session: AsyncSession) -> None:
    try:
        result = await session.execute(text("SELECT version_num FROM alembic_version"))
    except ProgrammingError as exc:
        raise RuntimeError(
            "数据库尚未完成 Alembic 初始化，服务已停止启动。"
            "请在确认目标数据库后执行 `uv run alembic upgrade head`。"
        ) from exc
    current = set(result.scalars().all())
    expected = _startup_heads()
    if current == expected:
        return
    raise RuntimeError(
        "数据库结构版本落后，服务已停止启动以避免运行时 500。"
        f"当前版本：{', '.join(sorted(current)) or '未初始化'}；"
        f"应用版本：{', '.join(sorted(expected))}。"
        "请在确认目标数据库后执行 `uv run alembic upgrade head`。"
    )
