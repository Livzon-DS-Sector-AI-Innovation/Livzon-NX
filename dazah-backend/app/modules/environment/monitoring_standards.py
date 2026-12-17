"""排放限值。烟气限值只对照基准氧含量 9% 的折算浓度，不对照实测浓度。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DischargeLimit:
    text: str
    detail: str = ""
    low: float | None = None
    high: float | None = None


DISCHARGE_LIMITS: dict[str, DischargeLimit] = {
    "w00000": DischargeLimit("≤312.5", "日排放 7500 m³", high=312.5),
    "w21003": DischargeLimit("≤25", high=25),
    "w01018": DischargeLimit("≤200", high=200),
    "w01001": DischargeLimit("6～9", low=6, high=9),
    "ZSa21002": DischargeLimit("≤200", "基准氧含量 9%", high=200),
    "ZSa21026": DischargeLimit("≤200", "基准氧含量 9%", high=200),
    "ZSa34013": DischargeLimit("≤30", "基准氧含量 9%", high=30),
    "a24088": DischargeLimit("≤60", high=60),
}


def breach_text(
    code: str, value: float, *, station_name: str, factor_name: str
) -> str | None:
    limit = DISCHARGE_LIMITS.get(code)
    if limit is None:
        return None
    shown = _fmt(value)
    if limit.low is not None and value < limit.low:
        return f"{station_name}的{factor_name}为{shown}，低于标准{limit.text}"
    if limit.high is not None and value > limit.high:
        return f"{station_name}的{factor_name}为{shown}，超过标准{limit.text}"
    return None


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")
