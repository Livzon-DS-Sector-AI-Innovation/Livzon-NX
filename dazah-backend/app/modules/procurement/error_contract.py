"""Public failures for procurement imports and approval actions."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from app.core.exceptions import AppException


class ProcurementErrorCode(StrEnum):
    INVALID_TABLE = "PROCUREMENT_IMPORT_TABLE_INVALID"
    ITEMS_MISSING = "PROCUREMENT_SUBMIT_ITEMS_MISSING"
    AMOUNT_MISMATCH = "PROCUREMENT_SUBMIT_AMOUNT_MISMATCH"
    APPROVAL_ALREADY_SIGNED = "PROCUREMENT_APPROVAL_ALREADY_SIGNED"
    APPROVAL_STALE = "PROCUREMENT_APPROVAL_STALE"
    HARDWARE_PLAN_UNRECOGNIZED = "PROCUREMENT_HARDWARE_PLAN_UNRECOGNIZED"
    HARDWARE_PLAN_AI_UNAVAILABLE = "PROCUREMENT_HARDWARE_PLAN_AI_UNAVAILABLE"
    HARDWARE_STOCK_NOT_SYNCED = "PROCUREMENT_HARDWARE_STOCK_NOT_SYNCED"
    PRICE_IMPORT_AI_UNAVAILABLE = "PROCUREMENT_PRICE_IMPORT_AI_UNAVAILABLE"


class ProcurementErrorDetail(BaseModel):
    error_code: ProcurementErrorCode


class ProcurementErrorResponse(BaseModel):
    code: int
    message: str
    detail: ProcurementErrorDetail | str | None = None


class ProcurementOperationError(ValueError):
    def __init__(
        self, status: int, message: str, code: ProcurementErrorCode | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code

    def as_http_error(self) -> AppException:
        detail = {"error_code": self.code.value} if self.code else None
        return AppException(self.status, str(self), detail=detail)


def procurement_error_response(
    *codes: ProcurementErrorCode, description: str = "请求校验失败"
) -> dict[str, Any]:
    return {
        "model": ProcurementErrorResponse,
        "description": f"{description}。业务错误码：{', '.join(codes)}",
    }
