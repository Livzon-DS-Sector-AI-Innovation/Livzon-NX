"""Display names and corrected units for pollution-source factor codes.

The upstream platform's unit field is not reliable. Pages use this table.
Unknown codes keep the platform name and an empty unit.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FactorDisplay:
    name: str
    unit: str


FACTORS: dict[str, FactorDisplay] = {
    "a00000": FactorDisplay("废气流量", "m³/h"),
    "a01011": FactorDisplay("烟气流速", "m/s"),
    "a01012": FactorDisplay("烟气温度", "℃"),
    "a01013": FactorDisplay("烟气压力", "kPa"),
    "a01014": FactorDisplay("烟气湿度", "%"),
    "a01016": FactorDisplay("烟道截面积", "m²"),
    "a05002": FactorDisplay("甲烷", "mg/m³"),
    "a19001": FactorDisplay("氧含量", "%"),
    "a21002": FactorDisplay("氮氧化物", "mg/m³"),
    "a21003": FactorDisplay("一氧化氮", "mg/m³"),
    "a21026": FactorDisplay("二氧化硫", "mg/m³"),
    "a24087": FactorDisplay("碳氢化合物(含非甲烷总烃)", "mg/m³"),
    "a24088": FactorDisplay("非甲烷总烃", "mg/m³"),
    "a34013": FactorDisplay("烟尘", "mg/m³"),
    "ZSa21002": FactorDisplay("氮氧化物折算", "mg/m³"),
    "ZSa21026": FactorDisplay("二氧化硫折算", "mg/m³"),
    "ZSa34013": FactorDisplay("烟尘折算", "mg/m³"),
    "w00000": FactorDisplay("废水流量", "m³/h"),
    "w01001": FactorDisplay("pH", "无量纲"),
    "w01018": FactorDisplay("化学需氧量", "mg/L"),
    "w21003": FactorDisplay("氨氮", "mg/L"),
}

FLAG_LABELS: dict[str, str] = {
    "N": "正常",
    "F": "停运",
    "M": "维护",
    "D": "故障",
    "C": "校准",
    "T": "超限",
}


def factor_display(code: str, platform_name: str) -> FactorDisplay:
    known = FACTORS.get(code)
    if known is not None:
        return known
    return FactorDisplay(platform_name or code, "")


def flag_label(flag: str) -> str:
    return FLAG_LABELS.get(flag, flag)
