"""岗位培训清单 Repository 部门过滤回归测试。

覆盖 list_lists 对「可见范围」与「选中部门」两个过滤条件的组合：
- 管理员（dept_alias_set=None）：按选中部门过滤
- 部门受限用户（dept_alias_set 非空）：同时按 可见范围 ∩ 选中部门 过滤，
  避免修复前 `elif` 分支导致切 tab 时 department 参数被忽略、返回全部可见部门数据。
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.modules.hr.models import PositionTrainingList, PositionTrainingListItem
from app.modules.hr.position_training_repository import PositionTrainingListRepository
from app.modules.hr.training_dept_resolver import invalidate_training_dept_mapping_cache


@pytest.mark.anyio
async def test_position_training_list_lists_department_filter_combines_with_scope(
    db_session,
) -> None:
    """部门参数与可见范围应做交集过滤（回归：修复前 `elif` 会忽略部门参数）。"""
    invalidate_training_dept_mapping_cache()

    # 使用唯一部门名，避免与测试库既有数据互相干扰
    suffix = uuid4().hex[:8]
    dept_qa = f"QA部-{suffix}"
    dept_prod = f"生产部-{suffix}"
    dept_admin = f"行政部-{suffix}"
    for dept in (dept_qa, dept_prod, dept_admin):
        db_session.add(PositionTrainingList(department=dept, position="经理"))
    await db_session.flush()

    repo = PositionTrainingListRepository(db_session)

    # 1) 管理员（无可见范围）：选中部门只返回该部门数据
    rows, total = await repo.list_lists(department=dept_qa, page_size=50)
    assert total == 1
    assert {r.department for r in rows} == {dept_qa}

    # 2) 部门受限用户：可见范围 ∩ 选中部门 → 只返回选中部门（不能带出同范围其他部门）
    rows, total = await repo.list_lists(
        department=dept_qa,
        dept_alias_set={dept_qa, dept_prod},
        page_size=50,
    )
    assert total == 1
    assert {r.department for r in rows} == {dept_qa}

    # 3) 部门受限用户：未传部门 → 返回全部可见范围数据
    rows, total = await repo.list_lists(
        department=None,
        dept_alias_set={dept_qa, dept_prod},
        page_size=50,
    )
    assert total == 2
    assert {r.department for r in rows} == {dept_qa, dept_prod}


@pytest.mark.anyio
async def test_position_training_list_lists_excludes_soft_deleted_items(
    db_session,
) -> None:
    """列表只带未软删明细（回归：软删行混入列表会让明细数虚高、翻页出现空页）."""
    invalidate_training_dept_mapping_cache()
    suffix = uuid4().hex[:8]
    dept = f"岗位清单软删-{suffix}"
    training_list = PositionTrainingList(department=dept, position="操作工")
    db_session.add(training_list)
    await db_session.flush()
    db_session.add_all(
        [
            PositionTrainingListItem(
                list_id=training_list.id,
                level="岗位级",
                sort_order=0,
                textbook_name="在用教材",
            ),
            PositionTrainingListItem(
                list_id=training_list.id,
                level="岗位级",
                sort_order=1,
                textbook_name="已删教材",
                is_deleted=True,
            ),
        ]
    )
    await db_session.flush()

    repo = PositionTrainingListRepository(db_session)
    # 先走一遍全量替换（软删旧明细 + 新建），与线上编辑路径一致
    await repo.batch_update_items(
        training_list.id, [{"level": "岗位级", "textbook_name": "替换后教材"}]
    )

    rows, total = await repo.list_lists(department=dept, page_size=50)
    assert total == 1
    names = [item.textbook_name for item in rows[0].items]
    # 被软删的 2 条（手工标记的 1 条 + 全量替换时软删的 2 条）都不应出现
    assert names == ["替换后教材"]
    assert all(
        item.is_deleted is False for item in rows[0].items
    )
