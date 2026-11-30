"""培训资料历史列表（找回资料）回归测试.

覆盖：本人只见本人创建的会话、超管见全部（含 created_by 为空的历史行）、
软删会话不出现、题目关键字过滤、已保存资料类型与已入台账标记、分页，
以及 drafts 路由不被 `{session_id}` 当成 UUID 解析。
"""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.response import error_response
from app.modules.hr import api
from app.modules.hr.models import TrainingDocument, TrainingLedger, TrainingSession
from app.platform.identity.deps import get_current_user, require_module_view
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import api_binding_for_route
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput

SIGN_IN = "hr:training:sign-in-sheet"
DRAFTS = "/api/v1/hr/training-sessions/drafts"


def _app(db, user) -> FastAPI:
    app = FastAPI()
    app.include_router(
        api.router,
        prefix="/api/v1/hr",
        dependencies=[Depends(require_module_view("hr"))],
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="all"
    )

    @app.exception_handler(AppException)
    async def app_error(request: Request, exc: AppException) -> JSONResponse:
        return error_response(exc.message, exc.detail_msg, exc.status_code)

    return app


@pytest.fixture
async def draft_scope(db_session, monkeypatch):
    """两个普通用户 + 培训资料页授权；超管判定默认 False，用例内按需改写."""
    suffix = uuid4().hex[:10]
    alice = User(
        name="资料创建人甲",
        username=f"draft-a-{suffix}",
        role="user",
        status="active",
        auth_source="local",
    )
    bob = User(
        name="资料创建人乙",
        username=f"draft-b-{suffix}",
        role="user",
        status="active",
        auth_source="local",
    )
    db_session.add_all([alice, bob])
    await db_session.flush()
    grant = EffectivePageGrantOut(
        page_key=SIGN_IN,
        module_code="hr",
        permissions=["access", "query", "operate"],
        sensitive_actions=[],
        data_scope=PageDataScopeInput(scope_type="all", department_ids=[]),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    super_flag = SimpleNamespace(value=False)
    monkeypatch.setattr(
        api,
        "_is_super_admin_user",
        AsyncMock(side_effect=lambda db, user: super_flag.value),
    )
    return _app(db_session, alice), alice, bob, super_flag


async def _seed_session(
    db,
    *,
    owner: User | None,
    topic: str,
    updated_at: datetime,
    employees: list[str] | None = None,
) -> TrainingSession:
    sess = TrainingSession(
        training_level="公司级",
        plan_year=2026,
        topic=topic,
        training_date=date(2026, 11, 20),
        time_start="09:00",
        time_end="11:00",
        instructor="王讲师",
        employee_names=employees,
        employee_dept_map={n: "101一车间" for n in (employees or [])},
        created_by=owner.id if owner else None,
        updated_by=owner.id if owner else None,
    )
    db.add(sess)
    await db.flush()
    sess.updated_at = updated_at
    await db.flush()
    return sess


async def _seed_doc(db, session: TrainingSession, doc_type: str) -> None:
    db.add(
        TrainingDocument(
            session_id=session.id,
            doc_type=doc_type,
            title="草稿",
            payload={"k": "v"},
        )
    )
    await db.flush()


@pytest.fixture
def topic_prefix() -> str:
    """每个用例唯一的话题前缀：测试库是共享的，其他用例可能留下未回滚的会话，
    断言只能针对本用例造的数据，不能假设"库里只有这些"。"""
    return f"草稿回归-{uuid4().hex[:8]}"


@pytest.mark.asyncio
async def test_ordinary_user_only_sees_own_sessions(
    db_session, draft_scope, topic_prefix
):
    """非超管只看到本人创建的会话；他人的与 created_by 为空的历史行都不可见."""
    app, alice, bob, _ = draft_scope
    base = datetime(2026, 11, 1, tzinfo=UTC)
    mine = f"{topic_prefix}-甲的资料"
    theirs = f"{topic_prefix}-乙的资料"
    unowned = f"{topic_prefix}-历史无主资料"
    await _seed_session(db_session, owner=alice, topic=mine, updated_at=base)
    await _seed_session(db_session, owner=bob, topic=theirs, updated_at=base)
    await _seed_session(db_session, owner=None, topic=unowned, updated_at=base)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(
            DRAFTS,
            params={"keyword": topic_prefix},
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
    assert resp.status_code == 200, resp.text
    topics = [row["topic"] for row in resp.json()["data"]]
    assert topics == [mine]
    assert resp.json()["meta"]["total"] == 1


@pytest.mark.asyncio
async def test_super_admin_sees_all_sessions_including_unowned(
    db_session, draft_scope, topic_prefix
):
    """超管可见全部会话，含 created_by 为空的历史行，并带创建人姓名."""
    app, alice, bob, super_flag = draft_scope
    super_flag.value = True
    base = datetime(2026, 11, 1, tzinfo=UTC)
    mine = f"{topic_prefix}-甲的资料"
    theirs = f"{topic_prefix}-乙的资料"
    unowned = f"{topic_prefix}-历史无主资料"
    await _seed_session(db_session, owner=alice, topic=mine, updated_at=base)
    await _seed_session(db_session, owner=bob, topic=theirs, updated_at=base)
    await _seed_session(db_session, owner=None, topic=unowned, updated_at=base)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(
            DRAFTS,
            params={"keyword": topic_prefix},
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
    assert resp.status_code == 200, resp.text
    rows = {row["topic"]: row for row in resp.json()["data"]}
    assert set(rows) == {mine, theirs, unowned}
    assert rows[mine]["created_by_name"] == "资料创建人甲"
    assert rows[theirs]["created_by_name"] == "资料创建人乙"
    assert rows[unowned]["created_by_name"] is None
    assert resp.json()["meta"]["total"] == 3


@pytest.mark.asyncio
async def test_drafts_marks_doc_types_ledger_state_and_excludes_deleted(
    db_session, draft_scope
):
    """条目带已保存资料类型、是否含签到表、是否已入台账；软删会话不出现."""
    app, alice, _, _ = draft_scope
    base = datetime(2026, 11, 1, tzinfo=UTC)
    full = await _seed_session(
        db_session,
        owner=alice,
        topic="完整资料",
        updated_at=base,
        employees=["张三", "李四"],
    )
    await _seed_doc(db_session, full, "sign_in")
    await _seed_doc(db_session, full, "oral_exam")
    exam_only = await _seed_session(
        db_session, owner=alice, topic="仅口试卷", updated_at=base
    )
    await _seed_doc(db_session, exam_only, "oral_exam")
    archived = await _seed_session(
        db_session, owner=alice, topic="已入台账", updated_at=base
    )
    await _seed_doc(db_session, archived, "sign_in")
    db_session.add(
        TrainingLedger(
            session_id=archived.id,
            ledger_department="101一车间",
            training_date=date(2026, 11, 20),
            training_subject="已入台账",
            source_id=f"draft-test-{uuid4().hex[:8]}",
        )
    )
    await db_session.flush()
    deleted = await _seed_session(
        db_session, owner=alice, topic="已删除会话", updated_at=base
    )
    deleted.is_deleted = True
    await db_session.flush()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(DRAFTS, headers={"X-Dazah-Page-Key": SIGN_IN})
    assert resp.status_code == 200, resp.text
    rows = {row["topic"]: row for row in resp.json()["data"]}
    assert "已删除会话" not in rows

    assert rows["完整资料"]["doc_types"] == ["oral_exam", "sign_in"]
    assert rows["完整资料"]["has_sign_in"] is True
    assert rows["完整资料"]["in_ledger"] is False
    assert rows["完整资料"]["trainee_count"] == 2
    assert rows["完整资料"]["instructor"] == "王讲师"

    # 口试/实操"导出"产生的仅单试卷会话：无签到表，便于与完整资料区分
    assert rows["仅口试卷"]["doc_types"] == ["oral_exam"]
    assert rows["仅口试卷"]["has_sign_in"] is False

    assert rows["已入台账"]["in_ledger"] is True


@pytest.mark.asyncio
async def test_drafts_keyword_filter_and_pagination(db_session, draft_scope):
    """题目关键字过滤；按最后保存时间倒序分页."""
    app, alice, _, _ = draft_scope
    for idx, topic in enumerate(
        ["GMP 基础培训", "文件管理培训", "GMP 复训"]
    ):
        await _seed_session(
            db_session,
            owner=alice,
            topic=topic,
            updated_at=datetime(2026, 11, 1 + idx, tzinfo=UTC),
        )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        filtered = await client.get(
            DRAFTS,
            params={"keyword": "GMP"},
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
        page2 = await client.get(
            DRAFTS,
            params={"page": 2, "page_size": 2},
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
    assert filtered.status_code == 200, filtered.text
    assert [r["topic"] for r in filtered.json()["data"]] == [
        "GMP 复训",
        "GMP 基础培训",
    ]
    assert filtered.json()["meta"]["total"] == 2

    assert page2.status_code == 200, page2.text
    # 全量 3 条、每页 2 条：第 2 页只剩最早的那条
    assert [r["topic"] for r in page2.json()["data"]] == ["GMP 基础培训"]
    assert page2.json()["meta"]["total"] == 3


@pytest.mark.asyncio
async def test_drafts_route_is_not_parsed_as_session_id(
    db_session, draft_scope, topic_prefix
):
    """/training-sessions/drafts 必须先于 {session_id} 匹配，返回 200 而非 422."""
    app, *_ = draft_scope
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(
            DRAFTS,
            params={"keyword": topic_prefix},
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
    assert resp.status_code == 200, resp.text
    # 唯一前缀查不到数据：既证明路由命中了列表端点，也不依赖测试库为空
    assert resp.json()["data"] == []


def test_drafts_binding_open_to_sign_in_page():
    """历史列表端点绑定培训资料页，查询权限、无敏感动作."""
    binding = api_binding_for_route("GET", DRAFTS)
    assert binding is not None, "training-sessions/drafts 绑定缺失或契约校验未通过"
    assert binding.page_keys == (SIGN_IN,)
    assert binding.permission == "query"
    assert binding.sensitive_action is None
    assert binding.scope_adapter == "hr.training_department"


@pytest.mark.asyncio
async def test_session_detail_still_readable_across_owners(db_session, draft_scope):
    """会话详情不做归属限制：培训台账"打开编辑"等入口会打开他人创建的会话."""
    app, _, bob, _ = draft_scope
    sess = await _seed_session(
        db_session, owner=bob, topic="乙的资料", updated_at=datetime.now(UTC)
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(
            f"/api/v1/hr/training-sessions/{sess.id}",
            headers={"X-Dazah-Page-Key": SIGN_IN},
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["topic"] == "乙的资料"
