"""Production Feishu config & sync API."""

import logging
import re
from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, Query  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.database import get_db  # noqa: E402
from app.core.response import success_response  # noqa: E402
from app.core.secrets import decrypt_secret, encrypt_secret  # noqa: E402
from app.modules.production import feishu_links as links  # noqa: E402
from app.modules.production import yield_group, yield_operations
from app.modules.production.feishu_sheet_source import read_text_sheet  # noqa: E402
from app.modules.production.fermentation_board_service import (
    ScheduleProductMismatchError,
    validate_schedule_product,
)
from app.modules.production.production_feishu_client import (  # noqa: E402
    ProductionFeishuClient,  # noqa: E402
)
from app.modules.production.production_feishu_models import (  # noqa: E402
    ProductionFeishuConfig,  # noqa: E402
)
from app.modules.production.production_plan_service import (  # noqa: E402
    sync_config_by_target,
)
from app.modules.production.production_stage_access import overview_product_stages
from app.modules.production.schedule_feishu_sync import (  # noqa: E402
    PRODUCT_CODES,
    SCHEDULE_SYNC_TARGET,
    ScheduleFeishuSyncError,
)
from app.platform.identity.data_scope import (  # noqa: E402
    current_page_key,
    current_page_visible_sections,
)
from app.platform.identity.deps import CurrentUser
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.integrations.feishu.client import FeishuClient  # noqa: E402
from app.shared.module_api import create_module_router  # noqa: E402
from app.shared.module_registry import MODULES_BY_CODE  # noqa: E402
from app.shared.schemas import ApiResponseEnvelope

logger = logging.getLogger(__name__)
router = create_module_router(MODULES_BY_CODE["production"])


class ProductionFeishuConfigUpsert(BaseModel):
    name: str = "生产飞书配置"
    product_name: str = ""
    app_id: str = ""
    app_secret: str = ""
    source_url: str = ""
    bitable_app_token: str = ""
    table_id: str = ""
    sync_target: str = "batch"
    is_active: bool = True
    remark: str | None = None


class TableEnabledPayload(BaseModel):
    is_enabled: bool


def _can_access_config(product_name: str, sync_target: str) -> bool:
    page_key = current_page_key.get()
    if sync_target != SCHEDULE_SYNC_TARGET:
        return page_key != "production:plan:scheduling"
    if page_key not in (None, "production:plan:scheduling"):
        return False
    sections = current_page_visible_sections.get()
    return sections is None or PRODUCT_CODES.get(product_name) in sections


def _require_config_access(product_name: str, sync_target: str) -> None:
    if not _can_access_config(product_name, sync_target):
        raise HTTPException(403, "未获授权访问此产品的飞书同步配置")


def _source_kind(body: ProductionFeishuConfigUpsert) -> links.Kind:
    if body.sync_target in (SCHEDULE_SYNC_TARGET, "dr_ledger") or (
        body.sync_target == "production_plan"
        and body.product_name in ("霉酚酸", "L-苯丙氨酸")
    ):
        return "sheets"
    return "base"


async def _resolve_source(
    body: ProductionFeishuConfigUpsert, config: ProductionFeishuConfig | None
) -> links.Source:
    secret = body.app_secret.strip()
    if (
        not secret
        and config
        and config.app_id == body.app_id
        and config.encrypted_app_secret
    ):
        secret = decrypt_secret(config.encrypted_app_secret)
    if not secret or not body.app_id.strip():
        raise HTTPException(
            422, "首次配置或更换应用时，请输入同一应用的 App ID 和 App Secret。"
        )
    multiple = body.sync_target == "sales_plan" or (
        body.sync_target == "production_plan" and _source_kind(body) == "sheets"
    )
    if body.source_url:
        source = await links.check_source(
            FeishuClient(body.app_id, secret),
            body.source_url,
            _source_kind(body),
            all_tabs=multiple,
        )
    else:
        # 排产设置也支持直接填写电子表格和子表 ID。
        if not all(
            re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
            for value in (body.bitable_app_token, body.table_id)
        ):
            raise HTTPException(422, "请核对排产电子表格和工作表 ID。")
        source = links.Source("", "sheets", body.bitable_app_token, body.table_id)
    if body.sync_target == SCHEDULE_SYNC_TARGET:
        code = PRODUCT_CODES.get(body.product_name)
        if not code:
            raise HTTPException(422, "该产品不支持排产同步")
        try:
            preview = await read_text_sheet(
                app_id=body.app_id,
                app_secret=secret,
                spreadsheet_token=source.token,
                sheet_id=source.child,
                cell_range="A1:D10",
                timeout=30,
            )
        except (RuntimeError, ValueError):
            raise HTTPException(
                502, "无法读取排产表头，请检查工作表和读取权限。"
            ) from None
        try:
            validate_schedule_product(preview, code)
        except ScheduleProductMismatchError as exc:
            raise HTTPException(422, str(exc)) from exc
    return source


# ── 配置 ──


def _config_to_dict(c: ProductionFeishuConfig) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "name": c.name,
        "product_name": c.product_name,
        "app_id": c.app_id,
        "bitable_app_token": c.bitable_app_token,
        "table_id": c.table_id,
        "is_active": c.is_active,
        "remark": c.remark,
        "sync_target": c.sync_target or "production_plan",
        "field_mapping": c.field_mapping,
        "sync_table_name": c.sync_table_name,
        "app_secret_configured": bool(c.encrypted_app_secret),
        "app_secret_masked": c.app_id[-4:] if c.app_id else "",
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }


def _require_yield_group_product(product: yield_group.Product) -> None:
    sections = current_page_visible_sections.get()
    if current_page_key.get() != "production:plan:scheduling" or (
        sections is not None and product not in sections
    ):
        raise HTTPException(403, "无该产品排产配置权限")


@router.get(
    "/feishu/schedule/yield-group/{product}",
    response_model=ApiResponseEnvelope[yield_group.YieldGroupView],
    summary="读取产量填报群",
)
async def get_yield_group(
    product: yield_group.Product, session: AsyncSession = Depends(get_db)
) -> Any:
    _require_yield_group_product(product)
    return success_response(await yield_group.read_config(session, product))


@router.put(
    "/feishu/schedule/yield-group/{product}",
    response_model=ApiResponseEnvelope[yield_group.YieldGroupView],
    summary="设置产量填报群",
)
async def put_yield_group(
    product: yield_group.Product,
    body: yield_group.YieldGroupUpdate,
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_db),
) -> Any:
    _require_yield_group_product(product)
    if current_user is None:
        raise HTTPException(401, "请先登录")
    return success_response(
        await yield_group.save_config(session, product, body, current_user.id)
    )


@router.get(
    "/feishu/schedule/yield-group/{product}/records",
    response_model=ApiResponseEnvelope[yield_operations.YieldRecords],
    summary="查看产量填报和发送记录",
)
async def get_yield_records(
    product: yield_group.Product,
    current_user: CurrentUser,
    batch: str = Query("", max_length=64),
    session: AsyncSession = Depends(get_db),
) -> Any:
    _require_yield_group_product(product)
    if current_user is None:
        raise HTTPException(401, "请先登录")
    show = (
        current_user.role == "admin"
        or overview_product_stages(
            await PagePermissionService().effective_grants(session, user=current_user),
            product,
        )[0]
    )
    return success_response(
        await yield_operations.records(session, product, batch, show)
    )


@router.post(
    "/feishu/schedule/yield-group/{product}/command",
    response_model=ApiResponseEnvelope[yield_operations.YieldResult],
    summary="检测产量填报连接、模拟试发、补发、提醒或撤销",
)
async def execute_yield_command(
    product: yield_group.Product,
    body: yield_operations.YieldCommand,
    current_user: CurrentUser,
    session: AsyncSession = Depends(get_db),
) -> Any:
    _require_yield_group_product(product)
    if current_user is None:
        raise HTTPException(401, "请先登录")
    return success_response(
        await yield_operations.execute(
            session, product, body, current_user.name or "未设置姓名", current_user.id
        )
    )


@router.get("/feishu-configs", summary="飞书配置列表")
async def list_feishu_configs(session: AsyncSession = Depends(get_db)) -> Any:
    result = await session.execute(
        select(ProductionFeishuConfig)
        .where(ProductionFeishuConfig.is_deleted.is_(False))
        .order_by(ProductionFeishuConfig.created_at.desc())
    )
    return success_response(
        [
            _config_to_dict(c)
            for c in result.scalars().all()
            if _can_access_config(c.product_name, c.sync_target)
        ]
    )


@router.put("/feishu-configs", summary="创建或更新飞书配置")
async def upsert_feishu_config(
    body: ProductionFeishuConfigUpsert, session: AsyncSession = Depends(get_db)
) -> Any:
    _require_config_access(body.product_name, body.sync_target)
    is_schedule = body.sync_target == SCHEDULE_SYNC_TARGET
    if is_schedule and body.product_name not in PRODUCT_CODES:
        raise HTTPException(422, "该产品不支持排产同步")
    result = await session.execute(
        select(ProductionFeishuConfig)
        .where(
            ProductionFeishuConfig.product_name == body.product_name,
            ProductionFeishuConfig.sync_target == body.sync_target,
            ProductionFeishuConfig.is_deleted.is_(False),
        )
        .order_by(ProductionFeishuConfig.created_at.desc())
        .limit(1)
    )
    config = result.scalars().first()
    if body.source_url or (is_schedule and body.is_active and body.table_id):
        source = await _resolve_source(body, config)
        body = body.model_copy(
            update={
                "bitable_app_token": source.token,
                "table_id": source.child,
                "app_secret": body.app_secret.strip(),
            }
        )

    if config:
        config.name = body.name
        config.product_name = body.product_name
        config.app_id = body.app_id
        if body.app_secret:
            config.encrypted_app_secret = encrypt_secret(body.app_secret)
        config.sync_target = body.sync_target
        config.bitable_app_token = body.bitable_app_token
        config.table_id = body.table_id
        config.is_active = body.is_active
        config.remark = body.remark
    else:
        config = ProductionFeishuConfig(
            name=body.name,
            product_name=body.product_name,
            app_id=body.app_id,
            encrypted_app_secret=encrypt_secret(body.app_secret),
            bitable_app_token=body.bitable_app_token,
            table_id=body.table_id,
            sync_target=body.sync_target,
            is_active=body.is_active,
            remark=body.remark,
        )
        session.add(config)

    await session.flush()
    await session.refresh(config)
    # 排产电子表格使用固定的存档管道，无需发现多维表格字段并建表。
    if not is_schedule and _source_kind(body) == "base":
        try:
            from app.modules.production.auto_sync_service import (
                discover_and_save_mapping,
            )

            async with session.begin_nested():
                await discover_and_save_mapping(config, session)
        except Exception as e:
            logger.warning("自动发现字段失败（%s）", type(e).__name__)
    from app.modules.production.sync_keys import config_key
    from app.shared.sync_control import log_change

    await session.refresh(config)
    log_change(
        session,
        config_key(config.product_name, config.sync_target),
        "保存飞书数据源设置",
    )
    await session.commit()
    return success_response(_config_to_dict(config), message="配置已保存")


@router.post("/feishu-configs/test", summary="测试飞书连通性")
async def test_feishu_config(
    body: ProductionFeishuConfigUpsert, session: AsyncSession = Depends(get_db)
) -> Any:
    _require_config_access(body.product_name, body.sync_target)
    if body.source_url or body.sync_target == SCHEDULE_SYNC_TARGET:
        config = await session.scalar(
            select(ProductionFeishuConfig)
            .where(
                ProductionFeishuConfig.product_name == body.product_name,
                ProductionFeishuConfig.sync_target == body.sync_target,
                ProductionFeishuConfig.is_deleted.is_(False),
            )
            .order_by(ProductionFeishuConfig.created_at.desc())
            .limit(1)
        )
        source = await _resolve_source(body, config)
        kind = "多维表格" if source.kind == "base" else "电子表格"
        return success_response(
            {
                "ok": True,
                "steps": [
                    {"name": kind, "status": "ok", "message": "当前应用可读取该表"}
                ],
            }
        )
    steps = []
    is_spreadsheet = False  # 标记是否为电子表格模式

    # Step 1: get token
    try:
        client = ProductionFeishuClient(
            app_id=body.app_id,
            app_secret=body.app_secret,
            app_token=body.bitable_app_token,
        )
        await client.check_credentials()
        steps.append(
            {
                "name": "获取 tenant_access_token",
                "status": "ok",
                "message": "Token 获取成功",
            }
        )
    except Exception:
        steps.append(
            {
                "name": "应用认证",
                "status": "error",
                "message": "认证失败，请核对 App ID、App Secret 和网络连接。",
            }
        )
        return success_response({"ok": False, "steps": steps}, message="测试未通过")

    # Step 2: 先尝试多维表格 API，失败则尝试电子表格 API
    if body.table_id:
        try:
            fields = await client.list_fields(body.table_id)
            steps.append(
                {
                    "name": "读取多维表格字段",
                    "status": "ok",
                    "message": f"已发现 {len(fields)} 个字段",
                }
            )
        except Exception as exc:
            logger.info("多维表格读取失败，尝试电子表格模式（%s）", type(exc).__name__)
            try:
                values = await read_text_sheet(
                    app_id=body.app_id,
                    app_secret=body.app_secret,
                    spreadsheet_token=body.bitable_app_token,
                    sheet_id=body.table_id,
                    timeout=30,
                )
            except Exception as sheet_error:
                logger.info("电子表格连通性检查失败（%s）", type(sheet_error).__name__)
                steps.append(
                    {
                        "name": "读取电子表格数据",
                        "status": "error",
                        "message": "飞书电子表格读取失败，请检查应用权限和表格配置",
                    }
                )
            else:
                steps.append(
                    {
                        "name": "读取电子表格数据",
                        "status": "ok",
                        "message": f"电子表格模式 — 已读取 {len(values)} 行数据",
                    }
                )
                is_spreadsheet = True
    else:
        steps.append(
            {
                "name": "读取数据",
                "status": "warning",
                "message": "未配置数据表/子表 ID，跳过",
            }
        )

    # Step 3: 根据类型读取更多记录做验证（仅非 spreadsheet 模式）
    if not is_spreadsheet and body.table_id:
        try:
            result = await client.list_records(body.table_id, page_size=1)
            total = result.get("total", "?")
            steps.append(
                {
                    "name": "读取多维表格记录",
                    "status": "ok",
                    "message": f"总计 {total} 条记录",
                }
            )
        except Exception:
            steps.append(
                {
                    "name": "读取多维表格记录",
                    "status": "error",
                    "message": "请确认应用可查看记录，或粘贴完整链接检查权限。",
                }
            )

    ok = all(s["status"] != "error" for s in steps)
    return success_response(
        {"ok": ok, "steps": steps}, message="测试通过" if ok else "测试未通过"
    )


def _require_schedule_target(body: ProductionFeishuConfigUpsert) -> None:
    if (
        body.sync_target != SCHEDULE_SYNC_TARGET
        or body.product_name not in PRODUCT_CODES
    ):
        raise HTTPException(422, "请选择排产计划支持的产品")
    if body.source_url:
        return
    # 旧配置只有表格 ID，密钥留空时由 _resolve_source 核对当前产品和应用。
    identifiers = (body.app_id, body.bitable_app_token, body.table_id)
    if not all(value.strip() for value in identifiers):
        raise HTTPException(422, "请填写飞书应用和排产工作表信息")


@router.post("/feishu/schedule/config", summary="保存产品排产飞书配置")
async def upsert_schedule_feishu_config(
    body: ProductionFeishuConfigUpsert, session: AsyncSession = Depends(get_db)
) -> Any:
    _require_schedule_target(body)
    if not body.is_active:
        raise HTTPException(422, "保存排产工作表时应启用同步")
    return await upsert_feishu_config(body, session)


@router.post("/feishu/schedule/config/test", summary="测试产品排产飞书连接")
async def test_schedule_feishu_config(
    body: ProductionFeishuConfigUpsert, session: AsyncSession = Depends(get_db)
) -> Any:
    _require_schedule_target(body)
    return await test_feishu_config(body, session)


# ── 数据表 ──


@router.get("/feishu/tables", summary="已发现的数据表")
async def list_feishu_tables(session: AsyncSession = Depends(get_db)) -> Any:
    result = await session.execute(
        select(ProductionFeishuConfig).where(
            ProductionFeishuConfig.is_active,
            ProductionFeishuConfig.is_deleted.is_(False),
        )
    )
    configs = list(result.scalars().all())
    tables = []
    for c in configs:
        if not _can_access_config(c.product_name, c.sync_target):
            continue
        tables.append(
            {
                "id": str(c.id),
                "app_token": c.bitable_app_token,
                "table_id": c.table_id,
                "name": f"{c.product_name} - {c.name}",
                "is_enabled": c.is_active,
                "field_count": 0,
                "record_count": 0,
                "sync_status": None,
                "sync_error": None,
                "last_synced_at": c.updated_at.isoformat() if c.updated_at else None,
            }
        )
    return success_response(tables)


@router.post("/feishu/tables/refresh", summary="刷新表目录")
async def refresh_feishu_tables(session: AsyncSession = Depends(get_db)) -> Any:
    result = await session.execute(
        select(ProductionFeishuConfig).where(
            ProductionFeishuConfig.is_active,
            ProductionFeishuConfig.is_deleted.is_(False),
        )
    )
    configs = list(result.scalars().all())
    tables = []
    for c in configs:
        if not _can_access_config(c.product_name, c.sync_target):
            continue
        try:
            app_secret = (
                decrypt_secret(c.encrypted_app_secret) if c.encrypted_app_secret else ""
            )
            client = ProductionFeishuClient(
                app_id=c.app_id, app_secret=app_secret, app_token=c.bitable_app_token
            )
            fields = await client.list_fields(c.table_id)
            field_count = len(fields)
            records = await client.list_records(c.table_id, page_size=1)
            record_count = records.get("total", 0)
        except Exception as e:
            field_count = 0
            record_count = 0
            logger.warning("刷新表目录失败 [%s]: %s", c.product_name, e)

        tables.append(
            {
                "id": str(c.id),
                "app_token": c.bitable_app_token,
                "table_id": c.table_id,
                "name": f"{c.product_name} - {c.name}",
                "is_enabled": c.is_active,
                "field_count": field_count,
                "record_count": record_count,
                "sync_status": None,
                "sync_error": None,
                "last_synced_at": c.updated_at.isoformat() if c.updated_at else None,
            }
        )
    return success_response(tables)


@router.get("/feishu/tables/{table_id}/data", summary="查看同步表数据")
async def get_table_data(
    table_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=50),
    session: AsyncSession = Depends(get_db),
) -> Any:
    try:
        uid = UUID(table_id)
    except ValueError:
        return success_response(None, message="无效 ID", status_code=400)
    config = await session.get(ProductionFeishuConfig, uid)
    if not config or not config.sync_table_name:
        return success_response(None, message="表不存在", status_code=404)
    _require_config_access(config.product_name, config.sync_target)
    tn = config.sync_table_name
    try:
        total_r = await session.execute(text(f"SELECT count(*) FROM production.{tn}"))
        total = total_r.scalar()
        rows = await session.execute(
            text(
                f"SELECT * FROM production.{tn} ORDER BY created_at DESC LIMIT :l OFFSET :o"  # noqa: E501
            ),
            {"l": page_size, "o": (page - 1) * page_size},
        )
        items = [
            {
                k: str(v) if hasattr(v, "isoformat") else v
                for k, v in r._mapping.items()
                if k not in ("created_at", "updated_at")
            }
            for r in rows
        ]
        return success_response(
            items, meta={"page": page, "page_size": page_size, "total": total}
        )
    except Exception as e:
        return success_response(None, message=f"查询失败: {e}", status_code=500)


@router.get("/feishu/tables/{table_id}/fields", summary="获取数据表字段映射")
async def get_table_fields(
    table_id: str, session: AsyncSession = Depends(get_db)
) -> Any:
    try:
        uid = UUID(table_id)
    except ValueError:
        return success_response(None, message="无效 ID", status_code=400)
    config = await session.get(ProductionFeishuConfig, uid)
    if not config or not config.field_mapping:
        return success_response([], message="无字段映射")
    _require_config_access(config.product_name, config.sync_target)
    fields = [
        {"name": info["name"], "db_column": info["db_column"]}
        for info in config.field_mapping.values()
    ]
    return success_response(fields)


@router.patch("/feishu/tables/{table_id}/enabled", summary="启停数据表")
async def toggle_feishu_table(
    table_id: str, body: TableEnabledPayload, session: AsyncSession = Depends(get_db)
) -> Any:
    try:
        uid = UUID(table_id)
    except ValueError:
        return success_response(None, message="无效 ID", status_code=400)
    config = await session.get(ProductionFeishuConfig, uid)
    if not config:
        return success_response(None, message="配置不存在", status_code=404)
    _require_config_access(config.product_name, config.sync_target)
    config.is_active = body.is_enabled
    await session.flush()
    return success_response(
        {
            "id": str(config.id),
            "app_token": config.bitable_app_token,
            "table_id": config.table_id,
            "name": f"{config.product_name} - {config.name}",
            "is_enabled": config.is_active,
            "field_count": 0,
            "record_count": 0,
            "sync_status": None,
            "sync_error": None,
            "last_synced_at": config.updated_at.isoformat()
            if config.updated_at
            else None,
        }
    )


@router.post("/feishu/tables/{table_id}/sync", summary="同步数据表")
async def sync_feishu_table(
    table_id: str, session: AsyncSession = Depends(get_db)
) -> Any:
    return await _sync_feishu_table(table_id, session)


@router.post("/feishu/schedule/{table_id}/sync", summary="同步产品飞书排产")
async def sync_schedule_feishu_table(
    table_id: str, session: AsyncSession = Depends(get_db)
) -> Any:
    return await _sync_feishu_table(table_id, session, schedule_only=True)


async def _sync_feishu_table(
    table_id: str, session: AsyncSession, *, schedule_only: bool = False
) -> Any:
    try:
        uid = UUID(table_id)
    except ValueError:
        return success_response(None, message="无效 ID", status_code=400)
    config = await session.get(ProductionFeishuConfig, uid)
    if not config or (schedule_only and config.sync_target != SCHEDULE_SYNC_TARGET):
        return success_response(None, message="配置不存在", status_code=404)
    _require_config_access(config.product_name, config.sync_target)
    from app.modules.production.sync_keys import config_key
    from app.shared import sync_control as control

    if not config.is_active or config.is_deleted:
        raise HTTPException(409, "该数据源已停用")
    is_schedule = config.sync_target == SCHEDULE_SYNC_TARGET
    try:
        async with control.executing(
            config_key(config.product_name, config.sync_target), control.MANUAL
        ) as log:
            if log is None:
                raise HTTPException(409, "同步任务正在执行")
            summary = await sync_config_by_target(config, session)
            control.record_result(log, summary)
            if config.sync_target == "dr_ledger" and any(
                isinstance(r, dict) and "error" in r for r in summary.values()
            ):
                await session.rollback()
                raise HTTPException(
                    422,
                    "多拉菌素台账有工段读取失败，已回滚本次同步，请核对工段表和字段。",
                )
            if not log.success:
                await session.rollback()
                raise HTTPException(422, log.detail or "同步未完成")
            await session.commit()

        updated = await session.get(ProductionFeishuConfig, uid)
        return success_response(
            {
                "table": {
                    "id": str(updated.id) if updated else str(config.id),
                    "app_token": config.bitable_app_token,
                    "table_id": config.table_id,
                    "name": f"{config.product_name} - {config.name}",
                    "is_enabled": config.is_active,
                    "field_count": 0,
                    "record_count": summary.get("created", 0)
                    + summary.get("updated", 0),
                    "sync_status": "success",
                    "sync_error": None,
                    "last_synced_at": updated.updated_at.isoformat()
                    if updated and updated.updated_at
                    else None,
                    "unmatched_fields": summary.get("unmatched_fields", []),
                },
                "record_count": summary.get("created", 0) + summary.get("updated", 0),
            },
            message=(log.detail or "排产同步完成") if is_schedule else "同步完成",
        )
    except HTTPException:
        raise
    except Exception as e:
        await session.rollback()
        if is_schedule:
            if isinstance(e, ScheduleProductMismatchError):
                raise HTTPException(422, str(e)) from e
            if isinstance(e, ScheduleFeishuSyncError):
                raise HTTPException(
                    502, "无法读取飞书排产，请检查表格配置和权限"
                ) from e
            if isinstance(e, ValueError):
                raise HTTPException(422, "请核对所选工作表及车间的排产模板") from e
            logger.error("排产飞书同步失败（%s）", type(e).__name__)
            raise HTTPException(500, "排产飞书同步失败") from e
        return success_response(
            None,
            message="同步未完成，请核对表格内容和当前应用的文档查看权限。",
            status_code=500,
        )


@router.get("/feishu/ws/status", summary="飞书长连接状态")
async def get_feishu_ws_status() -> Any:
    from app.modules.production.ws_client import get_ws_status

    return success_response(await get_ws_status())


@router.post("/feishu/ws/restart", summary="重启飞书长连接")
async def restart_feishu_ws() -> Any:
    from app.modules.production.ws_client import restart_ws_from_db

    status = await restart_ws_from_db()
    return success_response(status)
