"""安全承诺车间分填报服务。

流程：定时推车间填报卡（各车间填报人）→ 各车间提交（覆盖更新）→
全部填齐自动汇总（数值按最后提交预填日报草稿 + 各车间明细存档 +
自动 AI 研判一次），到汇总时间由通知层推安全部人员；催办与推送去重
由调用方（定时生成器 / Redis）控制，本模块只提供幂等的业务动作。
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.safety.models import (
    SafetyCommitmentReport,
    SafetyCommitmentWorkshopConfig,
    SafetyCommitmentWorkshopFill,
)
from app.modules.safety.service import safety_commitment_risk
from app.modules.safety.service.commitment_card_forms import (
    SPECIAL_WORK_BREAKDOWN,
)
from app.modules.safety.service.safety_commitment import (
    get_or_create_report,
)
from app.platform.audit.service import record_audit_log

logger = logging.getLogger(__name__)

# 生产口径 15 车间（用户最终确认名单，含归口合并；括号是车间身份的一部分）
WORKSHOP_SEED_NAMES: tuple[str, ...] = (
    "201一车间",
    "201二车间",
    "201二车间（多拉）",
    "201三车间",
    # 归口合并：203一、二车间 + 203三车间
    "203车间",
    "101一车间",
    # 归口合并：101二车间 + 102一车间
    "101二/102一车间",
    # 归口合并：103车间公用部门 + 103一车间 + 103二车间
    "103车间",
    "污水处理车间",
    "动力科",
    "热动站",
    # 生产管理部 + 生产管理 + 仓储部（全部 6 个分组）
    "生产管理部",
    # 行政组 + 食堂 + 绿化队 + 后勤组
    "行政部",
    "QC",
    "应急消保队",
)


async def ensure_seed(db: AsyncSession) -> None:
    """仅在配置表从未初始化（含软删行为空）时播种一次种子车间。

    之后完全以用户在「车间填报配置」保存的内容为准：增删改均不回填，
    删掉的车间不会被种子自动加回（设置多少，显示多少）。
    """
    total = await db.scalar(
        select(func.count())
        .select_from(SafetyCommitmentWorkshopConfig)
        .where(SafetyCommitmentWorkshopConfig.is_deleted.is_(False))
    )
    if total:
        return
    for idx, name in enumerate(WORKSHOP_SEED_NAMES):
        db.add(
            SafetyCommitmentWorkshopConfig(
                id=uuid4(), workshop_name=name, sort_order=idx, is_enabled=True
            )
        )
    await db.commit()
    logger.info("安全承诺车间配置已初始化种子（%s 个）", len(WORKSHOP_SEED_NAMES))


async def list_configs(
    db: AsyncSession, *, ensure: bool = True, enabled_only: bool = False
) -> list[SafetyCommitmentWorkshopConfig]:
    if ensure:
        await ensure_seed(db)
    stmt = select(SafetyCommitmentWorkshopConfig).where(
        SafetyCommitmentWorkshopConfig.is_deleted.is_(False)
    )
    if enabled_only:
        stmt = stmt.where(SafetyCommitmentWorkshopConfig.is_enabled.is_(True))
    stmt = stmt.order_by(
        SafetyCommitmentWorkshopConfig.sort_order.asc(),
        SafetyCommitmentWorkshopConfig.created_at.asc(),
    )
    return list((await db.execute(stmt)).scalars().all())


async def save_configs(
    db: AsyncSession,
    items: list[dict[str, Any]],
    user_id: UUID | None = None,
) -> list[SafetyCommitmentWorkshopConfig]:
    """批量保存配置：按 id 更新（名称/负责人/排序/启停），无 id 的新增。

    车间名不允许包含 ``|``（飞书卡片按钮 name 编码分隔符）。
    """
    existing = {str(row.id): row for row in await list_configs(db, ensure=True)}
    seen_ids: set[str] = set()
    for idx, payload in enumerate(items):
        ws_id = str(payload.get("id") or "")
        name = str(payload.get("workshop_name") or "").strip()
        if "|" in name:
            raise AppException(message=f"车间名称不能包含「|」：{name}")
        if ws_id and ws_id in existing:
            row = existing[ws_id]
            seen_ids.add(ws_id)
        else:
            row = SafetyCommitmentWorkshopConfig(id=uuid4(), workshop_name=name)
            db.add(row)
        row.workshop_name = name
        row.reporter_open_id = (
            str(payload.get("reporter_open_id") or "").strip() or None
        )
        row.reporter_name = str(payload.get("reporter_name") or "").strip() or None
        row.sort_order = int(payload.get("sort_order") or idx)
        row.is_enabled = bool(payload.get("is_enabled", True))
    # 保存内容即最终配置：提交里没有的既有行按用户删除处理（软删）
    for ws_id, row in existing.items():
        if ws_id not in seen_ids:
            row.is_deleted = True
    await db.commit()
    return await list_configs(db, ensure=False)


async def get_fill(
    db: AsyncSession, report_date: date | str, workshop_name: str
) -> SafetyCommitmentWorkshopFill | None:
    from app.modules.safety.service.safety_commitment import _as_date

    result = await db.execute(
        select(SafetyCommitmentWorkshopFill)
        .where(
            SafetyCommitmentWorkshopFill.is_deleted.is_(False),
            SafetyCommitmentWorkshopFill.report_date == _as_date(report_date),
            SafetyCommitmentWorkshopFill.workshop_name == workshop_name,
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


async def list_fills(
    db: AsyncSession, report_date: date | str
) -> list[SafetyCommitmentWorkshopFill]:
    from app.modules.safety.service.safety_commitment import _as_date

    result = await db.execute(
        select(SafetyCommitmentWorkshopFill)
        .where(
            SafetyCommitmentWorkshopFill.is_deleted.is_(False),
            SafetyCommitmentWorkshopFill.report_date == _as_date(report_date),
        )
        .order_by(SafetyCommitmentWorkshopFill.filled_at.desc())
    )
    return list(result.scalars().all())


async def save_workshop_fill(
    db: AsyncSession,
    report_date: date | str,
    workshop_name: str,
    fields: dict[str, Any],
    *,
    filled_by_name: str = "",
    filled_by_open_id: str = "",
    source: str = "feishu",
    remark: str | None = None,
) -> SafetyCommitmentWorkshopFill:
    """车间填报落库：同日同车间覆盖更新（可反复重填）。"""
    from app.modules.safety.service.safety_commitment import _as_date

    report_date = _as_date(report_date)
    if not workshop_name:
        raise AppException(message="缺少车间名称")
    fill = await get_fill(db, report_date, workshop_name)
    if fill is None:
        fill = SafetyCommitmentWorkshopFill(
            id=uuid4(), report_date=report_date, workshop_name=workshop_name
        )
        db.add(fill)
    fill.fields = fields
    fill.filled_by_name = filled_by_name or None
    fill.filled_by_open_id = filled_by_open_id or None
    fill.filled_at = datetime.now(UTC)
    fill.source = source
    if remark:
        fill.remark = remark
    try:
        await record_audit_log(
            db,
            action="workshop_fill",
            resource_type="safety_commitment_workshop_fill",
            resource_id=fill.id,
            new_value={"workshop": workshop_name, "source": source},
        )
    except Exception:
        logger.exception("车间填报审计记录失败")
    await db.commit()
    await db.refresh(fill)
    return fill


# 全厂汇总：数字类字段按各车间填报求和
_AGG_SUM_KEYS = (
    "workshop_running",
    "workshop_stopped",
    "workshop_maintenance",
    "trial_production_count",
    "startup_count",
    "shutdown_count",
    "hazard_count",
)
# 特殊作业子项清单与表单共用同一份（承诺公告「生产企业状态」口径）；
# 总数 = 各子项相加（派生值）
_AGG_SPECIAL_WORK_KEYS = tuple(key for key, _label in SPECIAL_WORK_BREAKDOWN)
# 状态类字段从严汇总：任一车间「否」→全厂「否」，全部「是」→「是」
_AGG_STRICT_KEYS = (
    "hazard_rectified",
    "hazard_temp_measures",
    "major_hazard_safe",
    "responsibility_implemented",
)


def _aggregate_fills(
    fills: list[SafetyCommitmentWorkshopFill],
) -> dict[str, Any]:
    """各车间填报数据 → 全厂汇总 enterprise_status。

    车间按装置六态互斥填报（每套装置只计一种：运行/停产/检修/试生产/开车/
    停车）。明细数字按各车间求和；状态类从严（任一车间「否」→全厂「否」，
    全部「是」→「是」，未填/不涉及→None）；承包商作业任一车间有即全厂
    「有」，培训仅在今日确有承包商作业的车间中从严；罐区防火堤内动火
    任一车间「是」即全厂「是」（「不涉及」按「否」计）；人数由安全部填，
    车间填报不涉及。

    装置套数按承诺公告注行换算（公告原文：生产装置总套数(包括试生产
    装置数)=正在运行装置套数+已停产装置套数+正在停车装置套数+正在开车
    装置套数）：

    - 正在运行装置套数 = 运行 + 试生产（试生产装置计入运行）；
    - 已停产装置套数 = 停产 + 检修（检修中的装置按已停产计）；
    - 生产装置总套数 = 以上两项 + 正在停车 + 正在开车（派生值，不取各
      车间填的总数格）；检修、试生产套数另存供「其他填报项」展示。
    特殊作业总数 = 各类子项相加（派生值）。
    """
    totals = {key: 0 for key in _AGG_SUM_KEYS}
    totals["special_work_total"] = 0
    special_work = {key: 0 for key in _AGG_SPECIAL_WORK_KEYS}
    tri_values: dict[str, list[bool]] = {key: [] for key in _AGG_STRICT_KEYS}
    dike_values: list[bool] = []
    contractor_any = False
    contractor_trainings: list[bool] = []

    for row in fills:
        fields = row.fields if isinstance(row.fields, dict) else {}
        if not fields:
            continue

        def _norm_tri(value: Any) -> str:
            """兼容两种存储形态：表单字符串 yes/no/na 与企业状态布尔。"""
            text = str(value if value is not None else "").strip().lower()
            if text in ("yes", "true"):
                return "yes"
            if text in ("no", "false"):
                return "no"
            if text == "na":
                return "na"
            return "unknown"

        for key in _AGG_SUM_KEYS:
            totals[key] += max(int(fields.get(key) or 0), 0)
        # 特殊作业子项嵌套在 special_work 字典下；总数 = 子项相加（派生）
        row_sw = fields.get("special_work")
        row_sw = row_sw if isinstance(row_sw, dict) else {}
        totals["special_work_total"] += sum(
            max(int(row_sw.get(key) or 0), 0) for key in _AGG_SPECIAL_WORK_KEYS
        )
        for key in _AGG_SPECIAL_WORK_KEYS:
            special_work[key] += max(int(row_sw.get(key) or 0), 0)
        if _norm_tri(fields.get("contractor_work")) == "yes":
            contractor_any = True
            # 培训统计只纳入今日确有承包商作业的车间（无/不涉及的车间跳过）
            trained = _norm_tri(fields.get("contractor_trained"))
            if trained in ("yes", "no"):
                contractor_trainings.append(trained == "yes")
        for key in _AGG_STRICT_KEYS:
            raw = _norm_tri(fields.get(key))
            if raw in ("yes", "no"):
                tri_values[key].append(raw == "yes")
        # 罐区防火堤内动火：任一车间「是」→全厂「是」；「不涉及」= 无此作业
        raw_dike = _norm_tri(fields.get("dike_hot_work"))
        if raw_dike in ("yes", "no", "na"):
            dike_values.append(raw_dike == "yes")

    def _strict(values: list[bool]) -> bool | None:
        if not values:
            return None
        return False if False in values else True

    contractor_trained: bool | None = None
    if contractor_any and contractor_trainings:
        contractor_trained = False if False in contractor_trainings else True
    # 「是否存在」类问题与从严相反：任一车间「是」即全厂「是」
    dike_hot_work: bool | None = None
    if dike_values:
        dike_hot_work = True if True in dike_values else False

    # 公告口径：运行含试生产、停产含检修；总套数 = 运行 + 已停产 + 停车 + 开车
    units_running = (
        totals["workshop_running"] + totals["trial_production_count"]
    )
    units_stopped = (
        totals["workshop_stopped"] + totals["workshop_maintenance"]
    )
    return {
        "workshop_total": (
            units_running + units_stopped
            + totals["startup_count"] + totals["shutdown_count"]
        ),
        "workshop_running": units_running,
        "workshop_stopped": units_stopped,
        "workshop_maintenance": totals["workshop_maintenance"],
        "trial_production_count": totals["trial_production_count"],
        "startup_count": totals["startup_count"],
        "shutdown_count": totals["shutdown_count"],
        "special_work_total": totals["special_work_total"],
        "special_work": dict(special_work),
        "dike_hot_work": dike_hot_work,
        "hazard_count": totals["hazard_count"],
        "hazard_rectified": _strict(tri_values["hazard_rectified"]),
        "hazard_temp_measures": _strict(tri_values["hazard_temp_measures"]),
        "contractor_work": contractor_any,
        "contractor_trained": contractor_trained,
        "major_hazard_safe": _strict(tri_values["major_hazard_safe"]),
        "responsibility_implemented": _strict(
            tri_values["responsibility_implemented"]
        ),
        "person_main": "",
        "person_tech": "",
        "person_ops": "",
    }


def _summary_snapshot(
    fills: list[SafetyCommitmentWorkshopFill],
) -> list[dict[str, Any]]:
    ordered = sorted(
        fills, key=lambda row: row.filled_at or datetime.min.replace(tzinfo=UTC)
    )
    return [
        {
            "workshop_name": row.workshop_name,
            "filled_by_name": row.filled_by_name or "",
            "filled_at": (row.filled_at or datetime.now(UTC)).isoformat(),
            "fields": dict(row.fields or {}),
            "remark": row.remark or "",
        }
        for row in ordered
    ]


async def summarize_if_complete(
    db: AsyncSession, report_date: date | str, *, user_id: UUID | None = None
) -> tuple[bool, SafetyCommitmentReport | None]:
    """启用车间全部填齐时汇总进日报：返回（是否本次执行了汇总, 日报）。

    幂等：已汇总过（workshop_summary 非空）直接返回 False。汇总动作：
    草稿取最近提交的车间填报 → 写日报 + 明细快照 → 自动 AI 研判一次
    （失败不阻断）→ 审计。汇总内容由通知层到点推安全部。
    """
    from app.modules.safety.service.safety_commitment import _as_date

    report_date = _as_date(report_date)
    configs = await list_configs(db, ensure=True, enabled_only=True)
    fills = await list_fills(db, report_date)
    filled_names = {row.workshop_name for row in fills}
    missing = [c.workshop_name for c in configs if c.workshop_name not in filled_names]
    if missing:
        return False, None

    report, _created = await get_or_create_report(db, report_date, user_id=user_id)
    if report.workshop_summary:
        return False, report
    report.workshop_summary = _summary_snapshot(fills)
    report.enterprise_status = _aggregate_fills(fills)
    report.fill_source = "feishu_summary"
    try:
        await record_audit_log(
            db,
            action="workshop_summary",
            user_id=user_id,
            resource_type="safety_commitment_report",
            resource_id=report.id,
            new_value={"workshops": len(fills)},
        )
    except Exception:
        logger.exception("车间汇总审计记录失败")
    await db.commit()
    await db.refresh(report)
    try:
        await safety_commitment_risk.generate_risk_assessment(db, report)
        await db.commit()
        await db.refresh(report)
    except Exception:
        logger.exception("车间汇总后自动 AI 研判失败 date=%s", report_date)
        await db.rollback()
    logger.info("车间填报汇总完成: date=%s 车间数=%s", report_date, len(fills))
    return True, report


async def missing_workshops(
    db: AsyncSession, report_date: date | str
) -> list[SafetyCommitmentWorkshopConfig]:
    """返回当日尚未填报的启用车间（含负责人，供催办）。"""
    from app.modules.safety.service.safety_commitment import _as_date

    configs = await list_configs(db, ensure=True, enabled_only=True)
    fills = await list_fills(db, _as_date(report_date))
    filled_names = {row.workshop_name for row in fills}
    return [c for c in configs if c.workshop_name not in filled_names]


async def fills_progress(db: AsyncSession, report_date: date | str) -> dict[str, Any]:
    """当日填报进度（前端展示）：启用车间清单 + 各车间填报状态。"""
    from app.modules.safety.service.safety_commitment import _as_date

    report_date = _as_date(report_date)
    configs = await list_configs(db, ensure=True, enabled_only=True)
    fills = {row.workshop_name: row for row in await list_fills(db, report_date)}
    rows = []
    filled = 0
    for cfg in configs:
        fill = fills.get(cfg.workshop_name)
        if fill is not None:
            filled += 1
        rows.append(
            {
                "workshop_name": cfg.workshop_name,
                "reporter_name": cfg.reporter_name or "",
                "reporter_open_id": cfg.reporter_open_id or "",
                "filled": fill is not None,
                "filled_by_name": (fill.filled_by_name if fill else "") or "",
                "filled_at": (
                    fill.filled_at.isoformat() if fill and fill.filled_at else None
                ),
                "fields": dict(fill.fields or {}) if fill else {},
                "remark": (fill.remark if fill else "") or "",
                "source": (fill.source if fill else "") or "",
            }
        )
    return {
        "report_date": report_date.isoformat()
        if hasattr(report_date, "isoformat")
        else str(report_date),
        "total": len(rows),
        "filled": filled,
        "workshops": rows,
    }


async def search_person_options(
    db: AsyncSession,
    keyword: str = "",
    limit: int = 50,
    open_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """全厂已绑定飞书的人员候选（车间填报人/安全部/签署人选人用）。

    与 identity/personnel 不同：这里按安全承诺页权限放行，直接返回
    open_id，避免普通账号因无 identity:read 拿不到联系人字段而搜不到人。
    open_ids 传入时按 open_id 精确回查（设置页回显存量推送对象的姓名），
    此时忽略 keyword。
    """
    from app.platform.identity.models import User

    stmt = (
        select(User.name, User.department, User.feishu_open_id)
        .where(User.is_deleted.is_(False))
        .where(User.status == "active")
        .where(User.feishu_open_id.is_not(None))
        .where(User.feishu_open_id != "")
        .order_by(User.name.asc())
        .limit(max(1, min(limit, 200)))
    )
    if open_ids:
        stmt = stmt.where(User.feishu_open_id.in_(open_ids))
    elif keyword.strip():
        stmt = stmt.where(User.name.ilike(f"%{keyword.strip()}%"))
    rows = (await db.execute(stmt)).all()
    return [
        {
            "name": row.name or "",
            "department": row.department or "",
            "feishu_open_id": row.feishu_open_id or "",
        }
        for row in rows
    ]
