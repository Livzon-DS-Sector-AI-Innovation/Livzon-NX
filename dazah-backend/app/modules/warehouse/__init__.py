"""Keep HTTP route construction out of background listener processes."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import APIRouter

__all__ = ["router"]


def __getattr__(name: str) -> "APIRouter":
    if name != "router":
        raise AttributeError(name)
    from app.modules.warehouse.api import router

    return router
