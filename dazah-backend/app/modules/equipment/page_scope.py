"""Authorize equipment records using the workshop codes on the page grant."""

from app.core.exceptions import ForbiddenException
from app.platform.identity.data_scope import current_page_visible_sections


def require_workshop(workshop: str | None) -> None:
    allowed = current_page_visible_sections.get()
    if allowed is not None and (workshop is None or workshop not in allowed):
        raise ForbiddenException("当前页面无权访问该车间的数据")


def scoped_workshops(workshops: list[str] | None) -> list[str] | None:
    allowed = current_page_visible_sections.get()
    if allowed is None:
        return workshops
    if not allowed or (workshops and not set(workshops).issubset(allowed)):
        raise ForbiddenException("当前页面无权访问该车间的数据")
    return workshops if workshops else allowed
