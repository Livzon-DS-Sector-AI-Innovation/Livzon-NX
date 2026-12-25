"""Keep HTTP route construction out of background listener processes."""

from typing import TYPE_CHECKING

# EhsChange resolves its applicant by the fully qualified User mapper name.
import app.platform.identity.models  # noqa: F401

if TYPE_CHECKING:
    from fastapi import APIRouter

__all__ = ["router"]


def __getattr__(name: str) -> "APIRouter":
    if name != "router":
        raise AttributeError(name)
    from app.modules.safety.api import router

    return router
