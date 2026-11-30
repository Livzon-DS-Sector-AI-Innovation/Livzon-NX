"""Store graph checkpoints under the same fencing lock as run transitions."""

from collections.abc import AsyncIterator, Sequence
from typing import TypedDict, cast
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from pydantic import JsonValue
from sqlalchemy.orm.attributes import flag_modified

from app.core.database import async_session_factory

from .runtime_store import locked_lease


class Snapshot(TypedDict):
    parent: str | None
    checkpoint: list[str]
    metadata: list[str]


class CheckpointData(TypedDict):
    snapshots: dict[str, Snapshot]
    writes: dict[str, dict[str, tuple[str, str, list[str]]]]


class RunCheckpointSaver(BaseCheckpointSaver[int]):
    """A per-Run saver for the single-namespace, non-delta v1 graph."""

    def __init__(self, run_id: UUID, fence: int) -> None:
        super().__init__()
        self.run_id = run_id
        self.fence = fence

    def _pack(self, value: object) -> list[str]:
        codec, serialized = self.serde.dumps_typed(value)
        return [codec, serialized.hex()]

    def _unpack(self, data: list[str]) -> object:
        return self.serde.loads_typed((data[0], bytes.fromhex(data[1])))

    def _config(self, checkpoint_id: str) -> RunnableConfig:
        return {
            "configurable": {
                "thread_id": str(self.run_id),
                "checkpoint_ns": "",
                "checkpoint_id": checkpoint_id,
            }
        }

    def _checked_id(self, config: RunnableConfig) -> str | None:
        values = config.get("configurable", {})
        if values.get("thread_id") != str(self.run_id) or values.get("checkpoint_ns"):
            raise ValueError("Unexpected Agent checkpoint scope")
        return get_checkpoint_id(config)

    def _tuple(self, state: CheckpointData, checkpoint_id: str) -> CheckpointTuple:
        data = state["snapshots"][checkpoint_id]
        parent = data["parent"]
        return CheckpointTuple(
            self._config(checkpoint_id),
            cast(Checkpoint, self._unpack(data["checkpoint"])),
            cast(CheckpointMetadata, self._unpack(data["metadata"])),
            self._config(parent) if parent else None,
            [
                (task, channel, self._unpack(value))
                for task, channel, value in state["writes"]
                .get(checkpoint_id, {})
                .values()
            ],
        )

    async def _load(self) -> CheckpointData:
        async with async_session_factory() as db:
            run = await locked_lease(db, self.run_id, self.fence)
            return cast(
                CheckpointData, run.checkpoint or {"snapshots": {}, "writes": {}}
            )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        checkpoint_id = self._checked_id(config)
        data = await self._load()
        if checkpoint_id is None and data["snapshots"]:
            checkpoint_id = max(data["snapshots"])
        if checkpoint_id is None or checkpoint_id not in data["snapshots"]:
            return None
        return self._tuple(data, checkpoint_id)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, object] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        only = self._checked_id(config) if config else None
        ceiling = self._checked_id(before) if before else None
        data = await self._load()
        for checkpoint_id in sorted(data["snapshots"], reverse=True):
            if (only and checkpoint_id != only) or (
                ceiling and checkpoint_id >= ceiling
            ):
                continue
            entry = self._tuple(data, checkpoint_id)
            if filter and any(
                entry.metadata.get(key) != val for key, val in filter.items()
            ):
                continue
            if limit is not None:
                if limit <= 0:
                    return
                limit -= 1
            yield entry

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        parent = self._checked_id(config)
        async with async_session_factory() as db, db.begin():
            run = await locked_lease(db, self.run_id, self.fence)
            data = cast(
                CheckpointData, run.checkpoint or {"snapshots": {}, "writes": {}}
            )
            data["snapshots"][checkpoint["id"]] = {
                "parent": parent,
                "checkpoint": self._pack(checkpoint),
                "metadata": self._pack(get_checkpoint_metadata(config, metadata)),
            }
            run.checkpoint = cast(dict[str, JsonValue], dict(data))
            flag_modified(run, "checkpoint")
        return self._config(checkpoint["id"])

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, object]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        checkpoint_id = self._checked_id(config)
        if checkpoint_id is None:
            raise ValueError("Missing Agent checkpoint ID")
        async with async_session_factory() as db, db.begin():
            run = await locked_lease(db, self.run_id, self.fence)
            data = cast(
                CheckpointData, run.checkpoint or {"snapshots": {}, "writes": {}}
            )
            stored_writes = data["writes"].setdefault(checkpoint_id, {})
            for index, (channel, value) in enumerate(writes):
                entry_index = WRITES_IDX_MAP.get(channel, index)
                key = f"{task_id}:{entry_index}"
                if entry_index < 0 or key not in stored_writes:
                    stored_writes[key] = (task_id, channel, self._pack(value))
            run.checkpoint = cast(dict[str, JsonValue], dict(data))
            flag_modified(run, "checkpoint")
