from typing import Literal

from pydantic import BaseModel, Field


class MonitoringStationOut(BaseModel):
    mn: str
    name: str
    pollute_type: str
    pollute_type_name: str
    oper_state: int
    oper_state_name: str
    is_online: bool
    latest_data_time: str | None = None
    last_sync_at: str | None = None
    last_failure_reason: str = ""


class FactorColumnOut(BaseModel):
    code: str
    name: str
    unit: str


class ReadingValueOut(BaseModel):
    value: float | None = None
    flag: str = ""
    flag_label: str = ""


class ReadingRowOut(BaseModel):
    data_time: str
    values: dict[str, ReadingValueOut]


class MonitoringReadingsOut(BaseModel):
    mn: str
    station_name: str
    is_online: bool
    granularity: Literal["realtime", "minute", "hour", "day"]
    columns: list[FactorColumnOut]
    rows: list[ReadingRowOut] = Field(default_factory=list)
    data_as_of: str | None = None
