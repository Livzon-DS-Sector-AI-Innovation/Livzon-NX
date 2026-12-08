"""Resolve browser hints against the current user's live page grants."""

import re
from collections.abc import Mapping
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import (
    FRONTEND_CONCRETE_PAGE_TEMPLATES,
    PAGE_ROUTE_ALIASES,
    REVIEWED_ROUTE_ALIASES,
    get_page_definition,
    page_key_for_route,
)

from .schemas import AgentPageContext

FILTER_KEYS = frozenset(
    {
        "keyword",
        "status",
        "page",
        "page_size",
        "date_from",
        "date_to",
        "department_id",
        "product_id",
        "year",
        "month",
        "dataset",
    }
)
_DYNAMIC_ROUTES = tuple(
    re.compile("/".join(
        r"[^/]+" if segment.startswith("[") else re.escape(segment)
        for segment in template.split("/")
    ))
    for template in FRONTEND_CONCRETE_PAGE_TEMPLATES | REVIEWED_ROUTE_ALIASES.keys()
    if "[" in template and "..." not in template
)
_CREDENTIAL = re.compile(
    r"\b(?:api[ _-]?key|(?:access|refresh|session)[ _-]?token|authorization|"
    r"password|cookie|(?:app|client)[ _-]?secret|(?:private|secret)[ _-]?key)\b|"
    r"密钥|密码|令牌|凭据|"
    r"\bBearer\s+\S+|\b(?:sk-[\w-]{16,}|eyJ[\w-]{8,}\.[\w-]+\.[\w-]+)\b",
    re.IGNORECASE,
)


class VisiblePageAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=100)
    disabled: bool
    selected: bool


class VisiblePageChart(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=100)
    data: str = Field(min_length=1, max_length=1800)
    truncated: bool


class BrowserPageSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str = Field(max_length=3600)
    actions: list[VisiblePageAction] | None = Field(default=None, max_length=24)
    charts: list[VisiblePageChart] | None = Field(default=None, max_length=8)
    truncated: bool


def _visible_data(value: str) -> str:
    return "\n".join(
        line for line in value.splitlines() if not _CREDENTIAL.search(line)
    ).strip()


def read_browser_snapshot(hint: object) -> BrowserPageSnapshot | None:
    if not isinstance(hint, Mapping):
        return None
    route = hint.get("route_path")
    if (
        not isinstance(route, str) or len(route) > 300
        or "settings" in unquote(route).split("/")
    ):
        return None
    try:
        snapshot = BrowserPageSnapshot.model_validate(hint.get("snapshot"))
    except ValidationError:
        return None
    snapshot.text = _visible_data(snapshot.text)
    if snapshot.actions is not None:
        snapshot.actions = [
            action for action in snapshot.actions
            if not _CREDENTIAL.search(action.label)
        ]
    if snapshot.charts is not None:
        snapshot.charts = [
            chart.model_copy(update={"data": data})
            for chart in snapshot.charts if not _CREDENTIAL.search(chart.title)
            and (data := _visible_data(chart.data))
        ]
    return snapshot if snapshot.text or snapshot.actions or snapshot.charts else None


async def resolve_page_context(
    db: AsyncSession,
    *,
    user: User,
    hint: object,
) -> AgentPageContext | None:
    if not isinstance(hint, Mapping):
        return None
    route = hint.get("route_path")
    if not isinstance(route, str) or len(route) > 300:
        return None
    route = unquote(route).rstrip("/") or "/"
    if (
        not route.startswith("/") or "//" in route
        or re.search(r"[?#\\%\x00-\x20]", route)
        or {".", ".."}.intersection(route.split("/"))
        or route.split("/")[1] in {"system", "settings"}
    ):
        return None
    page_key = page_key_for_route(route)
    page = get_page_definition(page_key) if page_key else None
    if (
        page is None
        or page.page_key.startswith("system:")
        or not (
            route == page.route_path.rstrip("/")
            or route in PAGE_ROUTE_ALIASES
            or route in REVIEWED_ROUTE_ALIASES
            or any(pattern.fullmatch(route) for pattern in _DYNAMIC_ROUTES)
        )
    ):
        return None
    grants = await PagePermissionService().effective_grants(db, user=user)
    if not any(
        grant.page_key == page.page_key and "query" in grant.permissions
        for grant in grants
    ):
        return None
    raw_filters = hint.get("filters")
    filters = (
        {
            key: value
            for key, value in raw_filters.items()
            if key in FILTER_KEYS and isinstance(value, str) and len(value) <= 200
            and not _CREDENTIAL.search(value)
        }
        if isinstance(raw_filters, Mapping)
        else {}
    )
    return AgentPageContext(
        page_key=page.page_key,
        page_name=page.page_name,
        module_code=page.module_code,
        route_path=route,
        filters=filters,
    )


async def page_context_for_prompt(
    db: AsyncSession, *, user: User, hint: object,
) -> dict[str, JsonValue] | None:
    page = await resolve_page_context(db, user=user, hint=hint)
    if page is None:
        return None
    context: dict[str, JsonValue] = page.model_dump(mode="json")
    if snapshot := read_browser_snapshot(hint):
        context["snapshot"] = snapshot.model_dump(mode="json", exclude_none=True)
    return context
