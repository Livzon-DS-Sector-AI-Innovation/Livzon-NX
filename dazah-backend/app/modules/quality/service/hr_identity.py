"""人事-飞书联系人身份桥接：人事应用 open_id → 跨应用 union_id。

飞书每个自建应用为同一用户生成不同的 open_id，人事应用目录里拿到的
open_id 无法直接写入质量应用访问的多维表格成员字段（报 1254066
UserFieldConvFail）。union_id 在同一租户的全部自建应用间保持一致，
配合 bitable 写接口的 user_id_type=union_id 即可跨应用写人员字段，
不再依赖「部门联系人」表做姓名反查。
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.redis import cache_get, cache_set
from app.modules.hr import public_api as hr_public_api
from app.platform.integrations.feishu.contact import get_user_union_id

logger = logging.getLogger(__name__)

# union_id 永久稳定，长缓存即可
_UNION_ID_CACHE_PREFIX = "quality:hr_union_id:"
_UNION_ID_CACHE_TTL = 30 * 24 * 3600


async def translate_hr_open_ids_to_union_ids(
    db: AsyncSession,
    open_ids: list[str],
    *,
    fallback_credentials: tuple[str, str] | None = None,
) -> dict[str, str]:
    """批量把人事应用 open_id 翻译为 union_id。

    结果按 open_id 缓存 30 天；查不到（人员已离职/未同步/缓存过期且
    飞书侧已删除）的 id 不出现在返回结果中，由调用方决定如何报错。

    fallback_credentials：实体所属应用凭据。记录里已保存的人员 id 属于
    该应用命名空间，人事应用查不到；union_id 全租户一致，用签发方应用
    再查一次即可拿到同一 union_id，避免混合命名空间写入 1254066。
    """
    unique_ids = list(
        dict.fromkeys(oid.strip() for oid in open_ids if oid and oid.strip())
    )
    result: dict[str, str] = {}
    missing: list[str] = []
    for open_id in unique_ids:
        cached = await cache_get(f"{_UNION_ID_CACHE_PREFIX}{open_id}")
        if cached:
            result[open_id] = cached
        else:
            missing.append(open_id)
    if not missing:
        return result

    resolved = await hr_public_api.lookup_feishu_contact_union_ids(db, missing)
    if resolved is None:
        if fallback_credentials is None:
            raise AppException(
                message=(
                    "人事模块飞书应用未配置，无法解析所选人员的飞书身份；"
                    "请先在人事管理-设置中完成飞书应用配置"
                )
            )
        resolved = {}

    for open_id in missing:
        union_id = resolved.get(open_id)
        if union_id is None and fallback_credentials is not None:
            app_id, app_secret = fallback_credentials
            try:
                union_id = await get_user_union_id(
                    open_id, app_id=app_id, app_secret=app_secret
                )
            except Exception as exc:
                logger.warning("实体应用成员身份查询失败（%s）", type(exc).__name__)
        if union_id:
            result[open_id] = union_id
            await cache_set(
                f"{_UNION_ID_CACHE_PREFIX}{open_id}",
                union_id,
                ex=_UNION_ID_CACHE_TTL,
            )

    return result
