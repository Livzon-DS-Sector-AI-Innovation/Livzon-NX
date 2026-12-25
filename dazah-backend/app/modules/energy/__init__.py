"""Avoid importing HTTP routes in the numeric report child."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import APIRouter

__all__ = ["router"]


def __getattr__(name: str) -> "APIRouter":
    if name != "router":
        raise AttributeError(name)
    from app.modules.energy.api import router

    return router
