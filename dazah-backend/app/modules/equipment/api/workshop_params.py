"""设备 HTTP 入口统一校验车间编码，在授权和业务查询前识别旧 MC 链接。"""

from typing import Annotated

from fastapi import Form, Query
from pydantic import AfterValidator

from app.modules.equipment.schemas.workshop import WORKSHOP_CODE_PATTERN
from app.modules.equipment.workshop_codes import canonical_workshop

_PATTERN = WORKSHOP_CODE_PATTERN.pattern
_DESCRIPTION = "车间代码（如 101-1 / dlz）"
_RESOLVE = AfterValidator(canonical_workshop)
_RESOLVE_OPTIONAL = AfterValidator(
    lambda code: canonical_workshop(code) if code is not None else None
)

# Query/Form 与转换器须在同一 Annotated 内，确保 FastAPI 保留格式校验和转换。
WorkshopQuery = Annotated[
    str, Query(pattern=_PATTERN, description=_DESCRIPTION), _RESOLVE
]
OptionalWorkshopQuery = Annotated[
    str | None, Query(pattern=_PATTERN, description=_DESCRIPTION), _RESOLVE_OPTIONAL
]
CrossWorkshopQuery = Annotated[
    str | None,
    Query(pattern=_PATTERN, description="车间代码；缺省跨车间查询"),
    _RESOLVE_OPTIONAL,
]
CostWorkshopQuery = Annotated[
    str | None, Query(pattern=_PATTERN, description="车间代码"), _RESOLVE_OPTIONAL
]
QrWorkshopQuery = Annotated[
    str,
    Query(pattern=_PATTERN, description="车间代码（必填，如 101-1 / dlz）"),
    _RESOLVE,
]
ImportWorkshopForm = Annotated[
    str | None, Form(pattern=_PATTERN, description="归属车间代码"), _RESOLVE_OPTIONAL
]
DowntimeWorkshopQuery = Annotated[str, Query(min_length=1, max_length=10), _RESOLVE]
OptionalDowntimeWorkshopQuery = Annotated[
    str | None, Query(max_length=10), _RESOLVE_OPTIONAL
]
