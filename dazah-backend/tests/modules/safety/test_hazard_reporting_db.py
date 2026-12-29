"""Run only with the repository's dedicated PostgreSQL test fixture."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import secrets
from app.core.exceptions import AppException
from app.core.models import ModuleSetting
from app.modules.safety.models import (
    HazardCase,
    HazardFlowVersion,
    SafetyFeishuAppSettings,
)
from app.modules.safety.reporting import applications, directory, service
from app.modules.safety.reporting.feishu import start
from app.modules.safety.reporting.repository import ReportingRepository
from app.modules.safety.reporting.schemas import (
    HazardActivity,
    HazardBot,
    HazardFlowConfig,
    HazardFlowUpdate,
    HazardState,
    HazardWorkshop,
    Sheet,
)
from app.modules.safety.reporting.workflow import Workflow
from app.platform.identity.data_scope import DepartmentScope
from app.platform.identity.models import User
from app.platform.identity.public_api import BoundEmployee


async def test_dedicated_application_transaction(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = db_session
    actor = BoundEmployee(uuid4(), "台账配置员", "安全部门", "")
    reserved, app_id = "cli_" + uuid4().hex, "cli_" + uuid4().hex
    key = "hazard_reporting.apps." + uuid4().hex
    monkeypatch.setattr(applications, "_KEY", key)
    settings = SimpleNamespace(ENCRYPTION_KEY=Fernet.generate_key())
    monkeypatch.setattr(secrets, "get_settings", lambda: settings)
    auth = AsyncMock(return_value=uuid4().hex)
    auth_factory = Mock(return_value=SimpleNamespace(get_token=auth))
    monkeypatch.setattr(applications, "FeishuAuth", auth_factory)
    monkeypatch.setattr(
        service,
        "ledger_department_scope",
        AsyncMock(return_value=DepartmentScope(is_all=True)),
    )
    monkeypatch.setattr(
        service, "bound_employee_options", AsyncMock(return_value=[actor])
    )

    original = secrets.encrypt_secret(uuid4().hex)
    safety = SafetyFeishuAppSettings(
        app_id=reserved, app_secret=original, is_enabled=False
    )
    other = ModuleSetting(module="safety", key=key + ".other", value="untouched")
    member = directory.DirectoryPerson(
        uuid4().hex, uuid4().hex, actor.name, actor.department, ""
    )
    candidate = directory.DirectoryPerson(
        uuid4().hex, uuid4().hex, "新核查人", "二车间", ""
    )
    roster = AsyncMock(return_value=[member, candidate])
    monkeypatch.setattr(directory, "load_directory", roster)
    db.add_all(
        [
            User(
                id=actor.id,
                name=actor.name,
                department=actor.department,
                feishu_user_id=member.user_id,
                feishu_union_id=member.union_id,
            ),
            other,
        ]
    )
    await db.flush()
    db.add(safety)
    await db.flush()
    reporting = service.ReportingService(db)
    repo = reporting.repo
    baseline = HazardFlowConfig.empty()
    baseline.version = (await repo.config()).version
    initial = await repo.publish(baseline, actor.id)

    def update(
        version: int, bot: str, secret: str | None, *, enabled: bool
    ) -> HazardFlowUpdate:
        return HazardFlowUpdate.model_validate(
            initial.model_dump()
            | {
                "version": version,
                "mode": "测试" if enabled else "停用",
                "testers": [actor.id],
                "workshops": [{"name": "车间", "checkers": [actor.id], "leaders": []}],
                "apps": [{"app_id": bot, "name": "专属应用"}],
                "app_secret": secret,
            }
        )

    query = select(ModuleSetting.id, ModuleSetting.value).where(
        ModuleSetting.module == "safety",
        ModuleSetting.key == key,
        ModuleSetting.is_deleted.is_(False),
    )
    # 禁用中的安全应用也不能占用，失败时不产生台账凭据或新版本。
    with pytest.raises(AppException) as conflict:
        await reporting.publish(
            update(initial.version, reserved, uuid4().hex, enabled=False), actor.id
        )
    assert conflict.value.status_code == 422
    assert await db.scalar(query) is None
    assert await repo.config() == initial
    auth.assert_not_awaited()

    first, rotated = uuid4().hex, uuid4().hex
    bound = await reporting.publish(
        update(initial.version, app_id, first, enabled=False), actor.id
    )
    preview = await reporting.directory(can_import=True)
    assert preview.importable == 1 and [p.id for p in preview.people] == [actor.id]
    result = await reporting.directory(
        can_import=True, revision=preview.revision, actor=actor.id
    )
    assert len(result.people) == 2 and result.importable == 0
    row = (
        await db.execute(
            select(User.name, User.role, User.feishu_union_id).where(
                User.feishu_user_id == candidate.user_id
            )
        )
    ).one()
    assert row == (candidate.name, "user", candidate.union_id)
    active = await reporting.publish(
        update(bound.version, app_id, None, enabled=True), actor.id
    )
    assert roster.await_count == 3
    row_id, ciphertext = (await db.execute(query)).one()
    assert secrets.ENCRYPTED_SECRET_PREFIX in ciphertext and first not in ciphertext
    assert (await applications.list_apps(db))[app_id].app_secret == first
    paused = await reporting.publish(
        update(active.version, app_id, rotated, enabled=False), actor.id
    )
    new_id, new_ciphertext = (await db.execute(query)).one()
    assert new_id == row_id and new_ciphertext != ciphertext
    assert secrets.ENCRYPTED_SECRET_PREFIX in new_ciphertext
    assert rotated not in new_ciphertext and paused.mode == "停用"
    assert auth.await_count == 2
    assert [c.args[0] for c in auth_factory.call_args_list] == [app_id, app_id]
    old = await repo.config(active.version)
    assert old.mode == "测试"
    assert await applications.resolve_app(repo, old, "01.06") == (
        applications.ReportingApp(app_id, rotated)
    )
    snapshots = (
        await db.scalars(
            select(HazardFlowVersion.config)
            .where(HazardFlowVersion.version.in_([active.version, paused.version]))
            .order_by(HazardFlowVersion.version)
        )
    ).all()
    assert list(snapshots) == [f.model_dump(mode="json") for f in (active, paused)]
    for hidden in (first, rotated, "app_secret", secrets.ENCRYPTED_SECRET_PREFIX):
        assert hidden not in str(snapshots)
    await db.refresh(safety, attribute_names=["app_id", "app_secret", "is_enabled"])
    await db.refresh(other, attribute_names=["value"])
    assert (safety.app_id, safety.app_secret, safety.is_enabled) == (
        reserved,
        original,
        False,
    )
    assert other.value == "untouched"

    # An old card waits for the shared app, while the dedicated queue can run.
    legacy = await repo.publish(
        active.model_copy(update={"version": paused.version, "apps": []}), actor.id
    )
    await start(repo, actor, "legacy", legacy)
    await db.flush()
    assert await repo.next_case("测试") is None
    await start(repo, actor, "dedicated", active)
    await db.flush()
    selected = await repo.next_case("测试")
    assert selected and selected.source == "dedicated"
    safety.is_enabled = True
    delivery = await repo.next_delivery(selected.id)
    assert delivery
    delivery.status = "已发送"
    await db.flush()
    resumed = await repo.next_case("测试")
    assert resumed and resumed.source == "legacy"


async def test_transactional_reporting(db_session: AsyncSession) -> None:
    db = db_session
    repo = ReportingRepository(db)
    actor = BoundEmployee(uuid4(), "测试上报人", "部门甲", "")
    db.add(User(id=actor.id, name=actor.name, department=actor.department))
    await db.flush()
    previous = await repo.config()
    flow = previous.model_copy(
        update={
            "apps": [HazardBot(name="测试应用", app_id="cli_" + uuid4().hex)],
            "mode": "测试",
            "notify_on_rejection": True,
            "testers": [actor.id],
            "settings": {},
            "additions": [],
            "workshops": [
                HazardWorkshop(name="发生车间", checkers=[actor.id], leaders=[actor.id])
            ],
        }
    )
    config = await repo.publish(flow, actor.id)
    assert config.version == previous.version + 1
    assert (await repo.config(config.version)).notify_on_rejection is True
    with pytest.raises(AppException):
        await repo.publish(flow, actor.id)
    source = str(uuid4())
    await start(repo, actor, source, config)
    await start(repo, actor, source, config)
    await db.flush()
    record = await repo.next_case("测试")
    assert record and record.source == source
    delivery = await repo.next_delivery(record.id)
    assert (
        delivery
        and delivery.node == "start"
        and len(await repo.deliveries(record.id)) == 1
    )
    delivery.message_id = str(uuid4())
    delivery.status = "已发送"
    await db.flush()
    assert (await repo.by_message(delivery.message_id)).id == delivery.id
    photo_source = str(uuid4())
    assert await repo.add_image(delivery, photo_source, b"test")
    assert not await repo.add_image(delivery, photo_source, b"test")
    photos = await repo.images(delivery.id)
    assert len(photos) == 1 and await repo.photo(record.id, photos[0]) == b"test"
    w = Workflow(await repo.get(record.id, lock=True), config)
    w.submit(
        delivery,
        actor.id,
        {
            "description": source,
            "workshop": "发生车间",
            "level": "一般",
            "place": "门口",
        },
        photos,
        [],
    )
    db.add_all(w.outbox)
    await db.flush()
    rows, total = await repo.page(
        DepartmentScope(is_all=True), source, "待核查", "测试", 1, 20
    )
    assert total == 1 and rows[0][0].id == record.id and rows[0][1] == 0
    rows, total = await repo.page(
        DepartmentScope(department_names={"部门甲"}), source, "", "", 1, 20
    )
    assert not rows and total == 0
    case = await repo.get(record.id, lock=True)
    assert case.workshop == "发生车间" and case.phase == "待核查"
    reminder = await repo.next_delivery(record.id)
    assert reminder and reminder.node == "01.02"


async def test_sheet_pagination_and_scope(db_session: AsyncSession) -> None:
    repo = ReportingRepository(db_session)
    actor = User(id=uuid4(), name="台账测试员", department="部门甲")
    db_session.add(actor)
    await db_session.flush()
    config = await repo.publish(await repo.config(), actor.id)
    keyword = str(uuid4())
    base = datetime(2026, 1, 1, tzinfo=UTC)
    scope = DepartmentScope(department_names={"车间甲"})

    def entry(action: str, step: str, minute: int, number: int = 1) -> HazardActivity:
        return HazardActivity(
            at=base + timedelta(minutes=minute),
            actor=actor.name,
            action=action,
            steps=[step],
            round_no=number,
        )

    history = [
        entry("提交隐患", "01.01", 10, 0),
        entry("核查通过并建单", "02.01", 11, 0),
        entry("车间派单", "03.01", 12),
        entry("整改回执已采纳", "04.01", 13),
        entry("退回补充", "05.01", 14),
        entry("回执不采纳", "04.12", 15, 2),
        entry("整改回执已采纳", "04.01", 16, 2),
        entry("不符合要求", "05.01", 17, 2),
        entry("回执不采纳", "04.14", 18, 3),
        entry("整改回执已采纳", "04.01", 19, 3),
        entry("回执不采纳", "04.13", 20, 3),
        entry("回执不采纳", "05.22", 21, 3),
        entry("复核通过", "05.01", 22, 3),
        entry("回执不采纳", "06.16", 23, 3),
        entry("核定奖励", "06.01", 24, 3),
        entry("已通知上报人并闭环", "06.06", 25, 3),
        # A late import must sort by the actual event time, not its array position.
        entry("回执不采纳", "03.03", 11),
    ]

    def add_case(
        phase: str,
        events: list[HazardActivity],
        created: int = 0,
        *,
        workshop: str = "车间甲",
        mode: str = "测试",
        deleted: bool = False,
    ) -> HazardCase:
        state = HazardState(
            reporter=actor.id,
            names={actor.id: actor.name},
            description=keyword,
            activity=events,
            order=uuid4() if phase in ("待分配", "已闭环") else None,
            award=uuid4() if phase == "已闭环" else None,
        )
        row = HazardCase(
            source=str(uuid4()),
            workshop=workshop,
            mode=mode,
            phase=phase,
            version=config.version,
            created_at=base + timedelta(minutes=created),
            is_deleted=deleted,
            state=state.model_dump(mode="json"),
        )
        db_session.add(row)
        return row

    closed = add_case("已闭环", history)
    pending = add_case("待分配", [entry("提交隐患", "01.01", 6)], created=5)
    legacy = add_case("未通过", [], created=8)
    add_case("已闭环", history, workshop="车间乙")
    add_case("已闭环", history, mode="正式")
    add_case("已闭环", history, deleted=True)
    add_case("草稿", history)
    await db_session.flush()

    rows, total = await repo.page(scope, keyword, "", "测试", 1, 20)
    assert total == 3
    assert rows == [(closed, 0, None), (legacy, 0, None), (pending, 0, None)]
    rows, total = await repo.page(scope, keyword, "", "测试", 1, 20, "rectifications")
    assert total == 2 and [row.id for row, _, _ in rows] == [closed.id, pending.id]
    rows, total = await repo.page(scope, keyword, "", "测试", 1, 20, "rewards")
    assert total == 1 and rows == [(closed, 0, None)]

    expected_rows: dict[Sheet, list[int]] = {
        "dispatch": [2, 16],
        "submissions": [10, 9, 8, 6, 5, 3],
        "reviews": [12, 11, 7, 4],
        "awards": [14, 13],
    }
    for sheet, expected in expected_rows.items():
        rows, total = await repo.page(scope, keyword, "", "测试", 1, 20, sheet)
        assert total == len(expected)
        assert rows == [(closed, 0, index) for index in expected]

    rows, total = await repo.page(scope, keyword, "已闭环", "测试", 2, 2, "reviews")
    assert total == 4 and rows == [(closed, 0, 7), (closed, 0, 4)]
    assert await repo.page(scope, keyword, "", "测试", 3, 2, "reviews") == ([], 4)
    assert await repo.page(scope, keyword, "待派单", "测试", 1, 2, "awards") == ([], 0)
    assert await repo.page(scope, str(uuid4()), "", "测试", 1, 2, "dispatch") == ([], 0)
