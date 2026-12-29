"""Small, non-HTTP identity capabilities shared by business modules."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import batched
from typing import Literal
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import decrypt_secret
from app.platform.identity.models import User
from app.platform.identity.repository import FeishuConfigRepository, UserRepository


async def has_current_page_permission(
    db: AsyncSession,
    user: User | None,
    module_code: str,
    permission: Literal["query", "operate"] = "operate",
    sensitive_action: str | None = None,
) -> bool:
    """Check the exact trusted request page; legacy module codes never widen it."""
    from app.platform.identity.data_scope import current_page_key
    from app.platform.identity.page_permissions import PagePermissionService
    from app.platform.identity.page_policy import get_page_definition

    page_key = current_page_key.get()
    definition = get_page_definition(page_key) if page_key else None
    if user is None or definition is None or definition.module_code != module_code:
        return False
    grants = await PagePermissionService().effective_grants(db, user=user)
    return any(
        grant.page_key == page_key
        and permission in grant.permissions
        and (
            sensitive_action is None
            or "operate" in grant.permissions
            and sensitive_action in grant.sensitive_actions
        )
        for grant in grants
    )


@dataclass(frozen=True)
class ActiveUserOption:
    id: UUID
    name: str
    department: str


async def user_display_names(db: AsyncSession, ids: set[UUID]) -> dict[UUID, str]:
    if not ids:
        return {}
    rows = await db.execute(
        select(User.id, User.name).where(User.id.in_(ids), User.is_deleted.is_(False))
    )
    return dict(rows.tuples().all())


async def list_active_user_options(
    db: AsyncSession, *, require_feishu_user_id: bool = False
) -> list[ActiveUserOption]:
    """Minimal assignable identities; no authentication or contact secrets."""
    query = select(User.id, User.name, User.department).where(
        User.status == "active", User.is_deleted.is_(False)
    )
    if require_feishu_user_id:
        query = query.where(User.feishu_user_id.is_not(None), User.feishu_user_id != "")
    rows = await db.execute(query.order_by(User.name, User.id).limit(5000))
    return [
        ActiveUserOption(user_id, name, department or "")
        for user_id, name, department in rows
    ]


@dataclass(frozen=True)
class BoundEmployee(ActiveUserOption):
    employee_no: str
    position: str = ""


@dataclass(frozen=True, repr=False)
class FeishuDirectoryEntry:
    user_id: str
    union_id: str
    name: str
    department: str
    employee_no: str


def _valid_feishu_id(value: str | None) -> bool:
    return bool(value and re.fullmatch(r"[\w-]{1,128}", value))


def _unique_entries(entries: list[FeishuDirectoryEntry]) -> list[FeishuDirectoryEntry]:
    """Reject ambiguous directory bindings, even across department batches."""
    users = Counter(e.user_id for e in entries)
    unions = Counter(e.union_id for e in entries)
    numbers = Counter(e.employee_no for e in entries if e.employee_no)
    return [
        e
        for e in entries
        if _valid_feishu_id(e.user_id)
        and _valid_feishu_id(e.union_id)
        and users[e.user_id] == unions[e.union_id] == 1
        and numbers[e.employee_no] <= 1
        and e.name.strip()
        and len(e.name) <= 100
        and len(e.department) <= 200
        and len(e.employee_no) <= 64
        and "\x00" not in e.name + e.department + e.employee_no
    ]


async def match_directory_employees(
    db: AsyncSession, entries: list[FeishuDirectoryEntry]
) -> tuple[list[BoundEmployee], list[FeishuDirectoryEntry]]:
    bound: list[BoundEmployee] = []
    new: list[FeishuDirectoryEntry] = []
    for batch in batched(_unique_entries(entries), 5000):
        rows = await db.execute(
            select(
                User.id,
                User.name,
                User.department,
                User.employee_no,
                User.position,
                User.feishu_user_id,
                User.feishu_union_id,
                User.status,
                User.is_deleted,
            ).where(
                or_(
                    User.feishu_user_id.in_([e.user_id for e in batch]),
                    User.feishu_union_id.in_([e.union_id for e in batch]),
                    User.employee_no.in_(
                        [e.employee_no for e in batch if e.employee_no]
                    ),
                )
            )
        )
        # Disabled and deleted identities still reserve all their identifiers.
        users: defaultdict[str, set[UUID]] = defaultdict(set)
        unions: defaultdict[str, set[UUID]] = defaultdict(set)
        numbers: defaultdict[str, set[UUID]] = defaultdict(set)
        active: dict[str, tuple[BoundEmployee, str]] = {}
        for uid, name, dept, number, position, user, union, status, deleted in rows:
            if union:
                unions[union].add(uid)
            if number:
                numbers[number].add(uid)
            if user:
                users[user].add(uid)
                if status == "active" and not deleted:
                    active[user] = (
                        BoundEmployee(
                            uid, name, dept or "", number or "", position or ""
                        ),
                        union or "",
                    )
        for entry in batch:
            owners = (
                users[entry.user_id]
                | unions[entry.union_id]
                | numbers[entry.employee_no]
            )
            if not owners:
                new.append(entry)
                continue
            if len(owners) != 1 or entry.user_id not in active:
                continue
            person, local_union = active[entry.user_id]
            if local_union and local_union != entry.union_id:
                continue
            if entry.employee_no and person.employee_no not in ("", entry.employee_no):
                continue
            bound.append(
                BoundEmployee(
                    person.id,
                    person.name or entry.name,
                    person.department or entry.department,
                    person.employee_no or entry.employee_no,
                    person.position,
                )
            )
    return bound, new


async def import_directory_employees(
    db: AsyncSession, entries: list[FeishuDirectoryEntry], actor: UUID
) -> int:
    """Insert basic identities within the authorized caller's transaction."""
    if not entries:
        return 0
    # union_id has no unique index. Serialize concurrent directory imports and
    # recheck all identifiers inside this transaction before inserting.
    await db.execute(select(func.pg_advisory_xact_lock(739214062)))
    _, new = await match_directory_employees(db, entries)
    if not new:
        return 0
    result = await db.scalars(
        insert(User)
        .on_conflict_do_nothing(index_elements=[User.feishu_user_id])
        .returning(User.id),
        [
            {
                "name": e.name,
                "department": e.department or None,
                "feishu_user_id": e.user_id,
                "feishu_union_id": e.union_id,
                "created_by": actor,
                "updated_by": actor,
                "role": "user",
            }
            for e in new
        ],
    )
    return len(result.all())


async def bound_employee_options(
    db: AsyncSession,
    *,
    union_id: str | None = None,
    user_id: str | None = None,
    allow_missing_union: bool = False,
) -> list[BoundEmployee]:
    """Bound employees for internal application forms. This grants no page access."""
    query = select(
        User.id, User.name, User.department, User.employee_no, User.position
    ).where(
        User.status == "active",
        User.is_deleted.is_(False),
        User.feishu_user_id.is_not(None),
        User.feishu_user_id != "",
    )
    if allow_missing_union and _valid_feishu_id(union_id) and _valid_feishu_id(user_id):
        other_owner = (
            select(User.id)
            .where(
                User.feishu_union_id == union_id,
                User.feishu_user_id.is_distinct_from(user_id),
            )
            .correlate(None)
            .exists()
        )
        query = query.where(
            ~other_owner,
            or_(
                User.feishu_union_id == union_id,
                User.feishu_union_id.is_(None),
                User.feishu_union_id == "",
            ),
        )
    elif union_id is not None:
        query = query.where(User.feishu_union_id == union_id)
    if user_id is not None:
        query = query.where(User.feishu_user_id == user_id)
    rows = await db.execute(query.order_by(User.name, User.id))
    return [
        BoundEmployee(uid, name, dept or "", number or "", position or "")
        for uid, name, dept, number, position in rows
    ]


async def active_feishu_recipient(db: AsyncSession, user_id: UUID) -> User | None:
    """Resolve a bound recipient without granting access to any platform page."""
    user = await UserRepository().get_by_id(db, user_id)
    if user is None or user.is_deleted or user.status != "active":
        return None
    return user if user.feishu_user_id and user.feishu_user_id.strip() else None


async def active_user_with_page_permission(
    db: AsyncSession,
    user_id: UUID,
    page_key: str,
    permission: Literal["query", "operate"],
    *,
    required_section: str | None = None,
) -> User | None:
    """Resolve a current actor for non-HTTP business operations."""
    from app.platform.identity.page_permissions import PagePermissionService

    user = await UserRepository().get_by_id(db, user_id)
    if user is None or user.is_deleted or user.status != "active":
        return None
    grants = await PagePermissionService().effective_grants(db, user=user)
    if any(
        grant.page_key == page_key
        and permission in grant.permissions
        and (
            required_section is None
            or user.role == "admin"
            or required_section in (grant.visible_sections or [])
        )
        for grant in grants
    ):
        return user
    return None


async def active_feishu_user_with_page_permission(
    db: AsyncSession,
    *,
    union_id: str | None,
    user_id: str | None,
    page_key: str,
    permission: Literal["query", "operate"],
    required_section: str | None = None,
) -> User | None:
    """Match a module application's sender using enterprise Feishu identities."""
    matches = []
    if union_id:
        matches.append(User.feishu_union_id == union_id)
    if user_id:
        matches.append(User.feishu_user_id == user_id)
    if not matches:
        return None
    ids = list(
        await db.scalars(
            select(User.id).where(User.is_deleted.is_(False), or_(*matches)).limit(2)
        )
    )
    if len(ids) != 1:
        return None
    return await active_user_with_page_permission(
        db, ids[0], page_key, permission, required_section=required_section
    )


async def notification_recipient_for_user(
    db: AsyncSession, user_id: UUID
) -> tuple[str, str] | None:
    """Resolve enterprise identifiers without reusing another app's open_id."""
    user = await UserRepository().get_by_id(db, user_id)
    if user is None or user.is_deleted or user.status != "active":
        return None
    if user.feishu_user_id:
        return user.feishu_user_id, "user_id"
    if user.enterprise_email:
        return user.enterprise_email, "email"
    return None


@dataclass(frozen=True)
class FeishuAppCredentials:
    """Decrypted credentials kept only in the current backend call."""

    app_id: str
    app_secret: str


async def get_platform_feishu_app_credentials(
    db: AsyncSession,
) -> FeishuAppCredentials | None:
    """Resolve explicitly configured platform application credentials only."""
    stored = await FeishuConfigRepository().get_active(db)

    if stored is not None:
        app_id = stored.app_id.strip()
        app_secret = decrypt_secret(stored.encrypted_app_secret)
    else:
        return None

    if not app_id or not app_secret:
        return None
    return FeishuAppCredentials(app_id=app_id, app_secret=app_secret)


async def resolve_feishu_notification_recipient(
    db: AsyncSession, receive_id: str, receive_id_type: str
) -> tuple[str, str] | None:
    """将已知登录应用 open_id 转为企业 user_id，避免跨应用误用 open_id。"""
    if receive_id_type != "open_id":
        return receive_id, receive_id_type
    user = await UserRepository().get_by_feishu_open_id(db, receive_id)
    if user is None:
        # 未匹配平台用户的标识由调用模块负责，可能已属于业务应用。
        return receive_id, receive_id_type
    if user.feishu_user_id:
        return user.feishu_user_id, "user_id"
    if user.enterprise_email:
        return user.enterprise_email, "email"
    return None
