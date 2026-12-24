"""Product boundaries used by both review records and private questions."""

import re
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException

from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from app.modules.production.overview_visibility import PRODUCT_NAMES
from app.modules.production.production_stage_access import (
    DR_EXTRACTION,
    MC_EXTRACTION,
    WORKSHOP_1012,
    WORKSHOP_1021,
    WORKSHOP_STATINS,
)


@dataclass(frozen=True)
class Scope:
    workshop: str
    product: Literal["FA", "MC", "LN", "DR", "LV", "MV", "TY", "FL"]
    stage: Literal["fermentation", "extraction", "premix"]
    page: str | None

    @property
    def key(self) -> tuple[str, str, str]:
        return self.workshop, self.product, self.stage

    @property
    def name(self) -> str:
        return PRODUCT_NAMES[self.product]

    @property
    def site(self) -> str:
        if not self.page:
            return "车间待确认"
        if self.stage == "extraction" and self.product in {"MC", "DR"}:
            return f"201二车间（{self.product}）"
        return f"{self.workshop}车间"

    @property
    def label(self) -> str:
        site = self.site
        area = {"fermentation": "发酵", "extraction": "提炼", "premix": "预混生产"}[
            self.stage
        ]
        return f"{site} · {self.name} · {area}"

    @property
    def batch(self) -> re.Pattern[str]:
        if self.product == "FA":
            return re.compile(r"FA-?[0-9]{4,10}")
        return re.compile(
            rf"{self.product}-?(?:[0-9]{{3}}-)?[0-9]{{3,10}}(?:/[0-9]{{1,10}})?"
        )


FA = Scope("103", "FA", "fermentation", FA_FERMENTATION_PAGE)
SCOPES = (
    Scope("101-2", "MC", "fermentation", WORKSHOP_1012),
    Scope("101-2", "LN", "fermentation", WORKSHOP_1012),
    Scope("102-1", "DR", "fermentation", WORKSHOP_1021),
    FA,
    Scope("103", "LV", "fermentation", WORKSHOP_STATINS),
    Scope("103", "MV", "fermentation", WORKSHOP_STATINS),
    Scope("unassigned", "TY", "fermentation", None),
    Scope("unassigned", "FL", "premix", None),
    Scope("201-2-mc", "MC", "extraction", MC_EXTRACTION),
    Scope("201-3", "DR", "extraction", DR_EXTRACTION),
    Scope("203", "FA", "extraction", FA_EXTRACTION_PAGE),
    # A distinct routing key preserves existing unassigned/TY fermentation URLs.
    Scope("pending-extract", "LN", "extraction", None),
    Scope("pending-extract", "MV", "extraction", None),
    Scope("pending-extract", "LV", "extraction", None),
    Scope("pending-extract", "TY", "extraction", None),
)


def resolve(workshop: str, product: str) -> Scope:
    for scope in SCOPES:
        if (scope.workshop, scope.product) == (workshop, product):
            return scope
    raise HTTPException(404, "未找到该产品或车间的智能分析")
